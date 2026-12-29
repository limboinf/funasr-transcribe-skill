#!/bin/bash
# SECURITY MANIFEST:
#   Environment variables accessed: HOME, XDG_CACHE_HOME, FUNASR_TRANSCRIBE_VENV
#   External endpoints called: none directly (Python process downloads models from ModelScope/Hugging Face on first run)
#   Local files read: input audio/video file(s), scripts/transcribe.py, the selected virtual environment
#   Local files written: transcript file(s) (.txt/.json/.srt) next to the input audio or under --output-dir

set -euo pipefail

# 隔离宿主环境（如 Agent/IDE 注入的 PYTHONPATH/PYTHONHOME），避免不同 Python 版本的 C 扩展污染独立 venv
unset PYTHONPATH PYTHONHOME

# 与 install.sh 保持同一解析顺序：FUNASR_TRANSCRIBE_VENV → $XDG_CACHE_HOME/funasr-transcribe/venv → ~/.cache/funasr-transcribe/venv
VENV_DIR="${FUNASR_TRANSCRIBE_VENV:-${XDG_CACHE_HOME:-$HOME/.cache}/funasr-transcribe/venv}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$VENV_DIR/bin/python"

if [ $# -lt 1 ]; then
    echo "用法: $0 <audio_file_or_dir> [更多文件或目录...] [选项]"
    echo ""
    echo "示例:"
    echo "  $0 recording.wav"
    echo "  $0 a.mp3 b.m4a ~/recordings/            # 批量：模型只加载一次"
    echo "  $0 talk.mp4 --hotwords \"FunASR,通义\"       # 视频抽音轨 + 热词"
    echo "  $0 meeting.wav -f srt -o ./subs         # 生成 SRT 字幕"
    echo "  $0 -h                                   # 查看全部选项"
    exit 1
fi

if [ ! -x "$PYTHON" ]; then
    echo "❌ 错误：FunASR 未安装或虚拟环境不完整: $VENV_DIR"
    echo ""
    echo "请先运行安装脚本（首次会下载 Python 依赖，模型在第一次转录时下载）："
    echo "  bash $SCRIPT_DIR/install.sh"
    echo "环境损坏时可强制重建："
    echo "  bash $SCRIPT_DIR/install.sh --force"
    echo "指定其他环境位置："
    echo "  FUNASR_TRANSCRIBE_VENV=/path/to/venv bash $SCRIPT_DIR/install.sh"
    exit 1
fi

export PYTHONIOENCODING=utf-8
exec "$PYTHON" "$SCRIPT_DIR/transcribe.py" "$@"
