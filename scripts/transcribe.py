#!/usr/bin/env python3
# SECURITY MANIFEST:
#   Environment variables accessed: FUNASR_MODEL, FUNASR_DEVICE, FUNASR_HUB, FUNASR_LANGUAGE, FUNASR_HOTWORDS
#   Environment variables set: PYTORCH_ENABLE_MPS_FALLBACK=1 (lets Apple MPS fall back to CPU for unsupported ops),
#                            TQDM_DISABLE=1 (keeps progress bars off stderr so log lines stay intact)
#   External endpoints called: none directly; FunASR downloads model weights from ModelScope (default) or Hugging Face on first use
#   Local files read: input audio/video file(s) given on the command line, or audio files inside a given directory
#   Local files written: transcript file(s) (.txt/.json/.srt) next to each input or under --output-dir;
#                        a temporary 16 kHz WAV under the system temp dir when ffmpeg extraction is used

"""FunASR 本地转录脚本。

默认使用 Fun-ASR-Nano-2512（中/英/日 + 中文方言与口音，自带标点和 ITN）。
支持一次处理多个文件或目录（模型只加载一次）、热词、SRT 字幕、JSON 输出，
以及自动设备选择（CUDA → Apple MPS → CPU）。

约定：只有转录结果写到 stdout；日志、进度和摘要全部走 stderr，方便管道使用。
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

AUDIO_EXTENSIONS = set(".wav .flac .mp3 .ogg .opus .m4a .aac .wma .aiff .aif".split())
VIDEO_EXTENSIONS = set(".mp4 .mov .mkv .webm .avi .m4v .flv .wmv".split())
INPUT_EXTENSIONS = AUDIO_EXTENSIONS | VIDEO_EXTENSIONS
OUTPUT_EXTENSIONS = {"text": "txt", "json": "json", "srt": "srt"}

# Fun-ASR-MLT-Nano-2512 发布的 31 个语种，与 funasr 包内 funasr._mlt.LANGUAGES 保持一致。
MLT_LANGUAGE_TABLE = (
    "zh=中文 en=英文 yue=粤语 ja=日文 ko=韩文 vi=越南语 id=印尼语 th=泰语 ms=马来语 "
    "fil=菲律宾语 ar=阿拉伯语 hi=印地语 bg=保加利亚语 hr=克罗地亚语 cs=捷克语 da=丹麦语 "
    "nl=荷兰语 et=爱沙尼亚语 fi=芬兰语 el=希腊语 hu=匈牙利语 ga=爱尔兰语 lv=拉脱维亚语 "
    "lt=立陶宛语 mt=马耳他语 pl=波兰语 pt=葡萄牙语 ro=罗马尼亚语 sk=斯洛伐克 "
    "sl=斯洛文尼亚语 sv=瑞典语"
)
MLT_LANGUAGES = dict(pair.split("=", 1) for pair in MLT_LANGUAGE_TABLE.split())
NANO_LANGUAGES = {"zh": "中文", "en": "英文", "ja": "日文"}
SENSEVOICE_LANGUAGES = {"zh", "en", "ja", "ko", "yue", "auto"}

# 参数与官方 funasr/cli.py 的 MODEL_CONFIGS 对齐；Nano 家族已内置于 funasr 包，不需要远程代码。
OTHER_HUB = {"ms": "hf", "hf": "ms"}
# SenseVoice 在 Hugging Face 上的正式仓库 ID 与 ModelScope 不同。
MODELS: dict[str, dict[str, Any]] = {
    "nano": {
        "label": "Fun-ASR-Nano-2512：中/英/日 + 7 大方言/26 种口音，自带标点、ITN、热词（默认）",
        "config": {
            "model": "FunAudioLLM/Fun-ASR-Nano-2512",
            "vad_model": "fsmn-vad",
            "vad_kwargs": {"max_single_segment_time": 30000},
            "trust_remote_code": False,
        },
        "languages": NANO_LANGUAGES,
    },
    "mlt-nano": {
        "label": "Fun-ASR-MLT-Nano-2512：31 个语种（中、英、粤、日、韩、东南亚、阿拉伯语等）",
        "config": {
            "model": "FunAudioLLM/Fun-ASR-MLT-Nano-2512",
            "vad_model": "fsmn-vad",
            "vad_kwargs": {"max_single_segment_time": 30000},
            "trust_remote_code": False,
        },
        "generate": {
            "itn": True,
            "llm_kwargs": {"do_sample": False},
            "sentence_timestamp": "vad",
        },
        "languages": MLT_LANGUAGES,
    },
    "sensevoice": {
        "label": "SenseVoiceSmall：中/英/日/韩/粤，非自回归，CPU 上最快",
        "config": {
            "model": "iic/SenseVoiceSmall",
            "vad_model": "fsmn-vad",
            "vad_kwargs": {"max_single_segment_time": 30000},
        },
        "languages": {code: code for code in SENSEVOICE_LANGUAGES},
    },
    "paraformer": {
        "label": "SeACo-Paraformer-large：纯中文路线，字级时间戳，支持热词",
        "config": {
            "model": "paraformer-zh",
            "vad_model": "fsmn-vad",
            "punc_model": "ct-punc",
        },
        "languages": {"zh": "zh", "en": "zh"},
    },
}
NANO_FAMILY = {"nano", "mlt-nano"}

SUBTITLE_CONTINUATION = "，,、：:；;"
SENTENCE_END = "。.!！?？"
TAG_PATTERN = re.compile(r"<\|[^|]*\|>")
# 自动选到 MPS 时，只有“像设备问题”的异常才值得回退 CPU 重试；音频解码失败是文件问题。
DEVICE_ERROR_HINTS = (
    "mps",
    "metal",
    "snn",
    "not implemented",
    "unsupported",
    "xcrun",
    "matrix_engine",
)
AUDIO_ERROR_HINTS = ("failed to load audio", "error opening input", "decode", "av_err")


def log(message: str) -> None:
    """诊断信息统一走 stderr，保证 stdout 只有转录结果。"""
    print(message, file=sys.stderr, flush=True)


def describe_error(exc: BaseException, limit: int = 200) -> str:
    """把异常压成一行短消息（ffmpeg 的报错可能带整段 banner）。"""
    text = re.sub(r"\s+", " ", str(exc)).strip()
    return f"{type(exc).__name__}: {text[:limit]}{'…' if len(text) > limit else ''}"


def looks_like_device_error(exc: BaseException) -> bool:
    text = f"{type(exc).__name__} {exc}".lower()
    if any(hint in text for hint in AUDIO_ERROR_HINTS):
        return False
    return any(hint in text for hint in DEVICE_ERROR_HINTS)


DOWNLOAD_ERROR_HINTS = (
    "download",
    "http",
    "connection",
    "timeout",
    "timed out",
    "ssl",
    "404",
    "not found",
    "unreachable",
    "max retries",
    "requests",
    "offline",
    "reset by peer",
    "name or service",
)


def looks_like_download_error(exc: BaseException) -> bool:
    """判断是否是模型下载/网络错误（值得换一个 hub 重试，而不是换设备）。"""
    text = f"{type(exc).__name__} {exc}".lower()
    if looks_like_device_error(exc):
        return False
    return any(hint in text for hint in DOWNLOAD_ERROR_HINTS)


def env_default(name: str, fallback: str | None = None) -> str | None:
    value = os.environ.get(name, "").strip()
    return value or fallback


# ------------------------------------------------------------------ 参数


def pick_device(requested: str | None) -> tuple[str, bool]:
    """返回 (设备, 是否自动选择)。顺序与官方示例一致：CUDA → Apple MPS → CPU。"""
    if requested and requested != "auto":
        return requested, False

    import torch

    if torch.cuda.is_available():
        return "cuda:0", True
    mps = getattr(torch.backends, "mps", None)
    if mps is not None and mps.is_available():
        return "mps", True
    return "cpu", True


def normalize_language(model_key: str, raw: str | None) -> str | None:
    """把 --language 统一成各模型实际接受的参数值；返回 None 表示不传（自动识别）。"""
    if not raw or raw.lower() == "auto":
        return None

    value = raw.strip()
    table: dict[str, str] = MODELS[model_key]["languages"]
    code = "fil" if value.lower() == "tl" else value.lower()  # 他加禄语是菲律宾语的别名

    if code in table:
        return table[code]
    if value in table.values():
        return value
    if model_key == "paraformer":
        log(f"⚠️  {model_key} 不支持语言参数，已忽略 --language {raw}")
        return None

    choices = (
        ", ".join(sorted(table))
        if model_key != "nano"
        else "zh, en, ja（或 中文/英文/日文）"
    )
    raise SystemExit(
        f"❌ --language {raw} 不适用于模型 {model_key}，可选：auto, {choices}"
    )


def parse_hotwords(raw: str | None) -> list[str]:
    """热词用中英文逗号或顿号分隔。"""
    if not raw:
        return []
    return [word.strip() for word in re.split(r"[,，、]", raw) if word.strip()]


def build_model_config(model_key: str, fmt: str) -> dict[str, Any]:
    """返回与 hub 无关的模型配置；hub 相关差异见 model_config_for_hub。"""
    config = copy.deepcopy(MODELS[model_key]["config"])
    # SenseVoice 做字幕/分段时需要标点模型来切句，纯文本输出则不必要（与官方 CLI 一致）。
    if model_key == "sensevoice" and fmt in ("json", "srt"):
        config["punc_model"] = "ct-punc"
    return config


def model_config_for_hub(
    model_key: str, config: dict[str, Any], hub: str
) -> dict[str, Any]:
    """返回使用指定 hub 的模型配置。"""
    cfg = dict(config)
    cfg["hub"] = hub
    if model_key == "sensevoice":
        cfg["model"] = (
            "FunAudioLLM/SenseVoiceSmall" if hub == "hf" else "iic/SenseVoiceSmall"
        )
    return cfg


def hub_chain(preferred: str, explicit: bool) -> list[str]:
    """用户显式指定 hub 时只用它；否则加载失败可以换另一个源重试。"""
    return [preferred] if explicit else [preferred, OTHER_HUB[preferred]]


def build_generate_kwargs(
    model_key: str, fmt: str, language: str | None, hotwords: list[str], itn: bool
) -> dict[str, Any]:
    gen: dict[str, Any] = (
        {"batch_size": 1} if model_key in NANO_FAMILY else {"batch_size_s": 300}
    )
    gen.update(copy.deepcopy(MODELS[model_key].get("generate", {})))

    if language:
        gen["language"] = language
    if model_key in NANO_FAMILY:
        gen["itn"] = itn
    if hotwords:
        # Paraformer 系列接收空格拼接的 hotword 字符串，其余模型接收 hotwords 列表。
        if model_key == "paraformer":
            gen["hotword"] = " ".join(hotwords)
        else:
            gen["hotwords"] = hotwords
    if fmt in ("json", "srt"):
        # Nano 没有可靠的字级时间戳，用 VAD 段的起止时间；其他模型靠标点模型切句。
        gen.update(
            sentence_timestamp="vad" if model_key in NANO_FAMILY else True,
            output_timestamp=True,
            return_time_stamps=True,
        )
    return gen


# ------------------------------------------------------------------ 文件 / 推理


def expand_inputs(items: list[str]) -> list[Path]:
    """校验路径并展开目录（不递归），返回去重后的文件列表。"""
    files: list[Path] = []
    problems: list[str] = []
    for item in items:
        path = Path(item).expanduser()
        if path.is_dir():
            found = sorted(
                (
                    p
                    for p in path.iterdir()
                    if p.is_file() and p.suffix.lower() in INPUT_EXTENSIONS
                ),
                key=lambda p: p.name.lower(),
            )
            if not found:
                problems.append(f"目录中没有音频/视频文件: {path}")
            files.extend(found)
        elif path.is_file():
            files.append(path)
        else:
            problems.append(f"文件不存在: {path}")
    if problems:
        raise SystemExit("❌ " + "；".join(problems))

    unique: list[Path] = []
    seen: set[Path] = set()
    for path in files:
        resolved = path.resolve()
        if resolved not in seen:
            seen.add(resolved)
            unique.append(path)
    return unique


def extract_audio(source: Path, work_dir: Path) -> Path:
    """用 ffmpeg 抽成 16 kHz 单声道 WAV，供视频容器或解码失败时使用。"""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("需要 ffmpeg 来抽取视频音轨，请先安装 ffmpeg")
    target = work_dir / f"{source.stem[:80] or 'audio'}.wav"
    cmd = [
        ffmpeg,
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-f",
        "wav",
        str(target),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg 抽取音轨失败: {proc.stderr.strip()[-300:]}")
    return target


def audio_duration(path: Path) -> float | None:
    """优先 ffprobe，其次 soundfile；都不可用时返回 None。"""
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        proc = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            capture_output=True,
            text=True,
        )
        try:
            return float(proc.stdout.strip())
        except ValueError:
            pass
    try:
        import soundfile as sf

        return float(sf.info(str(path)).duration)
    except Exception:
        return None


def load_model(
    model_key: str, config: dict[str, Any], device: str, hubs: list[str]
) -> tuple[Any, str]:
    """按顺序尝试各个 hub 加载模型（首次运行会下载），返回 (模型, 实际使用的 hub)。

    只有下载/网络错误才换源；设备相关的错误直接抛出，交给调用方换设备重试，
    避免为一个设备问题把 2 GB 权重从另一个源再下一遍。
    """
    from funasr import AutoModel

    started = time.time()
    last_error: Exception | None = None
    for hub in hubs:
        cfg = model_config_for_hub(model_key, config, hub)
        try:
            with contextlib.redirect_stdout(sys.stderr):
                model = AutoModel(device=device, disable_update=True, **cfg)
        except Exception as exc:
            last_error = exc
            log(f"⚠️  从 {hub} 加载 {cfg['model']} 失败（{describe_error(exc)}）")
            if not looks_like_download_error(exc):
                raise
            continue
        configure_text_cleaner(model_key)
        log(
            f"✓ 模型已加载（{cfg['model']}，hub {hub}，设备 {device}，{time.time() - started:.1f}s）"
        )
        return model, hub
    raise RuntimeError(
        f"所有模型源都加载失败: {describe_error(last_error)}"
    ) from last_error


def transcribe_file(
    model, source: Path, gen_kwargs: dict[str, Any], work_dir: Path
) -> dict:
    """转录单个文件；视频容器先抽音轨，普通音频解码失败时再用 ffmpeg 转码重试一次。"""
    work = (
        extract_audio(source, work_dir)
        if source.suffix.lower() in VIDEO_EXTENSIONS
        else source
    )
    try:
        with contextlib.redirect_stdout(sys.stderr):
            result = model.generate(input=str(work), **gen_kwargs)
    except Exception as exc:
        if (
            work == source
            and shutil.which("ffmpeg")
            and source.suffix.lower() != ".wav"
        ):
            log(
                f"⚠️  直接解码失败（{type(exc).__name__}），改用 ffmpeg 转码后重试: {source.name}"
            )
            work = extract_audio(source, work_dir)
            with contextlib.redirect_stdout(sys.stderr):
                result = model.generate(input=str(work), **gen_kwargs)
        else:
            if "Failed to load audio" in str(exc):
                raise RuntimeError(
                    f"音频解码失败，文件可能损坏或格式不受支持: {source.name}"
                ) from exc
            raise
    if not isinstance(result, list) or not result or not isinstance(result[0], dict):
        return {}
    return result[0]


def transcribe_batch(
    files: list[Path],
    model_key: str,
    model_config: dict[str, Any],
    gen_kwargs: dict[str, Any],
    device: str,
    work_dir: Path,
    allow_fallback: bool,
    hubs: list[str],
) -> tuple[list[tuple[Path, dict, float]], list[tuple[Path, str]], str]:
    """加载一次模型，逐个转录。返回 (成功的 (路径, 结果, 耗时)，失败的 (路径, 错误), 实际使用的 hub)。

    allow_fallback 为真时，第一个文件若遇到疑似设备错误则直接抛出，交给调用方换设备重试。
    """
    model, hub_used = load_model(model_key, model_config, device, hubs)
    done: list[tuple[Path, dict, float]] = []
    failed: list[tuple[Path, str]] = []
    for index, path in enumerate(files):
        started = time.time()
        try:
            result = transcribe_file(model, path, gen_kwargs, work_dir)
        except Exception as exc:
            if index == 0 and allow_fallback and looks_like_device_error(exc):
                raise
            failed.append((path, describe_error(exc)))
            log(f"❌ 失败: {path}  ({describe_error(exc)})")
            continue
        done.append((path, result, time.time() - started))
    return done, failed, hub_used


# ------------------------------------------------------------------ 输出格式


_RICH_POSTPROCESS = (
    None  # SenseVoice 用 funasr 官方的 rich_transcription_postprocess 清理富标签
)


def configure_text_cleaner(model_key: str) -> None:
    """SenseVoice 的输出带 <|zh|><|NEUTRAL|> 等标签，优先用官方后处理器；拿不到就退回正则。"""
    global _RICH_POSTPROCESS
    _RICH_POSTPROCESS = None
    if model_key == "sensevoice":
        try:
            from funasr.utils.postprocess_utils import (
                rich_transcription_postprocess,
            )

            _RICH_POSTPROCESS = rich_transcription_postprocess
        except ImportError:
            pass


def clean_text(text: str | None) -> str:
    """把模型输出整理成纯文本（去掉 SenseVoice 的富标签）。"""
    if _RICH_POSTPROCESS is not None:
        return _RICH_POSTPROCESS(text or "").strip()
    return TAG_PATTERN.sub("", text or "").strip()


def repetition_warning(text: str) -> str | None:
    """检测 LLM 解码器的重复幻觉（常见于把不支持的语言/纯噪音喂给 Nano）。只提示，不改输出。"""
    sentences = [
        s.strip() for s in re.split(r"[。．.！!？?；;]", text) if len(s.strip()) >= 4
    ]
    run, longest = 1, 1
    for prev, cur in zip(sentences, sentences[1:]):
        run = run + 1 if cur == prev else 1
        longest = max(longest, run)
    if longest >= 4:
        return f"同一句「{sentences[0][:12]}」连续出现 {longest} 次"

    phrases = [p.strip() for p in re.split(r"[、，,]", text) if p.strip()]
    if len(phrases) >= 12:
        top, count = Counter(phrases).most_common(1)[0]
        if count >= 8 and count / len(phrases) >= 0.3:
            return f"短语「{top[:12]}」出现了 {count} 次（共 {len(phrases)} 段）"
    return None


def to_segments(result: dict) -> list[dict[str, Any]]:
    """把 sentence_info 统一成 {start, end, text}（毫秒）。"""
    segments = []
    for seg in result.get("sentence_info") or []:
        text = clean_text(seg.get("sentence") or seg.get("text") or "")
        try:
            start, end = int(seg.get("start", 0)), int(seg.get("end", 0))
        except (TypeError, ValueError):
            continue
        if text and end > start:
            segments.append({"start": start, "end": end, "text": text})
    return segments


def join_text(left: str, right: str) -> str:
    """中西文之间不补空格；两边都是 ASCII 单词字符时补一个空格。

    ASCII 标点（半角逗号、句号等）不像全角标点那样自带间距，后面接英文单词时也要补空格。
    """
    if not left:
        return right
    if not right:
        return left
    ascii_word_start = right[0].isascii() and right[0].isalnum()
    if left[-1].isascii() and left[-1].isalnum() and ascii_word_start:
        return f"{left} {right}"
    if left[-1] in ",.;:!?" and ascii_word_start:
        return f"{left} {right}"
    return left + right


def merge_cues(
    segments: list[dict[str, Any]],
    max_gap_ms: int = 500,
    max_duration_ms: int = 8000,
    max_chars: int = 42,
) -> list[dict[str, Any]]:
    """把过短的相邻字幕条合并成可读的字幕块（官方 readable 模式的简化版）。"""
    merged: list[dict[str, Any]] = []
    for seg in segments:
        if merged:
            prev = merged[-1]
            gap = seg["start"] - prev["end"]
            joined = join_text(prev["text"], seg["text"])
            body = prev["text"].rstrip().rstrip(SENTENCE_END)
            continues = (
                prev["text"].rstrip().endswith(tuple(SUBTITLE_CONTINUATION))
                or len(body) <= 2
            )
            if (
                continues
                and 0 <= gap <= max_gap_ms
                and seg["end"] - prev["start"] <= max_duration_ms
                and len(joined) <= max_chars
            ):
                prev["end"], prev["text"] = seg["end"], joined
                continue
        merged.append(dict(seg))
    return merged


def format_srt_time(ms: int) -> str:
    ms = max(0, int(round(ms)))
    return f"{ms // 3600000:02d}:{ms % 3600000 // 60000:02d}:{ms % 60000 // 1000:02d},{ms % 1000:03d}"


def format_srt(
    segments: list[dict[str, Any]], text: str, duration: float | None
) -> str:
    cues = merge_cues(segments)
    if not cues and text:
        # 模型没给出分段时只生成一条覆盖整段音频的字幕，不伪造逐句时间。
        cues = [
            {"start": 0, "end": int(duration * 1000) if duration else 0, "text": text}
        ]
    blocks = [
        f"{i}\n{format_srt_time(c['start'])} --> {format_srt_time(c['end'])}\n{c['text']}\n"
        for i, c in enumerate(cues, 1)
    ]
    return "\n".join(blocks)


def render_result(fmt: str, result: dict, meta: dict[str, Any]) -> tuple[str, Any, str]:
    """返回 (写入文件的内容, 用于 stdout 的数据, 扩展名)。"""
    text = clean_text(result.get("text", ""))
    if fmt == "json":
        payload = {
            "file": Path(meta["path"]).name,
            "path": meta["path"],
            "text": text,
            "segments": to_segments(result),
            "model": meta["model"],
            "model_id": meta["model_id"],
            "device": meta["device"],
            "hub": meta["hub"],
            "language": meta["language"],
            "hotwords": meta["hotwords"],
            "audio_duration_s": meta["audio_duration_s"],
            "elapsed_s": meta["elapsed_s"],
            "rtf": meta["rtf"],
        }
        return json.dumps(payload, ensure_ascii=False, indent=2), payload, "json"
    if fmt == "srt":
        content = format_srt(to_segments(result), text, meta["audio_duration_s"])
        return content, content, "srt"
    return text, text, "txt"


def output_path_for(source: Path, ext: str, output_dir: Path | None) -> Path:
    if output_dir is None:
        return source.with_suffix(f".{ext}")
    return output_dir / f"{source.stem}.{ext}"


# ------------------------------------------------------------------ 入口


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    model_help = "\n".join(
        f"  {key:>10}  {spec['label']}" for key, spec in MODELS.items()
    )
    parser = argparse.ArgumentParser(
        prog="transcribe.py",
        description="FunASR 本地转录（默认 Fun-ASR-Nano）。支持多文件/目录批量、热词、SRT 字幕、JSON 输出。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例:\n"
            "  transcribe.py meeting.m4a\n"
            "  transcribe.py a.wav b.ogg ~/recordings/              # 批量：模型只加载一次\n"
            '  transcribe.py talk.mp4 --hotwords "FunASR,通义,ASR"  # 视频抽音轨 + 热词\n'
            "  transcribe.py talk.wav -f srt -o ./subs             # 生成字幕文件\n"
            "  transcribe.py clip.wav -m mlt-nano -l ko            # 31 语种模型，指定韩语\n"
            "  transcribe.py clip.wav -d cpu -m sensevoice         # CPU 上追求速度\n"
            "\n环境变量（命令行参数优先）: FUNASR_MODEL, FUNASR_DEVICE, FUNASR_HUB, FUNASR_LANGUAGE, FUNASR_HOTWORDS\n"
            "\n可用模型:\n" + model_help
        ),
    )
    parser.add_argument(
        "inputs", nargs="+", metavar="audio", help="音频/视频文件或目录（目录不递归）"
    )
    parser.add_argument(
        "-m",
        "--model",
        type=str.lower,
        default=env_default("FUNASR_MODEL", "nano"),
        choices=list(MODELS),
        help="模型，默认 nano（可用 FUNASR_MODEL 设默认值）",
    )
    parser.add_argument(
        "-d",
        "--device",
        default=env_default("FUNASR_DEVICE", "auto"),
        help="cpu / cuda:0 / mps / auto（默认 auto：CUDA → MPS → CPU）",
    )
    parser.add_argument(
        "--hub",
        type=str.lower,
        default=env_default("FUNASR_HUB", "ms"),
        choices=["ms", "hf"],
        help="模型下载源：ms=ModelScope（默认，国内快）或 hf=Hugging Face；未显式指定时下载失败会自动换另一个源",
    )
    parser.add_argument(
        "-l",
        "--language",
        default=env_default("FUNASR_LANGUAGE"),
        help="语言提示，默认自动识别。nano: zh/en/ja；mlt-nano: 31 个语种代码；sensevoice: zh/en/ja/ko/yue",
    )
    parser.add_argument(
        "--hotwords",
        default=env_default("FUNASR_HOTWORDS"),
        help='热词，逗号分隔，如 "FunASR,通义实验室"（nano / paraformer 支持）',
    )
    parser.add_argument(
        "--no-itn",
        action="store_true",
        help="关闭逆文本规范化（数字、日期保持口述形式）",
    )
    parser.add_argument(
        "-f",
        "--format",
        dest="fmt",
        default="text",
        choices=list(OUTPUT_EXTENSIONS),
        help="输出格式：text（默认）/ json / srt",
    )
    parser.add_argument(
        "-o", "--output-dir", type=Path, help="输出文件写入该目录（默认写在源文件旁边）"
    )
    parser.add_argument(
        "--no-save", action="store_true", help="只输出到 stdout，不写文件"
    )
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="在 stderr 打印耗时等详细信息"
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    args = parse_args(argv)
    if args.output_dir and args.no_save:
        raise SystemExit("❌ --output-dir 与 --no-save 不能同时使用")

    files = expand_inputs(args.inputs)
    language = normalize_language(args.model, args.language)
    hotwords = parse_hotwords(args.hotwords)

    # MPS 上个别算子不受支持时让 PyTorch 回退到 CPU，而不是直接报错。
    # 关掉 tqdm 进度条：它用 \r 覆写且不带换行，会把日志行粘在一起。
    os.environ.setdefault("PYTORCH_ENABLE_MPS_FALLBACK", "1")
    os.environ.setdefault("TQDM_DISABLE", "1")
    device, auto_device = pick_device(args.device)
    model_config = build_model_config(args.model, args.fmt)
    argv_items = sys.argv[1:] if argv is None else argv
    hub_explicit = any(
        item == "--hub" or item.startswith("--hub=") for item in argv_items
    ) or bool(env_default("FUNASR_HUB"))
    hubs = hub_chain(args.hub, hub_explicit)
    gen_kwargs = build_generate_kwargs(
        args.model, args.fmt, language, hotwords, not args.no_itn
    )
    save = not args.no_save
    if save and args.output_dir:
        args.output_dir.mkdir(parents=True, exist_ok=True)

    if args.verbose:
        log(
            f"设备: {device}｜模型: {args.model}｜hub: {args.hub}"
            f"{'' if hub_explicit else '（失败时自动换源）'}｜语言: {language or 'auto'}"
            f"｜热词: {hotwords or '无'}｜格式: {args.fmt}"
        )

    # 自动选到 MPS 时，如果第一个文件就遇到疑似设备错误，整体回退到 CPU 重来。
    attempts = [device] + (["cpu"] if auto_device and device == "mps" else [])
    transcribed: list[tuple[Path, dict, float]] = []
    failures: list[tuple[Path, str]] = []
    active_device = device

    with tempfile.TemporaryDirectory(prefix="funasr-") as tmp:
        work_dir = Path(tmp)
        for attempt, active_device in enumerate(attempts):
            last_attempt = attempt == len(attempts) - 1
            try:
                transcribed, failures, hub_used = transcribe_batch(
                    files,
                    args.model,
                    model_config,
                    gen_kwargs,
                    active_device,
                    work_dir,
                    allow_fallback=not last_attempt,
                    hubs=hubs,
                )
                break
            except Exception as exc:
                if last_attempt:
                    raise SystemExit(
                        f"❌ 在设备 {active_device} 上加载/推理失败: {describe_error(exc)}"
                    ) from exc
                log(f"⚠️  MPS 推理失败（{describe_error(exc)}），回退到 CPU 重新开始")

    # 写文件 + stderr 摘要；stdout 的内容最后统一输出。
    multi = len(files) > 1
    rendered: list[tuple[Path, str, Any, str, dict[str, Any]]] = []
    written: dict[Path, Path] = {}
    for path, result, elapsed in transcribed:
        duration = audio_duration(path)
        meta = {
            "path": str(path.resolve()),
            "model": args.model,
            "model_id": model_config["model"],
            "device": active_device,
            "hub": hub_used,
            "language": language or "auto",
            "hotwords": hotwords,
            "audio_duration_s": round(duration, 3) if duration is not None else None,
            "elapsed_s": round(elapsed, 3),
            "rtf": round(elapsed / duration, 4) if duration else None,
        }
        content, payload, ext = render_result(args.fmt, result, meta)
        rendered.append((path, content, payload, ext, meta))

        out_path = output_path_for(path, ext, args.output_dir) if save else None
        if out_path:
            if out_path in written:
                log(f"⚠️  多个输入映射到同一输出文件，后者会覆盖前者: {out_path}")
            out_path.write_text(content, encoding="utf-8")
            written[out_path] = path

        chars = len(clean_text(result.get("text", "")))
        timing = f"{meta['elapsed_s']}s" + (
            f"，rtf {meta['rtf']}" if meta["rtf"] is not None else ""
        )
        target = f"{path.name} → {out_path}" if out_path else path.name
        if chars:
            log(f"✓ {target}  [{args.model}/{active_device}，{timing}，{chars} 字]")
            warning = repetition_warning(clean_text(result.get("text", "")))
            if warning:
                hint = (
                    "音频可能不是中/英/日，试试 -m mlt-nano"
                    if args.model == "nano"
                    else "请人工核对结果"
                )
                log(f"⚠️  {path.name} 疑似幻觉重复：{warning}；{hint}")
        else:
            log(f"⚠️  {target}  未识别到语音  [{args.model}/{active_device}，{timing}]")

    if args.fmt == "json":
        sys.stdout.write(
            json.dumps([item[2] for item in rendered], ensure_ascii=False, indent=2)
            + "\n"
        )
    else:
        for path, content, _, _, _ in rendered:
            if multi:
                sys.stdout.write(f"# {path}\n")
            sys.stdout.write(content.rstrip("\n") + "\n\n")

    if failures:
        log(f"❌ {len(failures)} 个文件失败，{len(transcribed)} 个成功")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
