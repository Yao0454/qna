#!/usr/bin/env bash
# 启动本地语音服务：流式识别用 CPU，流式朗读用显卡（约 3 GB 显存）。前台运行，Ctrl+C 停止。
# 首次运行会下载 CUDA 运行库等依赖，约 700 MB。模型的下载方法见 services/speech/README.md。
set -euo pipefail
. "$(dirname "$0")/env.sh"
cd "$ROOT/services/speech"
uv sync --frozen --no-dev
exec .venv/bin/speech
