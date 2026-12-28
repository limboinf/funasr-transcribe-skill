# FunASR Transcribe Skill

[![skills.sh](https://skills.sh/b/limboinf/funasr-transcribe-skill)](https://skills.sh/limboinf/funasr-transcribe-skill)

基于阿里巴巴 FunASR 的 **Fun-ASR-Nano** 模型家族的本地音视频转文字 skill。默认模型覆盖普通话、中文方言与地域口音、中英混合和日文；可选的 31 语种模型支持韩语、粤语、越南语、阿拉伯语等。推理全部在本机完成，不需要 API Key。

英文说明请见 [README.md](README.md)。

## 亮点

- 本地推理，不依赖付费转录 API，也不需要 API Key
- 默认模型 `Fun-ASR-Nano-2512`（800M，2025 年 12 月发布），自带标点、逆文本规范化（ITN）和热词
- 多文件或整个目录批量转录，模型只加载一次
- 可输出纯文本、带时间戳的 JSON 或 SRT 字幕
- 自动选择设备：CUDA → Apple MPS → CPU（MPS 失败回退 CPU）；首次下载模型时 ModelScope 失败自动换 Hugging Face
- 支持视频容器（`mp4`、`mov`、`mkv`、`webm`），用 `ffmpeg` 抽取音轨
- stdout 只输出转录结果；日志、耗时和警告全部走 stderr

## 安装 Skill

使用开放的 Agent Skills CLI。包名是复数形式：`skills`。

```bash
npx skills add limboinf/funasr-transcribe-skill
```

按 CLI 提示选择 Agent 以及项目级或全局安装。更多选项见 [skills CLI 官方文档](https://skills.sh/docs/cli)。

安装 skill 会让你的 Agent 拿到它的说明和脚本。第一次转录还需要本地的 Python 运行环境；Agent 可以自动搭建，你也可以在安装目录里手动运行：

```bash
bash scripts/install.sh
```

只想用脚本、不装 skill：

```bash
git clone https://github.com/limboinf/funasr-transcribe-skill.git
cd funasr-transcribe-skill
bash scripts/install.sh
```

安装会装 `funasr>=1.5.0`、`torch>=2.3`、`torchaudio`、`modelscope`、`huggingface_hub`。环境已存在时原地升级；`--force` 重建。`PATH` 里有 `uv` 时会用它加速。

## 使用方式

```bash
bash scripts/transcribe.sh /path/to/audio.m4a
```

更多示例：

```bash
bash scripts/transcribe.sh a.wav b.ogg ~/recordings/           # 批量：模型只加载一次
bash scripts/transcribe.sh meeting.wav --hotwords "FunASR,通义实验室"
bash scripts/transcribe.sh talk.mp4 -f srt -o ./subs           # 从视频生成字幕
bash scripts/transcribe.sh clip.mp3 -m mlt-nano -l ko          # 31 语种模型，指定韩语
bash scripts/transcribe.sh clip.wav -m sensevoice -d cpu       # CPU 上最快
bash scripts/transcribe.sh -h                                  # 查看全部选项
```

支持的输入：`.wav`、`.flac`、`.mp3`、`.ogg`、`.opus`、`.m4a`、`.aac`，以及视频容器 `.mp4`、`.mov`、`.mkv`、`.webm`（用 `ffmpeg` 抽音轨）。传入目录时会转录其中所有受支持的文件，不递归。

输出行为：

- 识别文本输出到标准输出（批量时每个文件前有一行 `# <路径>`；`-f json` 输出 JSON 数组）
- 默认在源音频旁写入 `<文件名>.txt`，或把 `.json` / `.srt` 写入 `--output-dir`
- 每个文件的摘要（耗时、RTF、字数、警告）输出到 stderr
- 任一文件失败会在处理完其余文件后以退出码 1 结束

## 模型

| `--model` | 模型 | 适用场景 |
| --- | --- | --- |
| `nano`（默认） | `FunAudioLLM/Fun-ASR-Nano-2512` | 中文 + 7 大方言 / 26 种口音、英文、日文；热词；自带标点 |
| `mlt-nano` | `FunAudioLLM/Fun-ASR-MLT-Nano-2512` | 31 个语种：韩语、粤语、越南语、泰语、阿拉伯语及欧洲语言等 |
| `sensevoice` | `iic/SenseVoiceSmall` | CPU 上最快；中/英/日/韩/粤 |
| `paraformer` | `paraformer-zh`（SeACo-Paraformer-large） | 纯中文路线，字级时间戳 |

Fun-ASR-Nano 不支持韩语等中/英/日以外的语言，硬喂会出现重复幻觉，脚本检测到后会给出警告。这些语言请用 `mlt-nano`。

在 Apple M4 Pro 上用 65 秒混合语音实测（不含模型加载）：`nano` MPS 16 秒，`nano` CPU 25 秒，`sensevoice` CPU 3.5 秒。

## 运行时存储

安装脚本把虚拟环境放在 skill 目录之外，这样更新 skill 不会抹掉依赖。解析顺序：

1. `FUNASR_TRANSCRIBE_VENV`
2. `$XDG_CACHE_HOME/funasr-transcribe/venv`
3. `$HOME/.cache/funasr-transcribe/venv`

示例：

```bash
FUNASR_TRANSCRIBE_VENV=/path/to/venv bash scripts/install.sh
```

旧版本使用 `~/.openclaw/workspace/funasr_env`。该目录不会被改动；想继续用它就把 `FUNASR_TRANSCRIBE_VENV` 指向它。

## 环境要求

- Python 3.9–3.12（3.13 可用，但 `funasr` 上游未声明支持）
- 虚拟环境约 1.5 GB，每个 Nano 模型约 2 GB（SenseVoice、Paraformer 各约 1 GB）
- 建议 8 GB 以上内存；Apple Silicon Mac 自动使用 MPS
- `ffmpeg` 仅在处理视频或作为解码回退时需要

## 网络、安全与隐私

- 在依赖和模型准备好之后，音频全部在本地处理。
- 这些脚本不会主动把音频上传到云端转录 API。
- 安装阶段从配置的清华 PyPI 镜像下载 Python 依赖（可用 `PIP_INDEX_URL` 覆盖）。
- 第一次使用时默认从 ModelScope 下载模型权重，加 `--hub hf` 改用 Hugging Face；之后的运行走本地缓存，可离线。
- Nano 系列模型通过 `funasr` 包内置代码运行，不执行远程代码。
- 生成的转录文本默认保存在本地，除非你自行移动或上传。
- 不需要 API Key 或任何密钥。

只有在你信任这些脚本、依赖镜像和上游模型提供方时，才建议安装和使用这个 skill。

## 故障排查

### 找不到 `python3` 或版本过旧

请安装 Python 3.12（或 3.9–3.12 任一版本），然后重新运行 `bash scripts/install.sh`。可用 `FUNASR_PYTHON=/path/to/python` 指定解释器。

### 环境损坏

```bash
bash scripts/install.sh --force
```

### 首次运行很慢

第一次运行需要下载模型（约 2 GB）。国内用 ModelScope 很快；海外可加 `--hub hf`，或者依赖自动换源。模型加载本身在 M4 Pro 上约 12 秒，之后会走缓存。

### 识别结果乱码或不断重复

音频很可能不是当前模型支持的语种，例如用默认的 `nano` 处理韩语。脚本检测到重复幻觉时会在 stderr 打印警告。请改用 `-m mlt-nano -l ko`（或其他语种代码）。

### 专有名词被识别成同音词

把它作为热词传入：`--hotwords "开放时间,FunASR"`。

### GPU 推理

无需改代码：检测到 CUDA 时自动用 `cuda:0`，Apple Silicon 自动用 MPS，MPS 失败回退 CPU。可用 `--device` 或 `FUNASR_DEVICE` 覆盖。

## 开发

不安装依赖、不下载模型即可运行的轻量检查：

```bash
python3 -m unittest discover -s tests -v
bash -n scripts/install.sh scripts/transcribe.sh
python3 -m py_compile scripts/transcribe.py tests/test_transcribe.py
```

`tests/test_transcribe.py` 会注入一个假的 `funasr` 模块，所以只要有 Python 3.9+ 就能跑。

- `scripts/install.sh` 创建或原地升级运行环境
- `scripts/transcribe.sh` 负责校验环境并启动 Python 入口脚本
- `scripts/transcribe.py` 只加载一次模型，转录全部输入并写出文本 / JSON / SRT

## License

MIT
