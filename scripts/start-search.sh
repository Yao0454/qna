#!/usr/bin/env bash
# 启动检索 MCP 服务。前台运行，Ctrl+C 停止。
set -euo pipefail
. "$(dirname "$0")/env.sh"
cd "$ROOT"
uv sync --all-packages --frozen
exec .venv/bin/knowledge-search
