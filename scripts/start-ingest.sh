#!/usr/bin/env bash
# 启动入库 MCP 服务（解析、切片、向量化、写入 Qdrant）。前台运行，Ctrl+C 停止。
set -euo pipefail
. "$(dirname "$0")/env.sh"
cd "$ROOT"
uv sync --all-packages --frozen
exec .venv/bin/knowledge-ingest
