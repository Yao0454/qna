# 知识库服务

两个独立的 MCP 服务（streamable HTTP，只监听 `127.0.0.1`），共用一个 Qdrant 集合。

```
PDF / Docx ─► MinerU 解析 ─► 切片 ─► 向量化 ─► Qdrant ─► 语义检索 ─► 智能体
└────────────── knowledge-ingest ──────────────┘   └ knowledge-search ┘
```

| 服务 | 地址 | 工具 |
|---|---|---|
| `knowledge-search` | `:8765/mcp` | `search_knowledge` 检索原文片段；`list_documents` 列出已入库文档 |
| `knowledge-ingest` | `:8766/mcp` | `list_source_files` 查看资料目录；`ingest_documents` 一次提交多个或全部文件；`get_ingest_status` 查询全部任务的进度 |

## 入库

把文件放进 `data/documents/`（可以分子目录），然后在对话里说“把某某文件加入知识库”。入库工具只能读取这个目录。

- 任务在后台逐个处理。任务记录只在内存里，服务重启后清空；已入库的内容不受影响。
- 同名文件视为同一份文档。内容没变就跳过，内容变了就整体替换；失败时保留原来的内容。
- 目前没有删除文档的工具，可以在 Qdrant 控制台里按 `file_name` 删除。

## 切片

`chunking.py` 按 MinerU 给出的标题和段落切，不跨章节合并。目标约 800 字，最长 1200 字；长段落在句末切开并重叠最多 120 字，长表格按行切开并重复表头。页眉、页脚和页码会去掉，图片只保留说明文字。向量里包含文件名和章节标题。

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

更换向量模型后，旧向量不能继续使用，需要换一个 `QNA_COLLECTION` 重新入库。
