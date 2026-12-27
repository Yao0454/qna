"""通过 MinerU 的任务接口解析一份文件，返回结构化内容。"""

from __future__ import annotations

import asyncio
import io
import json
import re
import zipfile
from pathlib import Path
from typing import Any

import httpx

from . import config
from .webpage import unwrap_forms

POLL_SECONDS = 1.0
# *   单份文件最长等待时间。首次解析会加载模型，扫描件也比较慢。
TIMEOUT_SECONDS = 3600
HTML_SUFFIXES = {".html", ".htm"}
FINISHED = {"completed", "partial", "failed", "canceled"}


class ParseError(RuntimeError):
    """MinerU 明确返回的解析失败。"""


def _json(response: httpx.Response) -> dict[str, Any]:
    if response.status_code >= 400:
        try:
            message = response.json()["error"]["message"]
        except (ValueError, KeyError, TypeError):
            message = f"HTTP {response.status_code}"
        raise ParseError(f"文档解析服务拒绝了请求：{message}")
    return response.json()


def normalize_html(content: bytes) -> bytes:
    """没有声明编码的中文旧网页多为 GBK，解析服务会认成西文而乱码，这里先转成 UTF-8。"""
    if content.startswith((b"\xff\xfe", b"\xfe\xff")) or re.search(
        rb"<(?:meta|\?xml)[^>]*(?:charset|encoding)\s*=", content[:4096], re.IGNORECASE
    ):
        return content
    try:
        content.decode("utf-8")
        return content
    except UnicodeDecodeError:
        pass
    try:
        return content.decode("gb18030").encode("utf-8")
    except UnicodeDecodeError:
        return content


def read_result(content: bytes) -> dict[str, Any]:
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as archive:
            return json.loads(archive.read("structured_content.json"))
    except (zipfile.BadZipFile, KeyError, ValueError) as error:
        raise ParseError("文档解析服务返回的结果包不完整") from error


async def parse_file(path: Path, *, client: httpx.AsyncClient | None = None) -> dict[str, Any]:
    """上传文件、等待解析完成，再取回结果包中的 structured_content。"""
    if client is None:
        async with httpx.AsyncClient(trust_env=False, timeout=120) as owned:
            return await parse_file(path, client=owned)
    content = await asyncio.to_thread(path.read_bytes)
    if path.suffix.lower() in HTML_SUFFIXES:
        content = unwrap_forms(normalize_html(content))
    request = {
        "files": [{"file_name": path.name, "bytes": len(content)}],
        "output_formats": ["default"],
    }
    task = _json(await client.post(f"{config.MINERU_URL}/v1/tasks", json=request))
    status_url = f"{config.MINERU_URL}/v1/tasks/{task['task_id']}"
    upload = task["files"][0].get("upload")
    if upload:
        _json(await client.put(upload["url"], content=content, headers=upload["headers"]))
    async with asyncio.timeout(TIMEOUT_SECONDS):
        while (task := _json(await client.get(status_url)))["status"] not in FINISHED:
            await asyncio.sleep(POLL_SECONDS)
    file = task["files"][0]
    if file["status"] != "completed":
        detail = file.get("error") or task.get("error") or {}
        raise ParseError(f"文档解析失败：{detail.get('message') or file['status']}")
    response = await client.get(file["result_url"])
    if response.status_code >= 400:
        raise ParseError(f"取回解析结果失败：HTTP {response.status_code}")
    return await asyncio.to_thread(read_result, response.content)
