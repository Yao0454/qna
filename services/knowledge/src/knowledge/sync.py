"""让知识库跟随资料目录：新增和修改的文件自动入库，删除的文件从知识库清掉。"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from time import monotonic

from .pipeline import FileRejected, Job, Pipeline, file_version

log = logging.getLogger(__name__)
# *   入库失败后依次等待这些秒数再试，用完后等文件变化或服务重启。
RETRY_SECONDS = (60, 300, 1800)

# *   文件大小和修改时间，两者都没变就认为文件没变。
Signature = tuple[int, int]


@dataclass
class Submitted:
    signature: Signature
    job: Job | None = None
    failures: int = 0
    retry_at: float | None = None


class DirectorySync:
    """定时扫描目录。两次扫描结果一致才处理，避免读到没传完的文件或误删正在替换的文件。"""

    def __init__(self, pipeline: Pipeline):
        self.pipeline = pipeline
        self.seen: dict[str, Signature] = {}
        self.missing: set[str] = set()
        self.submitted: dict[str, Submitted] = {}

    async def run(self, seconds: float) -> None:
        while True:
            try:
                await self.scan()
            except Exception:
                #!   Qdrant 暂时连不上等情况留到下次扫描，循环不能因此停止。
                log.exception("同步资料目录失败，稍后重试")
            await asyncio.sleep(seconds)

    async def scan(self) -> None:
        #!   目录不存在多半是配置或挂载出错，此时不能当作文件全部被删。
        if not self.pipeline.docs_dir.is_dir():
            self.seen, self.missing = {}, set()
            return
        previous, self.seen = self.seen, self._signatures()
        for name, signature in self.seen.items():
            if previous.get(name) == signature and not self.pipeline.active(name):
                await self._update(name, signature)
        await self._remove_missing()

    def _signatures(self) -> dict[str, Signature]:
        found = {}
        for name in self.pipeline.files():
            try:
                stat = (self.pipeline.docs_dir / name).stat()
            except FileNotFoundError:
                continue
            found[name] = (stat.st_size, stat.st_mtime_ns)
        return found

    async def _update(self, name: str, signature: Signature) -> None:
        record = self.submitted.get(name)
        if record is None or record.signature != signature:
            record = Submitted(signature)
        elif record.job is None or record.job.status != "failed":
            return
        elif record.retry_at is None:
            if record.failures < len(RETRY_SECONDS):
                record.retry_at = monotonic() + RETRY_SECONDS[record.failures]
                record.failures += 1
            return
        elif monotonic() < record.retry_at:
            return
        record.retry_at = None
        try:
            path = self.pipeline.resolve(name)
            version = await asyncio.to_thread(file_version, path)
            # *   服务重启后大多数文件都已入库，直接跳过，不产生任务记录。
            if await self.pipeline.store.complete(name, version):
                record.job = None
            else:
                record.job = self.pipeline.submit(name)
                log.info("自动入库：%s", name)
        except FileRejected as error:
            log.warning("跳过 %s：%s", name, error)
            record.job = None
        except FileNotFoundError:
            return
        self.submitted[name] = record

    async def _remove_missing(self) -> None:
        indexed = {item["file_name"] for item in await self.pipeline.store.documents()}
        missing = {
            name
            for name in indexed
            if name not in self.seen
            and not self.pipeline.active(name)
            and not (self.pipeline.docs_dir / name).exists()
        }
        for name in missing & self.missing:
            await self.pipeline.store.delete(name)
            self.pipeline.forget(name)
            log.info("文件已删除，从知识库清掉：%s", name)
        self.missing = missing - self.missing
        for name in self.submitted.keys() - self.seen.keys():
            del self.submitted[name]
