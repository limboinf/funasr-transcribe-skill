# FunASR Transcribe Skill

[![skills.sh](https://skills.sh/b/limboinf/funasr-transcribe-skill)](https://skills.sh/limboinf/funasr-transcribe-skill)

Local speech-to-text for audio and video files, built on Alibaba FunASR's **Fun-ASR-Nano** model family. The default model handles Mandarin, Chinese dialects and regional accents, mixed Chinese-English, and Japanese; an optional 31-language model covers Korean, Cantonese, Vietnamese, Arabic, and more. Inference stays on your machine and needs no API key.

中文说明请见 [README.zh-CN.md](README.zh-CN.md)。

## Highlights

- Local inference with no paid transcription API and no API key
- Default model `Fun-ASR-Nano-2512` (800M, released December 2025) with native punctuation, inverse text normalization, and hotwords
- Batch transcription of many files or a whole folder with a single model load
- Plain text, timestamped JSON, or SRT subtitles
- Automatic device selection: CUDA → Apple MPS → CPU (with CPU fallback if MPS fails); ModelScope → Hugging Face fallback for the first model download
- Accepts video containers (`mp4`, `mov`, `mkv`, `webm`) by extracting audio with `ffmpeg`
- Clean stdout (transcript only); logs, timing, and warnings go to stderr

## Install the Skill

Use the open Agent Skills CLI. The package name is plural: `skills`.

```bash
npx skills add limboinf/funasr-transcribe-skill
```

Follow the CLI prompts to choose an agent and project or global scope. See the official [skills CLI documentation](https://skills.sh/docs/cli) for additional options.

Installing the skill makes its instructions and scripts available to your agent. The first transcription also needs a local Python runtime environment; the agent can set it up automatically, or you can run the setup manually from the installed skill directory:

```bash
bash scripts/install.sh
```

To use only the scripts without installing the skill:

```bash
git clone https://github.com/limboinf/funasr-transcribe-skill.git
cd funasr-transcribe-skill
bash scripts/install.sh
```

Setup installs `funasr>=1.5.0`, `torch>=2.3`, `torchaudio`, `modelscope`, and `huggingface_hub`. If the environment already exists it is upgraded in place; `--force` rebuilds it. When `uv` is on `PATH` it is used to speed up installation.

## Usage

```bash
bash scripts/transcribe.sh /path/to/audio.m4a
```

More examples:

```bash
bash scripts/transcribe.sh a.wav b.ogg ~/recordings/           # batch: model loads once
bash scripts/transcribe.sh meeting.wav --hotwords "FunASR,通义实验室"
bash scripts/transcribe.sh talk.mp4 -f srt -o ./subs           # subtitles from a video
bash scripts/transcribe.sh clip.mp3 -m mlt-nano -l ko          # 31-language model, Korean
bash scripts/transcribe.sh clip.wav -m sensevoice -d cpu       # fastest on CPU
bash scripts/transcribe.sh -h                                  # all options
```

Supported inputs are `.wav`, `.flac`, `.mp3`, `.ogg`, `.opus`, `.m4a`, `.aac`, and the video containers `.mp4`, `.mov`, `.mkv`, `.webm` (audio extracted with `ffmpeg`). A directory argument transcribes every supported file inside it, non-recursively.

Output behavior:

- Prints the transcript to stdout (for batch input each file is preceded by a `# <path>` header; `-f json` prints a JSON array)
- Writes `<name>.txt` next to the source audio by default, or `<name>.json` / `<name>.srt` into `--output-dir`
- Prints a per-file summary (timing, RTF, character count, warnings) to stderr
- Exits with code 1 if any file failed, after processing the rest

## Models

| `--model` | Checkpoint | Best for |
| --- | --- | --- |
| `nano` (default) | `FunAudioLLM/Fun-ASR-Nano-2512` | Chinese + 7 dialect groups / 26 regional accents, English, Japanese; hotwords; punctuation built in |
| `mlt-nano` | `FunAudioLLM/Fun-ASR-MLT-Nano-2512` | 31 languages including Korean, Cantonese, Vietnamese, Thai, Arabic, and European languages |
| `sensevoice` | `iic/SenseVoiceSmall` | Fastest on CPU; Chinese, English, Japanese, Korean, Cantonese |
| `paraformer` | `paraformer-zh` (SeACo-Paraformer-large) | Mandarin-only route with character-level timestamps |

Fun-ASR-Nano does not support Korean and other languages outside Chinese/English/Japanese; feeding it such audio can produce repetition hallucinations, which the script detects and warns about. Use `mlt-nano` for those languages.

Measured on an Apple M4 Pro with 65 seconds of mixed speech (model load excluded): `nano` on MPS 16 s, `nano` on CPU 25 s, `sensevoice` on CPU 3.5 s.

## Runtime Storage

The setup script stores its virtual environment outside the installed skill so skill updates do not erase dependencies. It resolves the location in this order:

1. `FUNASR_TRANSCRIBE_VENV`
2. `$XDG_CACHE_HOME/funasr-transcribe/venv`
3. `$HOME/.cache/funasr-transcribe/venv`

Example override:

```bash
FUNASR_TRANSCRIBE_VENV=/path/to/venv bash scripts/install.sh
```

Older versions of this skill used `~/.openclaw/workspace/funasr_env`. That directory is left untouched; set `FUNASR_TRANSCRIBE_VENV` to it if you want to keep using it.

## Requirements

- Python 3.9–3.12 (3.13 works but is not declared by `funasr` upstream)
- About 1.5 GB for the virtual environment, plus about 2 GB per Nano checkpoint (SenseVoice and Paraformer add roughly 1 GB each)
- 8 GB+ RAM recommended; Apple Silicon Macs use MPS automatically
- `ffmpeg` only for video input or as a decode fallback

## Network, Security, and Privacy

- Audio is processed locally after dependencies and models are available.
- The scripts do not intentionally upload audio to a cloud ASR API.
- Setup downloads Python packages from the configured Tsinghua PyPI mirror (`PIP_INDEX_URL` overrides it).
- First use downloads model weights from ModelScope by default, or from Hugging Face with `--hub hf`; later runs reuse the local cache and work offline.
- Nano checkpoints run through the code built into the `funasr` package; no remote code is executed.
- Generated transcripts remain local unless you move or upload them.
- No API key or secret is required.

Only install and use this skill if you trust its scripts, package mirror, and upstream model providers.

## Troubleshooting

### Python is missing or too old

Install Python 3.12 (or any 3.9–3.12), then rerun `bash scripts/install.sh`. Set `FUNASR_PYTHON=/path/to/python` to choose an interpreter explicitly.

### The environment exists but is broken

```bash
bash scripts/install.sh --force
```

### The first transcription is slow

The first run downloads the model (about 2 GB). ModelScope is fast from mainland China; elsewhere add `--hub hf`, or rely on the automatic fallback. Loading Nano takes about 12 seconds on an M4 Pro; later runs are cached.

### Garbled or looping text

The audio is probably in a language the selected model does not support, for example Korean with the default `nano`. The script prints a warning when it detects repetition hallucinations. Switch to `-m mlt-nano -l ko` (or another language code).

### A name or term is recognized as a homophone

Pass it as a hotword: `--hotwords "开放时间,FunASR"`.

### GPU inference

Nothing to edit: the scripts pick `cuda:0` when CUDA is available and `mps` on Apple Silicon, falling back to CPU if MPS fails. Use `--device` or `FUNASR_DEVICE` to override.

## Development

Run the lightweight checks without installing dependencies or downloading model weights:

```bash
python3 -m unittest discover -s tests -v
bash -n scripts/install.sh scripts/transcribe.sh
python3 -m py_compile scripts/transcribe.py tests/test_transcribe.py
```

`tests/test_transcribe.py` injects a fake `funasr` module, so it runs on a bare Python 3.9+.

- `scripts/install.sh` creates or upgrades the runtime environment
- `scripts/transcribe.sh` validates the environment and launches the Python entrypoint
- `scripts/transcribe.py` loads the model once, transcribes every input, and writes text / JSON / SRT output

## License

MIT
