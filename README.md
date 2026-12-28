# 小塔

小塔是基于知识库的问答智能体，只回答与知识库内容有关的问题。后端用 LangGraph + deepagents 编排对话，通过 MCP 调用工具，以 SSE 流式返回回答、处理过程和引用；前端是 React 工作台，可在浏览器使用，也可用 Tauri 2 打包成桌面应用。

知识库支持 PDF、Docx 和 HTML：文件经 MinerU 解析、切片、向量化后写入 Qdrant，由两个 MCP 服务提供入库和检索。

## 架构

```
浏览器 / 桌面客户端 ──► services/agent ──► services/knowledge（检索、入库 MCP 服务）
                             │                   └──► Qdrant、MinerU、向量模型
                             └──► 本地模型（vLLM，OpenAI 兼容接口）
```

| 路径 | 内容 |
|---|---|
| `services/agent` | 智能体核心与 HTTP 接口 |
| `services/knowledge` | 知识库的检索与入库 MCP 服务 |
| `apps/web` | React 工作台，`src-tauri/` 是桌面外壳 |
| `docs/assistant-sse.md` | 前后端接口与 SSE 事件 |

## 运行

需要 [uv](https://docs.astral.sh/uv/)、Node.js 22.12+（或 20.19+）和 pnpm 10。

```bash
uv sync --all-packages
QNA_LLM_BASE_URL=http://127.0.0.1:8000/v1 QNA_LLM_MODEL=<模型名> \
  uv run agent
```

另开终端启动前端，打开 http://127.0.0.1:5173 ：

```bash
cd apps/web
pnpm install --frozen-lockfile
pnpm dev
```

桌面版在 `apps/web` 下执行 `pnpm tauri dev` 或 `pnpm tauri build`，需要 Rust 和[平台依赖](https://v2.tauri.app/start/prerequisites/)。

## 用脚本部署

`scripts/` 里每个脚本启动一个服务。除 vLLM 用 Docker 外，其他都直接在本机前台运行。所有端口只监听 `127.0.0.1`。

```bash
./scripts/start-all.sh           # 在 tmux 会话 qna 里启动全部服务，并打开合并日志
./scripts/start-all.sh backend   # 重启指定的服务
./scripts/logs.sh                # 单独查看合并日志，加 --all 连例行请求一起显示
```

`start-all.sh` 给每个服务开一个 tmux 窗口，`logs` 窗口显示全部服务的日志，每行前面标出来源，例如 `[vllm]`。日志同时保存在 `data/logs/`，每个文件最大 10 MB。重复运行只启动没有运行的服务。

| 脚本 | 服务 | 地址 |
|---|---|---|
| `start-vllm.sh` | 对话模型 Qwen3.5-9B（FP8）、向量模型 Qwen3-Embedding-0.6B | `:8000/v1`、`:8001/v1` |
| `start-mineru.sh` | MinerU 文档解析 | `:8002/docs` |
| `start-qdrant.sh` | Qdrant 向量库 | `:6333/dashboard` |
| `start-search.sh` | 知识库检索 MCP 服务 | `:8765/mcp` |
| `start-ingest.sh` | 资料入库 MCP 服务 | `:8766/mcp` |
| `start-speech.sh` | 本地语音识别和朗读，说明见 [services/speech](services/speech/README.md) | `:8767` |
| `start-backend.sh` | 智能体后端 | `:28766` |
| `start-frontend.sh` | 前端 | `:5173` |
| `start-tls.sh` | HTTPS 证书申请和续期，设置 `QNA_TLS_HOST` 后才启动 | 验证时用 `:5180` |

端口、模型目录、镜像版本等默认值在 `scripts/env.sh`，在根目录 `.env` 里覆盖。MinerU 默认用 CPU 解析，不占显存。两个 MCP 服务都启动后智能体才能对话。

在网页的“设置 → 知识库管理”里上传文件，或把 PDF、Docx 和 HTML 放进 `data/documents/`，都会自动入库。修改和删除也会同步到知识库。细节见 [services/knowledge](services/knowledge/README.md)。

服务在远程机器上时，用 SSH 转发端口后打开 http://127.0.0.1:5173 ：

```bash
ssh -N -L 5173:127.0.0.1:5173 -p <端口> <用户>@<服务器>
```

### HTTPS

浏览器只允许 HTTPS 页面使用麦克风，公网访问时语音对话需要证书。

1. 把 [lego](https://github.com/go-acme/lego/releases) v5 放到 `~/opt/lego/lego`。
2. 让公网 80 端口通到本机的 5180，签发机构只从 80 端口验证。服务器在 frp 后面时，在 `data/tls/frpc.toml` 里写好这条转发（`remotePort = 80`，`localPort = 5180`），`start-tls.sh` 会一起启动它。
3. 在 `.env` 里写 `QNA_TLS_HOST=<公网 IP 或域名>`，运行 `./scripts/start-all.sh tls`。
4. 日志显示证书有效后运行 `./scripts/start-all.sh frontend`，网页从 HTTP 换成 HTTPS。

证书有效期约 6 天，会自动续期，80 端口要一直可用。

## 配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `QNA_AGENT_PORT` | `28766` | 智能体监听端口，前端开发代理使用同一变量 |
| `QNA_MCP_URL` | `http://127.0.0.1:8765/mcp,http://127.0.0.1:8766/mcp` | MCP 服务地址（streamable HTTP），多个用逗号分隔 |
| `QNA_LLM_BASE_URL` | `http://127.0.0.1:8000/v1` | 模型接口地址 |
| `QNA_SCHOOL_NAME` | 空 | 助手自我介绍时用的学校名称 |
| `QNA_LLM_MODEL` | `Qwen3-14B-AWQ` | 对话模型 |
| `QNA_THINKING_TOKENS` | `128` | 文字对话查到资料后最多思考多少 token，越大等得越久，`0` 为不思考。语音对话不思考 |
| `QNA_LLM_API_KEY` | `local` | 模型接口密钥 |
| `QNA_MODEL_SUPPORTS_IMAGES` | 关 | 设为 `true` 时把图片直接发给模型 |

模型和 MCP 地址目前只接受 `http://127.0.0.1:<端口>`，由 `services/agent/src/agent/model.py` 的 `local_url` 校验。会话数据保存在仓库根目录的 `data/`，不入库。

## 检查

```bash
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
(cd apps/web && pnpm test && pnpm build)
(cd services/speech && uv run --with pytest --with httpx pytest -q)
```
