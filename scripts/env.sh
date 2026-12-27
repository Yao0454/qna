# 各启动脚本共用的配置，由脚本 source，不单独运行。
# 要改默认值，在仓库根目录新建 .env（不入库），写成 变量=值。
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
set -a
[ -f "$ROOT/.env" ] && . "$ROOT/.env"

# 端口。所有服务只监听 127.0.0.1。
QNA_WEB_PORT="${QNA_WEB_PORT:-5173}"
QNA_AGENT_PORT="${QNA_AGENT_PORT:-28766}"
QNA_CHAT_PORT="${QNA_CHAT_PORT:-8000}"
QNA_EMBED_PORT="${QNA_EMBED_PORT:-8001}"
QNA_MINERU_PORT="${QNA_MINERU_PORT:-8002}"
QNA_QDRANT_PORT="${QNA_QDRANT_PORT:-6333}"
QNA_SEARCH_PORT="${QNA_SEARCH_PORT:-8765}"
QNA_INGEST_PORT="${QNA_INGEST_PORT:-8766}"
QNA_SPEECH_PORT="${QNA_SPEECH_PORT:-8767}"

# 各服务互相访问的地址，由上面的端口推出。
QNA_QDRANT_URL="${QNA_QDRANT_URL:-http://127.0.0.1:$QNA_QDRANT_PORT}"
QNA_EMBED_BASE_URL="${QNA_EMBED_BASE_URL:-http://127.0.0.1:$QNA_EMBED_PORT/v1}"
QNA_MINERU_URL="${QNA_MINERU_URL:-http://127.0.0.1:$QNA_MINERU_PORT}"
QNA_MCP_URL="${QNA_MCP_URL:-http://127.0.0.1:$QNA_SEARCH_PORT/mcp,http://127.0.0.1:$QNA_INGEST_PORT/mcp}"
# 填公网 IP 或域名后，start-tls.sh 申请证书，网页改用 HTTPS。留空则用 HTTP。
QNA_TLS_HOST="${QNA_TLS_HOST:-}"
QNA_ACME_PORT="${QNA_ACME_PORT:-5180}"
QNA_LEGO_BIN="${QNA_LEGO_BIN:-$HOME/opt/lego/lego}"
QNA_TLS_CERT="${QNA_TLS_CERT:-${QNA_TLS_HOST:+$ROOT/data/tls/lego/certificates/$QNA_TLS_HOST.crt}}"
QNA_TLS_KEY="${QNA_TLS_KEY:-${QNA_TLS_HOST:+$ROOT/data/tls/lego/certificates/$QNA_TLS_HOST.key}}"
# 待入库的 PDF、Docx 和 HTML 放在这里。
QNA_DOCS_DIR="${QNA_DOCS_DIR:-$ROOT/data/documents}"

# 模型目录和对外的模型名。
QNA_LLM_MODEL="${QNA_LLM_MODEL:-Qwen3.5-9B}"
QNA_LLM_PATH="${QNA_LLM_PATH:-$HOME/models/Qwen3.5-9B-FP8-dynamic}"
QNA_LLM_BASE_URL="${QNA_LLM_BASE_URL:-http://127.0.0.1:$QNA_CHAT_PORT/v1}"
QNA_EMBED_MODEL="${QNA_EMBED_MODEL:-Qwen3-Embedding-0.6B}"
QNA_EMBED_PATH="${QNA_EMBED_PATH:-$HOME/models/Qwen3-Embedding-0.6B}"

# 语音模型。朗读的声音可选 serena（温柔女声）、vivian（明亮女声）等。
QNA_ASR_PATH="${QNA_ASR_PATH:-$HOME/models/x-asr-480ms-streaming-zh-en-punct-int8}"
QNA_TTS_PATH="${QNA_TTS_PATH:-$HOME/models/Qwen3-TTS-GGUF}"
QNA_TTS_SPEAKER="${QNA_TTS_SPEAKER:-serena}"

# 程序位置。
QNA_VLLM_IMAGE="${QNA_VLLM_IMAGE:-vllm/vllm-openai:v0.34.0-x86_64-zstd}"
QNA_QDRANT_BIN="${QNA_QDRANT_BIN:-$HOME/opt/qdrant/qdrant}"
QNA_MINERU_BIN="${QNA_MINERU_BIN:-$HOME/opt/mineru/.venv/bin/mineru-kit}"
set +a

# 非交互 shell 里可能找不到 uv 和新版 Node，这里补上常见位置。
export PATH="$HOME/.local/bin:$PATH"
for d in "$HOME"/opt/node-v2[2-9]*/bin; do [ -x "$d/node" ] && export PATH="$d:$PATH"; done
# 本机服务之间不走代理。
export no_proxy=127.0.0.1,localhost NO_PROXY=127.0.0.1,localhost
