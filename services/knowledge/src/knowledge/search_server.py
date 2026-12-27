"""检索 MCP 服务：按语义查找知识库片段，列出已入库的文档。"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import config
from .embedding import Embedder
from .envelope import failure, success
from .logs import setup_logging
from .names import match_name
from .store import KnowledgeStore

log = logging.getLogger(__name__)
DATASOURCE = "知识库"
# *   片段大多很短，费用、地点常在另一条里，排在第十名左右。模型爱填 5，取少了会漏。
MIN_PASSAGES = 12
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def create_server(store: KnowledgeStore, embedder: Embedder) -> FastMCP:
    server = FastMCP("knowledge-search", host="127.0.0.1", port=config.SEARCH_PORT)

    @server.tool(annotations=READ_ONLY)
    async def search_knowledge(
        query: Annotated[
            str,
            Field(
                min_length=1, max_length=1000, description="要查找的问题或主题，写成完整的一句话"
            ),
        ],
        top_k: Annotated[
            int, Field(ge=1, le=20, description=f"返回的片段数，不足 {MIN_PASSAGES} 时按它返回")
        ] = MIN_PASSAGES,
        file_name: Annotated[
            str | None, Field(description="只在这份文档里查找，须是 list_documents 返回的文件名")
        ] = None,
    ) -> dict[str, Any]:
        """在知识库中按语义检索原文片段，返回正文、文件名和章节，PDF 还有页码。

        score 越高越相关，但没有相关内容时也会返回最接近的片段，需要自行判断是否回答了问题。
        """
        try:
            if file_name:
                names = [item["file_name"] for item in await store.documents()]
                file_name = match_name(file_name, names)
                if file_name is None:
                    return failure("DOCUMENT_NOT_FOUND", "知识库里没有这份文档，请核对文件名")
            hits = await store.search(
                await embedder.query(query), limit=max(top_k, MIN_PASSAGES), file_name=file_name
            )
        except Exception:
            log.exception("检索失败")
            return failure("SEARCH_UNAVAILABLE", "知识库检索暂时不可用", retryable=True)
        passages = [
            {
                # *   取自片段自身的编号，重复检索到同一段时引用编号不变。
                "ref_id": hit["id"][:8],
                "file_name": hit["file_name"],
                # Word 和网页没有固定页码，不返回以免误导。
                **(
                    {"page": hit["page_start"], "page_end": hit["page_end"]}
                    if hit["file_name"].lower().endswith(".pdf")
                    else {}
                ),
                "section": " > ".join(hit["headings"]),
                "text": hit["text"],
                "score": hit["score"],
            }
            for hit in hits
        ]
        return success("search_knowledge", DATASOURCE, {"query": query, "passages": passages})

    @server.tool(annotations=READ_ONLY)
    async def list_documents() -> dict[str, Any]:
        """列出知识库中已经入库、可以检索的全部文档。"""
        try:
            documents = await store.documents()
        except Exception:
            log.exception("读取文档列表失败")
            return failure("SEARCH_UNAVAILABLE", "知识库检索暂时不可用", retryable=True)
        return success(
            "list_documents", DATASOURCE, {"total": len(documents), "documents": documents}
        )

    return server


def main() -> None:
    setup_logging()
    create_server(KnowledgeStore(), Embedder()).run(transport="streamable-http")
