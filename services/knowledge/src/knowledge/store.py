"""在 Qdrant 中保存和检索文本块。"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any
from uuid import NAMESPACE_URL, uuid5

from qdrant_client import AsyncQdrantClient, models

from . import config
from .chunking import Chunk

UPSERT_BATCH = 64


def _match(key: str, value: Any) -> models.FieldCondition:
    return models.FieldCondition(key=key, match=models.MatchValue(value=value))


class KnowledgeStore:
    """每个文本块是一个点。同名文件视为同一份文档，重新入库时整体替换。"""

    def __init__(self, client: AsyncQdrantClient | None = None):
        self.client = client or AsyncQdrantClient(
            url=config.QDRANT_URL, trust_env=False, timeout=30
        )
        self.name = config.COLLECTION

    async def ready(self) -> bool:
        return await self.client.collection_exists(self.name)

    async def prepare(self, size: int) -> None:
        """首次入库时建集合。已有集合的维度不同说明换过向量模型，此时报错。"""
        if not await self.ready():
            await self.client.create_collection(
                self.name,
                vectors_config=models.VectorParams(size=size, distance=models.Distance.COSINE),
            )
            for field, kind in (
                ("file_name", models.PayloadSchemaType.KEYWORD),
                ("version", models.PayloadSchemaType.KEYWORD),
                ("chunk_index", models.PayloadSchemaType.INTEGER),
            ):
                await self.client.create_payload_index(self.name, field, field_schema=kind)
            return
        current = (await self.client.get_collection(self.name)).config.params.vectors.size
        if current != size:
            raise ValueError(
                f"集合 {self.name} 的向量维度是 {current}，当前模型输出 {size}。"
                "更换向量模型后要换一个 QNA_COLLECTION 重新入库"
            )

    async def replace(
        self,
        file_name: str,
        version: str,
        chunks: Sequence[Chunk],
        vectors: Sequence[Sequence[float]],
    ) -> None:
        """先写入新版本，再删除同名文件的其他版本。中途失败时旧内容仍可检索。"""
        now = datetime.now(UTC).isoformat(timespec="seconds")
        points = [
            models.PointStruct(
                id=str(uuid5(NAMESPACE_URL, f"{file_name}\n{version}\n{index}")),
                vector=list(vector),
                payload={
                    "file_name": file_name,
                    "version": version,
                    "chunk_index": index,
                    "chunk_count": len(chunks),
                    "page_start": chunk.page_start,
                    "page_end": chunk.page_end,
                    "headings": list(chunk.headings),
                    "text": chunk.text,
                    "ingested_at": now,
                },
            )
            for index, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True))
        ]
        for start in range(0, len(points), UPSERT_BATCH):
            await self.client.upsert(self.name, points[start : start + UPSERT_BATCH], wait=True)
        #!   重新切片后块数可能变少，同一版本里多出来的旧块也要删掉。
        stale = models.Filter(
            must=[_match("file_name", file_name)],
            must_not=[
                models.Filter(
                    must=[
                        _match("version", version),
                        models.FieldCondition(
                            key="chunk_index", range=models.Range(lt=len(chunks))
                        ),
                    ]
                )
            ],
        )
        await self.client.delete(
            self.name, points_selector=models.FilterSelector(filter=stale), wait=True
        )

    async def delete(self, file_name: str) -> None:
        """删除一份文档的全部文本块。"""
        condition = models.Filter(must=[_match("file_name", file_name)])
        await self.client.delete(
            self.name, points_selector=models.FilterSelector(filter=condition), wait=True
        )

    async def complete(self, file_name: str, version: str) -> int:
        """返回这个版本已完整入库的块数；没有入库或只写了一部分时返回 0。"""
        if not await self.ready():
            return 0
        condition = models.Filter(must=[_match("file_name", file_name), _match("version", version)])
        points, _ = await self.client.scroll(self.name, scroll_filter=condition, limit=1)
        if not points:
            return 0
        stored = (await self.client.count(self.name, count_filter=condition, exact=True)).count
        return stored if stored == points[0].payload["chunk_count"] else 0

    async def documents(self) -> list[dict[str, Any]]:
        """每份文档一条，按文件名排序。"""
        if not await self.ready():
            return []
        found: dict[str, dict[str, Any]] = {}
        offset = None
        while True:
            points, offset = await self.client.scroll(
                self.name,
                scroll_filter=models.Filter(must=[_match("chunk_index", 0)]),
                limit=256,
                offset=offset,
            )
            for point in points:
                item = point.payload
                previous = found.get(item["file_name"])
                if previous is None or item["ingested_at"] > previous["ingested_at"]:
                    found[item["file_name"]] = {
                        "file_name": item["file_name"],
                        "chunks": item["chunk_count"],
                        "ingested_at": item["ingested_at"],
                    }
            if offset is None:
                return [found[name] for name in sorted(found)]

    async def search(
        self, vector: Sequence[float], *, limit: int, file_name: str | None = None
    ) -> list[dict[str, Any]]:
        if not await self.ready():
            return []
        result = await self.client.query_points(
            self.name,
            query=list(vector),
            query_filter=models.Filter(must=[_match("file_name", file_name)])
            if file_name
            else None,
            limit=limit * 3,
            with_payload=True,
        )
        #!   同一个网页常存了几份，相同的片段只留一条，免得挤掉别的内容。
        distinct = {}
        for point in result.points:
            distinct.setdefault("".join(point.payload["text"].split()), point)
        return [
            {**point.payload, "id": str(point.id), "score": round(point.score, 4)}
            for point in list(distinct.values())[:limit]
        ]
