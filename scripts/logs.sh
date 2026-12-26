#!/usr/bin/env bash
# 把全部服务的日志合成一条彩色日志流。Ctrl+C 只退出日志，不停止服务。
# 加 --all 连例行请求一起显示。日志文件在 data/logs/。
set -euo pipefail
. "$(dirname "$0")/env.sh"
exec python3 "$ROOT/scripts/logs.py" "$@"
