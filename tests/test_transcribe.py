"""transcribe.py 的轻量测试：注入假的 funasr 模块，不安装依赖、不下载模型即可运行。

运行：python3 -m unittest discover -s tests -v
"""

import contextlib
import importlib.util
import io
import sys
import tempfile
import types
import unittest
from pathlib import Path


class FakeAutoModel:
    """记录构造参数；可按 hub 配置加载失败，模拟首次下载/设备错误。"""

    init_kwargs = None
    generate_kwargs = None
    fail_on_hub = {}  # hub -> 要抛出的异常
    results = [{"text": "你好。", "sentence_info": []}]

    def __init__(self, **kwargs):
        type(self).init_kwargs = kwargs
        error = type(self).fail_on_hub.get(kwargs.get("hub"))
        if error is not None:
            raise error

    def generate(self, **kwargs):
        type(self).generate_kwargs = kwargs
        return type(self).results


funasr = types.ModuleType("funasr")
funasr.AutoModel = FakeAutoModel
funasr_utils = types.ModuleType("funasr.utils")
postprocess_utils = types.ModuleType("funasr.utils.postprocess_utils")
postprocess_utils.rich_transcription_postprocess = lambda text: f"clean:{text}"
sys.modules["funasr"] = funasr
sys.modules["funasr.utils"] = funasr_utils
sys.modules["funasr.utils.postprocess_utils"] = postprocess_utils

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "transcribe.py"
SPEC = importlib.util.spec_from_file_location("transcribe", SCRIPT_PATH)
transcribe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(transcribe)


class ModelConfigTest(unittest.TestCase):
    def test_nano_config_is_hub_agnostic_and_requests_vad(self):
        config = transcribe.build_model_config("nano", "text")

        self.assertEqual(
            config,
            {
                "model": "FunAudioLLM/Fun-ASR-Nano-2512",
                "vad_model": "fsmn-vad",
                "vad_kwargs": {"max_single_segment_time": 30000},
                "trust_remote_code": False,
            },
        )
        for hub in ("ms", "hf"):
            self.assertEqual(
                transcribe.model_config_for_hub("nano", config, hub)["model"],
                "FunAudioLLM/Fun-ASR-Nano-2512",
            )

    def test_sensevoice_adds_punctuation_only_for_timestamped_output(self):
        plain = transcribe.build_model_config("sensevoice", "text")
        srt = transcribe.build_model_config("sensevoice", "srt")

        self.assertNotIn("punc_model", plain)
        self.assertEqual(srt["punc_model"], "ct-punc")

    def test_sensevoice_uses_the_hugging_face_repository_id_on_hf(self):
        config = transcribe.build_model_config("sensevoice", "text")

        self.assertEqual(
            transcribe.model_config_for_hub("sensevoice", config, "ms"),
            {**config, "hub": "ms", "model": "iic/SenseVoiceSmall"},
        )
        self.assertEqual(
            transcribe.model_config_for_hub("sensevoice", config, "hf"),
            {**config, "hub": "hf", "model": "FunAudioLLM/SenseVoiceSmall"},
        )

    def test_hub_chain_only_expands_when_not_explicit(self):
        self.assertEqual(transcribe.hub_chain("ms", explicit=True), ["ms"])
        self.assertEqual(transcribe.hub_chain("ms", explicit=False), ["ms", "hf"])
        self.assertEqual(transcribe.hub_chain("hf", explicit=False), ["hf", "ms"])


class GenerateKwargsTest(unittest.TestCase):
    def test_nano_defaults(self):
        self.assertEqual(
            transcribe.build_generate_kwargs("nano", "text", None, [], True),
            {"batch_size": 1, "itn": True},
        )

    def test_nano_language_hotwords_and_timestamps(self):
        gen = transcribe.build_generate_kwargs(
            "nano", "srt", "中文", ["开放时间"], False
        )

        self.assertEqual(
            gen,
            {
                "batch_size": 1,
                "itn": False,
                "language": "中文",
                "hotwords": ["开放时间"],
                "sentence_timestamp": "vad",
                "output_timestamp": True,
                "return_time_stamps": True,
            },
        )

    def test_mlt_nano_mirrors_official_decode_options(self):
        gen = transcribe.build_generate_kwargs("mlt-nano", "text", "韩文", [], True)

        self.assertEqual(
            gen,
            {
                "batch_size": 1,
                "itn": True,
                "llm_kwargs": {"do_sample": False},
                "sentence_timestamp": "vad",
                "language": "韩文",
            },
        )

    def test_paraformer_uses_hotword_string_and_sentence_timestamps(self):
        gen = transcribe.build_generate_kwargs(
            "paraformer", "json", None, ["A", "B"], True
        )

        self.assertEqual(gen["batch_size_s"], 300)
        self.assertEqual(gen["hotword"], "A B")
        self.assertEqual(gen["sentence_timestamp"], True)
        self.assertTrue(gen["output_timestamp"] and gen["return_time_stamps"])
        self.assertNotIn("itn", gen)


class LanguageTest(unittest.TestCase):
    def test_codes_and_chinese_names_are_normalized(self):
        self.assertEqual(transcribe.normalize_language("nano", "zh"), "中文")
        self.assertEqual(transcribe.normalize_language("nano", "英文"), "英文")
        self.assertEqual(transcribe.normalize_language("mlt-nano", "ko"), "韩文")
        self.assertEqual(transcribe.normalize_language("mlt-nano", "tl"), "菲律宾语")
        self.assertEqual(transcribe.normalize_language("sensevoice", "yue"), "yue")

    def test_auto_or_missing_means_no_hint(self):
        for model in transcribe.MODELS:
            self.assertIsNone(transcribe.normalize_language(model, None))
            self.assertIsNone(transcribe.normalize_language(model, "auto"))

    def test_unsupported_language_fails_fast(self):
        with self.assertRaises(SystemExit):
            transcribe.normalize_language("nano", "ko")

    def test_paraformer_ignores_language_with_a_warning(self):
        with contextlib.redirect_stderr(io.StringIO()) as stderr:
            self.assertIsNone(transcribe.normalize_language("paraformer", "ko"))
        self.assertIn("已忽略", stderr.getvalue())


class HotwordTest(unittest.TestCase):
    def test_mixed_separators_and_empty_items(self):
        self.assertEqual(
            transcribe.parse_hotwords("FunASR, 通义实验室，Kimi、 z.ai ,,"),
            ["FunASR", "通义实验室", "Kimi", "z.ai"],
        )
        self.assertEqual(transcribe.parse_hotwords(None), [])
        self.assertEqual(transcribe.parse_hotwords("  "), [])


class TextCleanupTest(unittest.TestCase):
    def tearDown(self):
        transcribe.configure_text_cleaner("nano")

    def test_regex_fallback_strips_rich_tags(self):
        transcribe.configure_text_cleaner("nano")
        self.assertEqual(
            transcribe.clean_text("<|zh|><|NEUTRAL|><|Speech|><|withitn|>你好。"),
            "你好。",
        )
        self.assertEqual(transcribe.clean_text(None), "")

    def test_sensevoice_prefers_the_official_postprocessor(self):
        transcribe.configure_text_cleaner("sensevoice")
        self.assertEqual(
            transcribe.clean_text("<|zh|><|NEUTRAL|>你好。"),
            "clean:<|zh|><|NEUTRAL|>你好。",
        )

    def test_extracting_text_from_malformed_results(self):
        for result in (None, [], [{}], [{"text": None}], "unexpected"):
            with self.subTest(result=result):
                self.assertEqual(
                    transcribe.clean_text(
                        (result or [{}])[0].get("text")
                        if isinstance(result, list)
                        and result
                        and isinstance(result[0], dict)
                        else None
                    ),
                    "",
                )


class HallucinationWarningTest(unittest.TestCase):
    def test_normal_text_has_no_warning(self):
        self.assertIsNone(
            transcribe.repetition_warning(
                "开饭时间早上九点至下午五点。呢几个字都表达唔到我想讲嘅意思。"
            )
        )

    def test_repeated_sentences_and_phrases_are_flagged(self):
        self.assertIn(
            "连续出现 6 次", transcribe.repetition_warning("早めに、はい。" * 6)
        )
        self.assertIn(
            "出现了", transcribe.repetition_warning("ちょっと毎日、早めに、はい、" * 10)
        )


class SubtitleTest(unittest.TestCase):
    def test_srt_time_format(self):
        self.assertEqual(transcribe.format_srt_time(3723001), "01:02:03,001")
        self.assertEqual(transcribe.format_srt_time(-5), "00:00:00,000")

    def test_short_adjacent_cues_are_merged_by_the_official_rules(self):
        segments = [
            {"start": 0, "end": 1500, "text": "今天"},
            {"start": 1600, "end": 3000, "text": "天气很好。"},
            {"start": 3100, "end": 5000, "text": "我们出去吧"},
            {"start": 9000, "end": 12000, "text": "Let's go,"},
            {"start": 12000, "end": 14000, "text": "outside"},
            {"start": 15000, "end": 16000, "text": "now"},
        ]
        merged = transcribe.merge_cues(segments)

        # 只有“≤2 字”或“以续接标点结尾”的前一条才会吸收下一条；句号结尾、间隔过大都不合并。
        self.assertEqual(
            [(seg["start"], seg["end"], seg["text"]) for seg in merged],
            [
                (0, 3000, "今天天气很好。"),
                (3100, 5000, "我们出去吧"),
                (9000, 14000, "Let's go, outside"),
                (15000, 16000, "now"),
            ],
        )

    def test_srt_falls_back_to_one_cue_without_segments(self):
        srt = transcribe.format_srt([], "全文", 2.5)

        self.assertEqual(srt, "1\n00:00:00,000 --> 00:00:02,500\n全文\n")

    def test_render_result_json_payload(self):
        content, payload, ext = transcribe.render_result(
            "json",
            {
                "text": "你好。",
                "sentence_info": [{"start": 0, "end": 900, "text": "你好。"}],
            },
            {
                "path": "/tmp/a.wav",
                "model": "nano",
                "model_id": "FunAudioLLM/Fun-ASR-Nano-2512",
                "device": "cpu",
                "hub": "ms",
                "language": "auto",
                "hotwords": [],
                "audio_duration_s": 1.0,
                "elapsed_s": 0.5,
                "rtf": 0.5,
            },
        )

        self.assertEqual(ext, "json")
        self.assertEqual(payload["file"], "a.wav")
        self.assertEqual(
            payload["segments"], [{"start": 0, "end": 900, "text": "你好。"}]
        )
        self.assertIn('"text": "你好。"', content)


class FallbackDecisionTest(unittest.TestCase):
    def test_device_errors_are_distinguished_from_audio_and_download_errors(self):
        self.assertTrue(
            transcribe.looks_like_device_error(
                RuntimeError("MPS backend not implemented")
            )
        )
        self.assertFalse(
            transcribe.looks_like_device_error(
                RuntimeError("Failed to load audio: bad file")
            )
        )
        self.assertTrue(
            transcribe.looks_like_download_error(
                ConnectionError("Max retries exceeded")
            )
        )
        self.assertFalse(
            transcribe.looks_like_download_error(
                RuntimeError("MPS backend out of memory")
            )
        )


class LoadModelTest(unittest.TestCase):
    def setUp(self):
        FakeAutoModel.init_kwargs = None
        FakeAutoModel.fail_on_hub = {}
        self.config = transcribe.build_model_config("nano", "text")
        self.quiet = contextlib.redirect_stderr(io.StringIO())
        self.quiet.__enter__()

    def tearDown(self):
        self.quiet.__exit__(None, None, None)

    def test_download_failure_switches_hub(self):
        FakeAutoModel.fail_on_hub = {
            "ms": ConnectionError("HTTPSConnectionPool: Max retries exceeded")
        }

        model, hub = transcribe.load_model("nano", self.config, "cpu", ["ms", "hf"])

        self.assertEqual(hub, "hf")
        self.assertEqual(FakeAutoModel.init_kwargs["hub"], "hf")
        self.assertEqual(FakeAutoModel.init_kwargs["device"], "cpu")
        self.assertFalse(FakeAutoModel.init_kwargs["trust_remote_code"])

    def test_device_failure_does_not_trigger_a_second_download(self):
        FakeAutoModel.fail_on_hub = {"ms": RuntimeError("MPS backend out of memory")}

        with self.assertRaises(RuntimeError):
            transcribe.load_model("nano", self.config, "mps", ["ms", "hf"])
        self.assertEqual(FakeAutoModel.init_kwargs["hub"], "ms")

    def test_explicit_hub_failure_is_reported(self):
        FakeAutoModel.fail_on_hub = {"hf": ConnectionError("connection reset by peer")}

        with self.assertRaisesRegex(RuntimeError, "所有模型源都加载失败"):
            transcribe.load_model("nano", self.config, "cpu", ["hf"])


class EndToEndTest(unittest.TestCase):
    def setUp(self):
        FakeAutoModel.init_kwargs = None
        FakeAutoModel.generate_kwargs = None
        FakeAutoModel.fail_on_hub = {}
        FakeAutoModel.results = [{"text": "你好。", "sentence_info": []}]
        self.tmp = tempfile.TemporaryDirectory()
        self.audio = Path(self.tmp.name) / "audio.wav"
        self.audio.write_bytes(b"RIFF")
        self._pick_device = transcribe.pick_device
        transcribe.pick_device = lambda requested: ("cpu", False)

    def tearDown(self):
        transcribe.pick_device = self._pick_device
        self.tmp.cleanup()

    def run_main(self, argv):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = transcribe.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def test_single_file_prints_only_the_transcript_and_writes_a_sibling_txt(self):
        code, stdout, stderr = self.run_main([str(self.audio)])

        self.assertEqual(code, 0)
        self.assertEqual(stdout, "你好。\n\n")
        self.assertIn("✓", stderr)
        self.assertEqual(
            self.audio.with_suffix(".txt").read_text(encoding="utf-8"), "你好。"
        )
        self.assertEqual(FakeAutoModel.generate_kwargs["input"], str(self.audio))

    def test_batch_json_is_an_array_with_one_entry_per_file(self):
        second = Path(self.tmp.name) / "second.mp3"
        second.write_bytes(b"ID3")
        out_dir = Path(self.tmp.name) / "out"

        code, stdout, _ = self.run_main(
            [str(self.audio), str(second), "-f", "json", "-o", str(out_dir)]
        )

        self.assertEqual(code, 0)
        self.assertEqual(
            [entry["file"] for entry in __import__("json").loads(stdout)],
            ["audio.wav", "second.mp3"],
        )
        self.assertTrue((out_dir / "audio.json").is_file())
        self.assertTrue((out_dir / "second.json").is_file())
        self.assertEqual(FakeAutoModel.init_kwargs["hub"], "ms")

    def test_missing_file_fails_before_loading_the_model(self):
        with self.assertRaises(SystemExit):
            transcribe.main([str(Path(self.tmp.name) / "missing.wav")])
        self.assertIsNone(FakeAutoModel.init_kwargs)


if __name__ == "__main__":
    unittest.main()
