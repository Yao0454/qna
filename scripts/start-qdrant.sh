#!/usr/bin/env bash
# 启动 Qdrant 向量库（单文件程序，不用容器）。前台运行，Ctrl+C 停止。
# 数据在 data/qdrant，网页控制台是 http://127.0.0.1:6333/dashboard 。
set -euo pipefail
. "$(dirname "$0")/env.sh"
mkdir -p "$ROOT/data/qdrant"
cd "$ROOT/data/qdrant"
export QDRANT__SERVICE__HOST=127.0.0.1
export QDRANT__SERVICE__HTTP_PORT="$QNA_QDRANT_PORT"
export QDRANT__SERVICE__GRPC_PORT="$((QNA_QDRANT_PORT + 1))"
export QDRANT__STORAGE__STORAGE_PATH="$PWD/storage"
export QDRANT__STORAGE__SNAPSHOTS_PATH="$PWD/snapshots"
export QDRANT__TELEMETRY_DISABLED=true
exec "$QNA_QDRANT_BIN"
