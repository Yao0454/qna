"""入库流水线：文件 → MinerU 解析 → 切片 → 向量化 → 写入 Qdrant。"""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx

from .chunking import Chunk, split_document
from .embedding import Embedder
from .mineru import HTML_SUFFIXES, ParseError, parse_file
from .store import KnowledgeStore
from .webpage import restore

log = logging.getLogger(__name__)
SUFFIXES = {".pdf", ".docx"} | HTML_SUFFIXES
# *   内存里最多保留的任务记录数，超出后丢弃最早结束的。
MAX_JOBS = 200
#!   改了解析或切片的规则就加一，服务启动后会把已入库的文件全部重新处理。
REVISION = 2


class FileRejected(ValueError):
    """文件名不合法、文件不存在或类型不支持。说明文字可以直接给用户看。"""


@dataclass
class Job:
    job_id: str
    file_name: str
    # *   依次经过 queued、parsing、embedding、storing，最后是 done 或 failed。
    status: str = "queued"
    chunks: int = 0
    message: str = "等待处理"

    @property
    def finished(self) -> bool:
        return self.status in {"done", "failed"}

    def snapshot(self) -> dict[str, Any]:
        return asdict(self)


def embedding_text(file_name: str, chunk: Chunk) -> str:
    """向量里带上文件名和章节，正文没有重复主题词时也能检索到。"""
    return "\n".join([Path(file_name).stem, " > ".join(chunk.headings), chunk.text]).strip()


def file_version(path: Path) -> str:
    """文件内容和处理规则都没变时，版本才相同。"""
    with path.open("rb") as file:
        return f"{REVISION}-{hashlib.file_digest(file, 'sha256').hexdigest()}"


def is_page_asset(path: Path) -> bool:
    """浏览器保存完整网页时，“标题_files”目录里的框架和广告页不是用户要的资料。"""
    return path.suffix.lower() in HTML_SUFFIXES and any(
        parent.name.endswith("_files") for parent in path.parents
    )


class Pipeline:
    """一次只处理一份文件，避免同时占用显存。任务记录只在内存里，重启后清空。"""

    def __init__(
        self,
        docs_dir: Path,
        *,
        store: KnowledgeStore,
        embedder: Embedder,
        parse: Callable[[Path], Awaitable[dict[str, Any]]] = parse_file,
    ):
        self.docs_dir = docs_dir
        self.store = store
        self.embedder = embedder
        self.parse = parse
        self.jobs: dict[str, Job] = {}
        self.tasks: dict[str, asyncio.Task] = {}
        self.lock = asyncio.Lock()

    def resolve(self, file_name: str) -> Path:
        """只接受目录内的相对路径。指向目录外的路径和符号链接都会被拒绝。"""
        root = self.docs_dir.resolve()
        path = (root / file_name).resolve()
        if not path.is_relative_to(root):
            raise FileRejected("只能处理资料目录里的文件")
        if path.suffix.lower() not in SUFFIXES:
            raise FileRejected("目前只支持 PDF、Docx 和 HTML 文件")
        if not path.is_file():
            raise FileRejected(f"资料目录里没有“{file_name}”")
        if path.stat().st_size == 0:
            raise FileRejected(f"“{file_name}”是空文件")
        return path

    def files(self) -> list[str]:
        """资料目录里可以入库的文件，返回相对路径。跳过临时文件和网页附件。"""
        if not self.docs_dir.is_dir():
            return []
        return sorted(
            path.relative_to(self.docs_dir).as_posix()
            for path in self.docs_dir.rglob("*")
            if path.is_file()
            and path.suffix.lower() in SUFFIXES
            and not path.name.startswith(("~$", "."))
            and not is_page_asset(path)
        )

    def submit(self, file_name: str, *, force: bool = False) -> Job:
        """登记任务并立即返回。同一份文件还在处理时返回原来的任务。"""
        path = self.resolve(file_name)
        name = path.relative_to(self.docs_dir.resolve()).as_posix()
        if job := self.active(name):
            return job
        for old in [job.job_id for job in self.jobs.values() if job.finished]:
            if len(self.jobs) < MAX_JOBS:
                break
            del self.jobs[old]
        job = Job(uuid4().hex[:12], name)
        self.jobs[job.job_id] = job
        task = asyncio.create_task(self._run(job, path, force))
        self.tasks[job.job_id] = task
        task.add_done_callback(lambda _: self.tasks.pop(job.job_id, None))
        return job

    def active(self, name: str) -> Job | None:
        """这个文件正在排队或处理的任务。"""
        jobs = (job for job in self.jobs.values() if job.file_name == name and not job.finished)
        return next(jobs, None)

    def forget(self, name: str) -> None:
        """文件已从知识库清掉，入库进度里不再显示它。"""
        self.jobs = {key: job for key, job in self.jobs.items() if job.file_name != name}

    def latest_jobs(self) -> list[Job]:
        """每个文件最近一次的任务。"""
        return list({job.file_name: job for job in self.jobs.values()}.values())

    async def _run(self, job: Job, path: Path, force: bool) -> None:
        async with self.lock:
            try:
                await self._ingest(job, path, force)
            except ParseError as error:
                job.status, job.message = "failed", str(error)
            except httpx.TransportError:
                log.exception("入库时连接失败：%s", job.file_name)
                job.status = "failed"
                job.message = "连不上文档解析服务或向量模型，请确认它们已经启动"
            except Exception:
                #!   详细原因只写日志，避免把内部地址和堆栈返回给模型。
                log.exception("入库失败：%s", job.file_name)
                job.status, job.message = "failed", "入库失败，原因见入库服务的日志"

    async def _ingest(self, job: Job, path: Path, force: bool) -> None:
        version = await asyncio.to_thread(file_version, path)
        if not force and (count := await self.store.complete(job.file_name, version)):
            job.status, job.chunks, job.message = "done", count, "内容没有变化，沿用已入库的结果"
            return
        job.status, job.message = "parsing", "正在解析文档"
        structured = await self.parse(path)
        chunks = split_document(structured)
        if path.suffix.lower() in HTML_SUFFIXES:
            chunks = restore(await asyncio.to_thread(path.read_bytes), chunks)
        if not chunks:
            job.status, job.message = "failed", "没有解析出文字内容"
            return
        job.status, job.chunks, job.message = "embedding", len(chunks), "正在生成向量"
        vectors = await self.embedder.documents(
            [embedding_text(job.file_name, chunk) for chunk in chunks]
        )
        job.status, job.message = "storing", "正在写入知识库"
        await self.store.prepare(len(vectors[0]))
        await self.store.replace(job.file_name, version, chunks, vectors)
        job.status, job.message = "done", f"已入库，共 {len(chunks)} 个片段"
