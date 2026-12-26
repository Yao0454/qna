#!/usr/bin/env bash
# 启动 MinerU 文档解析接口。前台运行，Ctrl+C 停止。接口说明在 http://127.0.0.1:8002/docs 。
# 先启动 vLLM 再启动它，让它使用剩下的显存。
set -euo pipefail
. "$(dirname "$0")/env.sh"
export MINERU_MODEL_SOURCE="${MINERU_MODEL_SOURCE:-modelscope}"
exec "$QNA_MINERU_BIN" api-server --host 127.0.0.1 --port "$QNA_MINERU_PORT" --tier "${QNA_MINERU_TIER:-standard}"
