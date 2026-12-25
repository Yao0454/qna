# QnA

基于知识库的问答智能体。后端用 LangGraph + deepagents 编排对话，通过 MCP 调用工具，以 SSE 流式返回回答、处理过程和引用；前端是 React 工作台，可在浏览器使用，也可用 Tauri 2 打包成桌面应用。

> 当前仓库包含智能体核心和前端，**不含知识库检索服务**。智能体从 `QNA_MCP_URL` 指向的 MCP 服务获取工具，接入检索服务后才能查资料。

## 架构

```
浏览器 / 桌面客户端 ──► services/agent ──► MCP 服务（知识库检索，需自行提供）
                             └──► 本地模型（vLLM，OpenAI 兼容接口）
```

| 路径 | 内容 |
|---|---|
| `services/agent` | 智能体核心与 HTTP 接口 |
| `apps/web` | React 工作台，`src-tauri/` 是桌面外壳 |
| `docs/assistant-sse.md` | 前后端接口与 SSE 事件 |

## 运行

需要 [uv](https://docs.astral.sh/uv/)、Node.js 22.12+（或 20.19+）和 pnpm 10。

```bash
uv sync --all-packages
QNA_LLM_BASE_URL=http://127.0.0.1:8000/v1 QNA_LLM_MODEL=<模型名> \
  QNA_MCP_URL=http://127.0.0.1:8765/mcp uv run agent
```

另开终端启动前端，打开 http://127.0.0.1:5173 ：

```bash
cd apps/web
pnpm install --frozen-lockfile
pnpm dev
```

桌面版在 `apps/web` 下执行 `pnpm tauri dev` 或 `pnpm tauri build`，需要 Rust 和[平台依赖](https://v2.tauri.app/start/prerequisites/)。

## 配置

| 环境变量 | 默认值 | 说明 |
|---|---|---|
| `QNA_AGENT_PORT` | `28766` | 智能体监听端口，前端开发代理使用同一变量 |
| `QNA_MCP_URL` | `http://127.0.0.1:8765/mcp` | MCP 服务地址（streamable HTTP） |
| `QNA_LLM_BASE_URL` | `http://127.0.0.1:8000/v1` | 模型接口地址 |
| `QNA_LLM_MODEL` | `Qwen3-14B-AWQ` | 默认模型，也用于意图分类 |
| `QNA_LLM_SPECIALIST_MODEL` | 同默认模型 | 知识库问答模式使用的模型 |
| `QNA_LLM_API_KEY` | `local` | 模型接口密钥 |
| `QNA_MODEL_SUPPORTS_IMAGES` | 关 | 设为 `true` 时把图片直接发给模型 |
| `QNA_USER_ROLE` | `default` | 未指定模式时使用的角色，可设为 `qa` |

模型和 MCP 地址目前只接受 `http://127.0.0.1:<端口>`，由 `services/agent/src/agent/model.py` 的 `local_url` 校验。会话数据保存在仓库根目录的 `data/`，不入库。

## 检查

```bash
uv run pytest -q
uv run ruff check . && uv run ruff format --check .
(cd apps/web && pnpm test && pnpm build)
```
