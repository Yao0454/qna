#!/usr/bin/env bash
# 构建并启动前端。前台运行，Ctrl+C 停止。
set -euo pipefail
. "$(dirname "$0")/env.sh"
cd "$ROOT/apps/web"
[ -d node_modules ] || npx -y pnpm@10.24.0 install --frozen-lockfile
node node_modules/typescript/bin/tsc --noEmit
node node_modules/vite/bin/vite.js build
exec node node_modules/vite/bin/vite.js preview --host 127.0.0.1 --port "$QNA_WEB_PORT" --strictPort
