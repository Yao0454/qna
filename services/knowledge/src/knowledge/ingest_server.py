"""入库 MCP 服务：把资料目录里的 PDF、Docx 和 HTML 送进知识库，并自动跟随目录变化。"""

from __future__ import annotations

import asyncio
import logging
from typing import Annotated, Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from . import config
from .embedding import Embedder
from .envelope import failure, success
from .http_api import add_routes
from .logs import setup_logging
from .names import match_name
from .pipeline import FileRejected, Pipeline
from .store import KnowledgeStore
from .sync import DirectorySync

log = logging.getLogger(__name__)
DATASOURCE = "资料入库"
READ_ONLY = ToolAnnotations(readOnlyHint=True, openWorldHint=False)


def create_server(pipeline: Pipeline) -> FastMCP:
    server = FastMCP("knowledge-ingest", host="127.0.0.1", port=config.INGEST_PORT)
    add_routes(server, pipeline)

    @server.tool(annotations=READ_ONLY)
    async def list_source_files() -> dict[str, Any]:
        """列出资料目录里的 PDF、Docx 和 HTML 文件，并标明是否已经入库。

        目录里新增和修改的文件会自动入库，不需要逐个提交。
        """
        try:
            indexed = {item["file_name"] for item in await pipeline.store.documents()}
        except Exception:
            log.exception("读取入库状态失败")
            return failure("STORE_UNAVAILABLE", "知识库暂时不可用", retryable=True)
        files = [{"file_name": name, "indexed": name in indexed} for name in pipeline.files()]
        return success("list_source_files", DATASOURCE, {"total": len(files), "files": files})

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, idempotentHint=True))
    async def ingest_documents(
        file_names: Annotated[
            list[str] | None,
            Field(
                description="要入库的文件名，须是 list_source_files 返回的值，可以一次给出多个。"
                "用户要求全部入库时不填，会处理资料目录里的全部文件"
            ),
        ] = None,
        force: Annotated[bool, Field(description="内容没有变化时也重新解析")] = False,
    ) -> dict[str, Any]:
        """把 PDF、Docx 或 HTML 解析、切片、向量化后写入知识库。仅在用户要求入库时使用。

        目录里的文件平时会自动入库，这个工具用于立即处理、重试失败的文件或强制重新解析。
        多个文件放在同一次调用里提交。处理在后台进行并立即返回，大文件要几分钟。
        提交后直接告诉用户正在处理，不要在同一轮里等待或反复查询进度。
        内容没有变化的文件会自动跳过，重新入库同名文件会替换它原来的内容。
        """
        available = pipeline.files()
        names = list(dict.fromkeys(file_names or available))
        if not names:
            return failure("NO_FILES", "资料目录里没有 PDF、Docx 或 HTML 文件")
        files, rejected = [], []
        for name in names:
            try:
                actual = match_name(name, available) or name
                files.append(pipeline.submit(actual, force=force).snapshot())
            except FileRejected as error:
                rejected.append({"file_name": name, "status": "rejected", "message": str(error)})
        if not files:
            return failure("FILE_REJECTED", "；".join(item["message"] for item in rejected))
        data = {"submitted": len(files), "rejected": len(rejected), "files": files + rejected}
        return success("ingest_documents", DATASOURCE, data)

    @server.tool(annotations=READ_ONLY)
    async def get_ingest_status() -> dict[str, Any]:
        """用户询问进度时查询一次，返回每个文件最近一次入库的进度，不要连续查询。

        status 为 done 表示已经可以检索，failed 时看 message，其余表示还在处理。
        """
        files = [job.snapshot() for job in pipeline.latest_jobs()]
        if not files:
            return failure(
                "NO_JOBS", "入库服务启动以来没有入库任务，可以查看资料目录确认文件是否已入库"
            )
        done = sum(item["status"] == "done" for item in files)
        failed = sum(item["status"] == "failed" for item in files)
        data = {
            "total": len(files),
            "done": done,
            "failed": failed,
            "processing": len(files) - done - failed,
            "files": files,
        }
        return success("get_ingest_status", DATASOURCE, data)

    return server


async def serve(server: FastMCP, sync: DirectorySync, seconds: float) -> None:
    """自动同步和 MCP 服务在同一个进程里运行，共用任务队列。"""
    task = asyncio.create_task(sync.run(seconds)) if seconds > 0 else None
    try:
        await server.run_streamable_http_async()
    finally:
        if task:
            task.cancel()


def main() -> None:
    setup_logging()
    config.DOCS_DIR.mkdir(parents=True, exist_ok=True)
    pipeline = Pipeline(config.DOCS_DIR, store=KnowledgeStore(), embedder=Embedder())
    asyncio.run(serve(create_server(pipeline), DirectorySync(pipeline), config.SYNC_SECONDS))
