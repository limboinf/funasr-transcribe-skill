---
name: funasr-transcribe
description: Transcribes local audio and video (wav, mp3, m4a, ogg, flac, mp4, mov) to text with FunASR's Fun-ASR-Nano models, without cloud ASR APIs. Use for Mandarin, Chinese dialects and regional accents, mixed Chinese-English, Japanese, or 31 other languages; for hotwords, batch transcription of many files or a folder, SRT subtitles, and timestamped JSON. Triggers - 转录, 转写, 语音转文字, 会议录音转文字, transcribe, speech to text, generate subtitles (字幕) from a recording.
homepage: https://github.com/limboinf/funasr-transcribe-skill
compatibility: Requires Python 3.9–3.12, network access during setup and the first model download (about 2 GB), and a CPU with 8 GB+ RAM; CUDA and Apple MPS are used automatically when present.
metadata:
  clawdbot:
    emoji: "🎙️"
    requires:
      env: []
    files: ["README.md", "README.zh-CN.md", "LICENSE", "scripts/*"]
---

# FunASR Transcribe

Transcribe audio and video locally with FunASR. The default model is `Fun-ASR-Nano-2512`, the flagship for Chinese (including 7 dialect groups and 26 regional accents), English, and Japanese. The workflow prints plain text and writes a sibling `.txt` file without sending audio to a cloud transcription API, and it needs no API key.

## When to Use

- The user wants to transcribe `.wav`, `.flac`, `.mp3`, `.ogg`, `.opus`, `.m4a`, or `.aac` files, or extract speech from `.mp4` / `.mov` / `.mkv` / `.webm` video.
- The recording is Mandarin, dialect or accented Chinese, mixed Chinese-English, or Japanese; with `-m mlt-nano`, one of 31 languages such as Korean, Cantonese, Vietnamese, Thai, or Arabic.
- The user wants hotwords for names and domain terms, SRT subtitles, timestamped segments, or a whole folder transcribed in one go.
- The user prefers local inference for privacy, cost, or offline reuse after setup.

Do not use this skill when the user forbids local dependency installation or all network access and the dependencies/models are not already cached.

## Workflow

Resolve the commands below relative to this skill's directory.

1. If the runtime environment does not exist, explain that setup downloads Python packages (about 1.5 GB) and that the first transcription downloads model weights (about 2 GB), then run:

```bash
bash scripts/install.sh
```

2. Transcribe the requested audio:

```bash
bash scripts/transcribe.sh /path/to/audio.m4a
```

3. Return the transcript and the output path to the user. The script prints the transcript to stdout, writes `<audio_filename>.txt` beside the source audio, and prints a per-file summary (timing, warnings) to stderr.

Common variants; `bash scripts/transcribe.sh -h` lists every option:

```bash
bash scripts/transcribe.sh a.wav b.ogg ~/recordings/           # batch: the model loads once
bash scripts/transcribe.sh meeting.wav --hotwords "FunASR,通义实验室"
bash scripts/transcribe.sh talk.mp4 -f srt -o ./subs           # SRT subtitles from a video
bash scripts/transcribe.sh talk.wav -f json                    # timestamped JSON array
bash scripts/transcribe.sh clip.mp3 -m mlt-nano -l ko          # 31-language model, Korean
bash scripts/transcribe.sh clip.wav -m sensevoice -d cpu       # fastest on CPU
```

To rebuild a broken or outdated runtime environment:

```bash
bash scripts/install.sh --force
```

## Runtime Storage

The setup script stores its virtual environment outside the installed skill so skill updates do not erase dependencies. It resolves the location in this order:

1. `FUNASR_TRANSCRIBE_VENV`
2. `$XDG_CACHE_HOME/funasr-transcribe/venv`
3. `$HOME/.cache/funasr-transcribe/venv`

Existing OpenClaw environments at `~/.openclaw/workspace/funasr_env` are neither deleted nor migrated; point `FUNASR_TRANSCRIBE_VENV` at one to keep using it.

## Models

| `--model` | Checkpoint | Best for | Notes |
| --- | --- | --- | --- |
| `nano` (default) | `FunAudioLLM/Fun-ASR-Nano-2512` (800M) | Chinese + dialects/accents, English, Japanese | Native punctuation and ITN, hotwords. No reliable word timestamps (VAD segment times only). Unsupported languages can trigger repetition hallucinations; the script warns when it detects one. |
| `mlt-nano` | `FunAudioLLM/Fun-ASR-MLT-Nano-2512` (800M) | 31 languages incl. Korean, Cantonese, Vietnamese, Thai, Arabic, European languages | `--language` takes ISO codes (`ko`, `yue`, `ar`, ...). |
| `sensevoice` | `iic/SenseVoiceSmall` (`FunAudioLLM/SenseVoiceSmall` on Hugging Face) | Fastest on CPU; zh/en/ja/ko/yue | Non-autoregressive; about 4x faster than Nano on an M4 Pro CPU. Rich tags are cleaned with FunASR's `rich_transcription_postprocess`. |
| `paraformer` | `paraformer-zh` (SeACO-Paraformer-large) | Mandarin-only with character-level timestamps | Legacy route; also supports hotwords. |

All routes add FSMN-VAD for long audio; `sensevoice` and `paraformer` add CT-Transformer punctuation when timestamps are requested. Nano checkpoints run through the code built into the `funasr` package (`trust_remote_code=False`). Model weights come from ModelScope by default; if that download fails and `--hub` was not given, the script retries from Hugging Face (`--hub` forces one source).

Measured on an Apple M4 Pro (65 s of mixed speech, model load excluded): `nano` on MPS 16 s, `nano` on CPU 25 s, `sensevoice` on CPU 3.5 s.

## Environment Variables

CLI flags take precedence over these.

| Variable | Purpose | Default |
| --- | --- | --- |
| `FUNASR_TRANSCRIBE_VENV` | Virtual environment location (also read by `install.sh`) | see Runtime Storage |
| `FUNASR_DEVICE` | `cpu`, `cuda:0`, `mps`, or `auto` | `auto` (CUDA → MPS → CPU) |
| `FUNASR_MODEL` / `FUNASR_HUB` | Default model / model source (`ms` or `hf`) | `nano` / `ms` |
| `FUNASR_LANGUAGE` / `FUNASR_HOTWORDS` | Default language hint / hotwords | none |
| `FUNASR_PYTHON`, `PIP_INDEX_URL` | Used by `install.sh` only | auto-detected Python 3.9–3.12, Tsinghua PyPI mirror |

## External Endpoints

| Endpoint | Purpose | Data sent |
| --- | --- | --- |
| `https://pypi.tuna.tsinghua.edu.cn/simple` (or `PIP_INDEX_URL`) | Install Python packages during setup | Package names and installer metadata requested by `pip` / `uv` |
| ModelScope (default) and Hugging Face endpoints used by FunASR | Download model files on first run (about 2 GB for each Nano checkpoint) | Model identifiers and standard HTTP request metadata |

Downloads are cached under `~/.cache/modelscope` or `~/.cache/huggingface`; later runs work offline. The scripts pass `disable_update=True` so FunASR does not check the hub for newer revisions on startup.

## Security & Privacy

- Audio files are read from the local machine and processed locally by FunASR.
- The transcription flow does not intentionally upload audio content to a cloud ASR API.
- Network access is still required during setup and first-run model download.
- Transcripts are written next to the source audio (or to `--output-dir`); temporary WAV files extracted by `ffmpeg` live in a temp directory that is deleted on exit.
- This skill does not require API keys or other secrets by default.

## Trust Statement

By using this skill, package and model downloads may be fetched from third-party upstream sources such as the configured PyPI mirror and model hosting providers. Only install and use this skill if you trust those upstream sources.

## Troubleshooting

- `python3` not found or too old: install Python 3.9–3.12 and rerun `scripts/install.sh`. Set `FUNASR_PYTHON=/path/to/python` to pick an interpreter.
- Environment broken: rerun `scripts/install.sh --force` to recreate the virtual environment.
- First transcription is slow: the initial model download (about 2 GB) takes a few minutes; loading Nano itself takes about 12 s on an M4 Pro.
- Garbled or looping text: the audio is probably in a language the model does not support (for example Korean with the default `nano`). The script prints a warning when it detects repetition hallucinations. Switch to `-m mlt-nano -l <code>`.
- Wrong homophone for a name or term (e.g. 开饭 vs 开放): pass `--hotwords`.
- Slow on a Mac: leave `--device` at `auto` so MPS is used; `-m sensevoice` is the fastest route on CPU.
- Video or odd audio fails to decode: install `ffmpeg`; the script uses it for video containers and as a decode fallback.
