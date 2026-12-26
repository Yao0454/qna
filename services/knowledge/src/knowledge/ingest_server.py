"""入库 MCP 服务：把资料目录里的 PDF 和 Docx 送进知识库。"""

from __future__ import annotations

import logging
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import config
from .embedding import Embedder
from .envelope import failure, success
from .pipeline import FileRejected, Pipeline
from .store import KnowledgeStore

log = logging.getLogger(__name__)
DATASOURCE = "资料入库"
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def create_server(pipeline: Pipeline) -> FastMCP:
    server = FastMCP("knowledge-ingest", host="127.0.0.1", port=config.INGEST_PORT)

    @server.tool(annotations=READ_ONLY)
    async def list_source_files() -> dict[str, Any]:
        """列出资料目录里的 PDF 和 Docx 文件，并标明是否已经入库。"""
        try:
            indexed = {item["file_name"] for item in await pipeline.store.documents()}
        except Exception:
            log.exception("读取入库状态失败")
            return failure("STORE_UNAVAILABLE", "知识库暂时不可用", retryable=True)
        files = [{"file_name": name, "indexed": name in indexed} for name in pipeline.files()]
        return success("list_source_files", DATASOURCE, {"total": len(files), "files": files})

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=True))
    async def ingest_document(
        file_name: Annotated[
            str,
            Field(min_length=1, description="资料目录里的文件名，须是 list_source_files 返回的值"),
        ],
        force: Annotated[bool, Field(description="内容没有变化时也重新解析")] = False,
    ) -> dict[str, Any]:
        """把一份 PDF 或 Docx 解析、切片、向量化后写入知识库。仅在用户要求入库时使用。

        处理在后台进行，立即返回 job_id，大文件要几分钟。提交后直接告诉用户正在处理，
        不要在同一轮里等待或反复查询进度。
        重新入库同名文件会替换它原来的内容。
        """
        try:
            job = pipeline.submit(file_name, force=force)
        except FileRejected as error:
            return failure("FILE_REJECTED", str(error))
        return success("ingest_document", DATASOURCE, job.snapshot())

    @server.tool(annotations=READ_ONLY)
    async def get_ingest_status(
        job_id: Annotated[str, Field(description="ingest_document 返回的 job_id")],
    ) -> dict[str, Any]:
        """用户询问进度时查询一次入库任务，未完成时如实告知，不要连续查询。status 为 done 表示已经可以检索，failed 时看 message。"""
        job = pipeline.jobs.get(job_id)
        if job is None:
            return failure(
                "JOB_NOT_FOUND", "没有这个入库任务。服务重启后任务记录会清空，可查看文件是否已入库"
            )
        return success("get_ingest_status", DATASOURCE, job.snapshot())

    return server


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    config.DOCS_DIR.mkdir(parents=True, exist_ok=True)
    pipeline = Pipeline(config.DOCS_DIR, store=KnowledgeStore(), embedder=Embedder())
    create_server(pipeline).run(transport="streamable-http")
