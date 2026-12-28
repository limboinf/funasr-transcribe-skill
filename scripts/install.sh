#!/bin/bash
# SECURITY MANIFEST:
#   Environment variables accessed: HOME, XDG_CACHE_HOME, FUNASR_TRANSCRIBE_VENV, FUNASR_PYTHON, PIP_INDEX_URL
#   External endpoints called: https://pypi.tuna.tsinghua.edu.cn/simple (override with PIP_INDEX_URL)
#   Local files read: scripts/install.sh
#   Local files written: the selected FunASR virtual environment directory
#     (FUNASR_TRANSCRIBE_VENV, else $XDG_CACHE_HOME/funasr-transcribe/venv, else ~/.cache/funasr-transcribe/venv)

set -euo pipefail

# 虚拟环境放在 skill 目录和 Agent 目录之外，这样更新 skill 不会抹掉依赖。
# 解析顺序：FUNASR_TRANSCRIBE_VENV → $XDG_CACHE_HOME/funasr-transcribe/venv → ~/.cache/funasr-transcribe/venv
VENV_DIR="${FUNASR_TRANSCRIBE_VENV:-${XDG_CACHE_HOME:-$HOME/.cache}/funasr-transcribe/venv}"
LEGACY_VENV="$HOME/.openclaw/workspace/funasr_env"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PIP_INDEX_URL="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
# funasr 1.5.0 起内置 Fun-ASR-Nano 推理并带官方 CLI；torch>=2.3 是 Nano 用 sdpa 的下限。
PACKAGES=("funasr>=1.5.0" "torch>=2.3" "torchaudio" "modelscope" "huggingface_hub")
FORCE_REINSTALL=0

if [[ "${1:-}" == "--force" ]]; then
    FORCE_REINSTALL=1
elif [[ $# -gt 0 ]]; then
    echo "用法: $0 [--force]"
    exit 1
fi

echo "=========================================="
echo "FunASR 安装脚本"
echo "=========================================="
echo ""

# 选择 Python：funasr 1.5 官方覆盖 3.8–3.12，这里优先 3.9–3.12，3.13 作为备选并提示。
# 可用 FUNASR_PYTHON 指定解释器。
select_python() {
    local candidates=()
    if [[ -n "${FUNASR_PYTHON:-}" ]]; then
        candidates+=("$FUNASR_PYTHON")
    fi
    candidates+=(python3.12 python3.11 python3.10 python3.9 python3)

    local candidate
    for candidate in "${candidates[@]}"; do
        command -v "$candidate" >/dev/null 2>&1 || continue
        if "$candidate" -c 'import sys; sys.exit(0 if (3, 9) <= sys.version_info[:2] < (3, 13) else 1)' 2>/dev/null; then
            PYTHON_BIN="$(command -v "$candidate")"
            PYTHON_VERSION="$("$PYTHON_BIN" -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}")')"
            return 0
        fi
    done
    for candidate in "${candidates[@]}"; do
        command -v "$candidate" >/dev/null 2>&1 || continue
        if "$candidate" -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 13) else 1)' 2>/dev/null; then
            PYTHON_BIN="$(command -v "$candidate")"
            PYTHON_VERSION="3.13"
            echo "⚠️  只找到 Python 3.13：funasr 官方尚未声明支持，如遇问题请安装 Python 3.12"
            return 0
        fi
    done
    return 1
}

PYTHON="$VENV_DIR/bin/python"

if [[ -x "$PYTHON" && "$FORCE_REINSTALL" -eq 0 ]]; then
    echo "✓ 虚拟环境已存在，将原地检查/升级依赖: $VENV_DIR"
    echo "  （如需重建，请运行: bash $SCRIPT_DIR/install.sh --force）"
else
    if [[ "$FORCE_REINSTALL" -eq 1 ]]; then
        echo "检测到 --force，正在重建虚拟环境: $VENV_DIR"
        rm -rf "$VENV_DIR"
    elif [[ -z "${FUNASR_TRANSCRIBE_VENV:-}" && -d "$LEGACY_VENV" ]]; then
        # 旧版 OpenClaw 路径的环境：不删除、不迁移，只提示如何继续使用。
        echo "ℹ️  发现旧版 OpenClaw 环境，不会自动迁移: $LEGACY_VENV"
        echo "   如需继续使用它：FUNASR_TRANSCRIBE_VENV=$LEGACY_VENV bash $SCRIPT_DIR/install.sh"
        echo ""
    fi

    if ! select_python; then
        echo "❌ 错误：未找到可用的 Python（需要 3.9–3.12）"
        echo "请安装 Python 3.12，或用 FUNASR_PYTHON=/path/to/python 指定解释器"
        exit 1
    fi
    echo "✓ Python 版本: $PYTHON_VERSION ($PYTHON_BIN)"

    echo "创建虚拟环境: $VENV_DIR"
    mkdir -p "$(dirname "$VENV_DIR")"
    if command -v uv >/dev/null 2>&1; then
        echo "  （检测到 uv，使用 uv 创建以加速）"
        uv venv --quiet --python "$PYTHON_BIN" "$VENV_DIR"
    else
        "$PYTHON_BIN" -m venv "$VENV_DIR"
        "$PYTHON" -m pip install --quiet --upgrade pip -i "$PIP_INDEX_URL"
    fi
fi

# 安装/升级依赖（已满足时 pip/uv 不会重复下载，因此这一步也是升级入口）
echo ""
echo "安装 FunASR 及依赖（首次需要几分钟）..."
echo "  包: ${PACKAGES[*]}"
echo "  源: $PIP_INDEX_URL"
if command -v uv >/dev/null 2>&1; then
    uv pip install --quiet --python "$PYTHON" --index-url "$PIP_INDEX_URL" "${PACKAGES[@]}"
else
    "$PYTHON" -m pip --version >/dev/null 2>&1 || "$PYTHON" -m ensurepip --upgrade >/dev/null
    "$PYTHON" -m pip install -i "$PIP_INDEX_URL" "${PACKAGES[@]}"
fi

# 验证安装
echo ""
echo "验证安装..."
"$PYTHON" - <<'EOF'
import sys

try:
    import funasr
    import torch
    import torchaudio
    from funasr import AutoModel  # noqa: F401
except ImportError as exc:
    print(f"❌ FunASR 安装失败: {exc}")
    sys.exit(1)

major, minor = (int(x) for x in funasr.__version__.split(".")[:2])
if (major, minor) < (1, 5):
    print(f"❌ funasr 版本过低: {funasr.__version__}，需要 >= 1.5.0")
    sys.exit(1)

print(f"✓ funasr {funasr.__version__}，torch {torch.__version__}，torchaudio {torchaudio.__version__}")
if torch.cuda.is_available():
    print("✓ 检测到 CUDA，转录将自动使用 GPU")
elif getattr(torch.backends, "mps", None) is not None and torch.backends.mps.is_available():
    print("✓ 检测到 Apple MPS，转录将自动使用 MPS（失败时自动回退 CPU）")
else:
    print("ℹ️  未检测到 GPU，将使用 CPU（可用 -m sensevoice 提速）")
EOF

# 完成
echo ""
echo "=========================================="
echo "✓ 安装完成！"
echo "=========================================="
echo ""
echo "现在可以使用转录功能："
echo "  bash $SCRIPT_DIR/transcribe.sh /path/to/audio.ogg"
echo "  bash $SCRIPT_DIR/transcribe.sh -h          # 查看批量 / 热词 / 字幕 / JSON 等选项"
echo ""
