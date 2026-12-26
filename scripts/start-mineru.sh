#!/usr/bin/env bash
# 启动 MinerU 文档解析接口。前台运行，Ctrl+C 停止。接口说明在 http://127.0.0.1:8002/docs 。
# 默认用 CPU 解析，约每秒 2 页。和 vLLM 共用一张 24G 显卡时，版面复杂的文件会显存不足。
# 显卡有富余时可以在 .env 里设 QNA_MINERU_DEVICE=gpu。
set -euo pipefail
. "$(dirname "$0")/env.sh"
export MINERU_MODEL_ONNX_DEVICE="${QNA_MINERU_DEVICE:-cpu}"
export MINERU_MODEL_SOURCE="${MINERU_MODEL_SOURCE:-modelscope}"
exec "$QNA_MINERU_BIN" api-server --host 127.0.0.1 --port "$QNA_MINERU_PORT" --tier "${QNA_MINERU_TIER:-standard}"
