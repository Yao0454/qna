#!/usr/bin/env bash
# 向 Let's Encrypt 申请 QNA_TLS_HOST 的证书并自动续期。前台运行，Ctrl+C 停止。
# 证书在 data/tls/lego。网页每分钟检查一次证书文件，续期后自动换上，不用重启。
set -euo pipefail
. "$(dirname "$0")/env.sh"
[ -n "$QNA_TLS_HOST" ] || { echo "先在 .env 里设置 QNA_TLS_HOST=<公网 IP 或域名>" >&2; exit 1; }
umask 077
mkdir -p "$ROOT/data/tls"

# 服务器在 frp 后面时，用单独的 frpc 把公网 80 端口转到 QNA_ACME_PORT。
if [ -f "$ROOT/data/tls/frpc.toml" ]; then
  frpc -c "$ROOT/data/tls/frpc.toml" &
  trap 'kill $! 2>/dev/null' EXIT
  sleep 5
fi

# shortlived 是唯一能签 IP 的证书类型，有效期约 6 天，过半后续期。
while true; do
  if "$QNA_LEGO_BIN" run --accept-tos --domains "$QNA_TLS_HOST" --profile shortlived \
    --http --http.address "127.0.0.1:$QNA_ACME_PORT" --path "$ROOT/data/tls/lego" "$@"; then
    echo "证书有效，6 小时后再检查"
    sleep 6h
  else
    #!   签发机构限制每小时失败 5 次，不能重试得太快。
    echo "ERROR: 证书申请失败，30 分钟后重试" >&2
    sleep 30m
  fi
done
