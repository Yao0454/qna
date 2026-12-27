# 知识库服务

两个独立的 MCP 服务（streamable HTTP，只监听 `127.0.0.1`），共用一个 Qdrant 集合。

```
PDF / Docx / HTML ─► MinerU 解析 ─► 切片 ─► 向量化 ─► Qdrant ─► 语义检索 ─► 智能体
└────────────── knowledge-ingest ──────────────┘   └ knowledge-search ┘
```

| 服务 | 地址 | 工具 |
|---|---|---|
| `knowledge-search` | `:8765/mcp` | `search_knowledge` 检索原文片段；`list_documents` 列出已入库文档 |
| `knowledge-ingest` | `:8766/mcp` | `list_source_files` 查看资料目录；`ingest_documents` 一次提交多个或全部文件；`get_ingest_status` 查询全部任务的进度 |

## 入库

把文件放进 `data/documents/`（可以分子目录），入库服务会自动处理。它每 10 秒扫描一次目录，只读取这个目录：

- 新增或修改的文件，连续两次扫描大小和修改时间都不变后入库，避免读到没传完的文件。
- 删除的文件，连续两次扫描都不在后从知识库清掉。整个目录不存在时不删除任何内容。
- 入库失败后隔 1、5、30 分钟各重试一次，之后等文件变化、服务重启或在对话里要求重试。

- 任务在后台逐个处理。任务记录只在内存里，服务重启后清空；已入库的内容不受影响。
- 同名文件视为同一份文档。内容没变就跳过，内容变了就整体替换；失败时保留原来的内容。
- HTML 支持 `.html` 和 `.htm`，只读取网页里的文字和表格，不会访问其中的外部链接。浏览器保存完整网页时附带的 `标题_files` 目录里的网页会跳过。
- 解析服务会删掉网页里的 `<form>`，还可能选错正文区域。`webpage.py` 解析前先去掉 `<form>` 标签，解析后再和网页原文逐行核对，缺的文字自动补回。整行都是链接的菜单、导航和页脚不补。图片里的文字不会识别。
- 改了解析、核对或切片的规则后，把 `pipeline.py` 的 `REVISION` 加一。服务重启后会自动重新处理全部文件，处理完之前旧内容仍可检索。
- 要从知识库删除文档，从目录里删掉文件即可。

## 切片

`chunking.py` 按 MinerU 给出的标题和段落切，不跨章节合并。整条条文被认成标题时按正文处理，标题下面没有正文时也会保留。目标约 800 字，最长 1200 字；长段落在句末切开并重叠最多 120 字，长表格按行切开并重复表头。页眉、页脚和页码会去掉，图片只保留说明文字。向量里包含文件名和章节标题。

## 配置

| 环境变量 | 默认值 |
|---|---|
| `QNA_SEARCH_PORT`、`QNA_INGEST_PORT` | `8765`、`8766` |
| `QNA_QDRANT_URL` | `http://127.0.0.1:6333` |
| `QNA_EMBED_BASE_URL` | `http://127.0.0.1:8001/v1` |
| `QNA_EMBED_MODEL` | `Qwen3-Embedding-0.6B` |
| `QNA_MINERU_URL` | `http://127.0.0.1:8002` |
| `QNA_COLLECTION` | `knowledge` |
| `QNA_DOCS_DIR` | `data/documents` |
| `QNA_SYNC_SECONDS` | `10`，设为 `0` 关闭自动同步 |

更换向量模型后，旧向量不能继续使用，需要换一个 `QNA_COLLECTION` 重新入库。

## 网页管理接口

“设置 → 知识库管理”面板使用，由 `knowledge-ingest` 提供（`http_api.py`），前端把 `/api/knowledge` 转发到它的端口。

| 接口 | 作用 |
| --- | --- |
| `GET /api/knowledge/status` | 已入库文档、资料目录和各文件最近一次任务 |
| `POST /api/knowledge/upload` | 表单字段 `file`，单个文件最大 50 MB。保存到资料目录并立即入库，返回任务 |
| `GET /api/knowledge/jobs/{job_id}` | 一个任务的进度 |

同名文件内容不同时返回 409，不覆盖原文件。失败时返回 `{"error": {"message": "说明"}}`。接口没有登录验证，只接受本机页面的请求。
