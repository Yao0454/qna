#!/usr/bin/env bash
# 启动智能体后端。前台运行，Ctrl+C 停止。
set -euo pipefail
. "$(dirname "$0")/env.sh"
cd "$ROOT"
uv sync --all-packages --frozen
exec .venv/bin/agent
