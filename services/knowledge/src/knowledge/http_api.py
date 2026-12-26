"""网页“知识库管理”面板用的 HTTP 接口，和入库 MCP 服务同一个进程、同一个任务队列。"""

from __future__ import annotations

import asyncio
import logging
import os
import unicodedata
from datetime import UTC, datetime
from functools import wraps
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from mcp.server.fastmcp import FastMCP
from starlette.exceptions import HTTPException
from starlette.requests import Request
from starlette.responses import JSONResponse

from .pipeline import SUFFIXES, FileRejected, Pipeline, file_version

log = logging.getLogger(__name__)
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
# *   表单分隔符和文件名占用的余量。
FORM_OVERHEAD = 64 * 1024


class UploadRejected(ValueError):
    """上传不被接受。说明文字直接显示给用户。"""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def failure(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": {"message": message}}, status_code=status)


def local_page_only(handler):
    """只接受本机页面的请求，防止用户打开的其他网站读取文件列表或塞入文件。"""

    @wraps(handler)
    async def guarded(request: Request) -> JSONResponse:
        same_site = request.headers.get("sec-fetch-site", "same-origin") in {"same-origin", "none"}
        if request.url.hostname not in {"127.0.0.1", "localhost"} or not same_site:
            return failure(403, "只能在本机的工作台页面里管理知识库")
        return await handler(request)

    return guarded


def clean_name(raw: str) -> str:
    """取出可以安全放进资料目录的文件名，不接受路径。"""
    # *   macOS 会把部分字符拆开存，统一后同名文件才能对得上。
    name = unicodedata.normalize("NFC", raw).replace("\\", "/").rsplit("/", 1)[-1].strip()
    if not name or not name.isprintable() or name.startswith((".", "~$")):
        raise UploadRejected(400, "文件名不合法，请改名后再上传")
    if len(name.encode()) > 240:
        raise UploadRejected(400, "文件名太长，请缩短后再上传")
    if Path(name).suffix.lower() not in SUFFIXES:
        raise UploadRejected(415, "仅支持 PDF、Docx 或 HTML 文件")
    return name


def save_upload(source: BinaryIO, folder: Path, name: str) -> None:
    """完整写好后才以正式文件名出现。同名文件内容不同时拒绝，不覆盖原文件。"""
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    # *   点号开头的文件不会被自动同步读取。
    partial = folder / f".upload-{uuid4().hex}"
    try:
        size = 0
        with partial.open("xb") as file:
            while block := source.read(1024 * 1024):
                size += len(block)
                if size > MAX_UPLOAD_BYTES:
                    raise UploadRejected(413, "文件超过 50 MB 上限")
                file.write(block)
        if not size:
            raise UploadRejected(400, "文件内容为空")
        try:
            #!   link 在目标已存在时报错，两个人同时上传同名文件也不会互相覆盖。
            os.link(partial, target)
        except FileExistsError:
            if not target.is_file() or file_version(target) != file_version(partial):
                raise UploadRejected(
                    409, "已有同名但内容不同的文件，没有覆盖。请改名后再上传"
                ) from None
    finally:
        partial.unlink(missing_ok=True)


def add_routes(server: FastMCP, pipeline: Pipeline) -> None:
    @server.custom_route("/api/knowledge/status", methods=["GET"])
    @local_page_only
    async def status(request: Request) -> JSONResponse:
        try:
            documents = await pipeline.store.documents()
        except Exception:
            log.exception("读取知识库状态失败")
            return failure(503, "知识库暂时不可用，请确认 Qdrant 已经启动")
        indexed = {item["file_name"] for item in documents}
        return JSONResponse(
            {
                "service": "ready",
                "documents": documents,
                "source_files": [
                    {"file_name": name, "indexed": name in indexed} for name in pipeline.files()
                ],
                "jobs": [job.snapshot() for job in pipeline.latest_jobs()],
                "total_documents": len(documents),
                "total_chunks": sum(item["chunks"] for item in documents),
                "updated_at": datetime.now(UTC).isoformat(timespec="seconds"),
            }
        )

    @server.custom_route("/api/knowledge/jobs/{job_id}", methods=["GET"])
    @local_page_only
    async def job_status(request: Request) -> JSONResponse:
        job = pipeline.jobs.get(request.path_params["job_id"])
        return JSONResponse(job.snapshot()) if job else failure(404, "没有这个入库任务")

    @server.custom_route("/api/knowledge/upload", methods=["POST"])
    @local_page_only
    async def upload(request: Request) -> JSONResponse:
        #!   先看声明的长度，避免把超大的请求体整个写进临时目录。
        length = request.headers.get("content-length", "")
        if not length.isdigit():
            return failure(411, "上传请求缺少长度信息")
        if int(length) > MAX_UPLOAD_BYTES + FORM_OVERHEAD:
            return failure(413, "文件超过 50 MB 上限")
        try:
            async with request.form(max_files=1, max_fields=1) as form:
                file = form.get("file")
                if file is None or isinstance(file, str):
                    return failure(400, "请求里没有文件")
                name = clean_name(file.filename or "")
                await asyncio.to_thread(save_upload, file.file, pipeline.docs_dir, name)
            job = pipeline.submit(name)
        except UploadRejected as error:
            return failure(error.status, str(error))
        except FileRejected as error:
            return failure(400, str(error))
        except HTTPException:
            return failure(400, "上传内容不完整，请重试")
        except OSError:
            log.exception("保存上传文件失败")
            return failure(500, "文件保存失败，请检查磁盘空间后重试")
        return JSONResponse({"job": job.snapshot()}, status_code=202)
