"""调用本机 vLLM 的向量接口。"""

from collections.abc import Sequence

import httpx

from . import config

BATCH = 16
# *   Qwen3-Embedding 要求查询带任务说明，文档不带。
QUERY_TEMPLATE = (
    "Instruct: Given a question, retrieve passages from the documents that answer it\nQuery:{}"
)


class Embedder:
    def __init__(self, client: httpx.AsyncClient | None = None):
        self.client = client or httpx.AsyncClient(trust_env=False, timeout=120)

    async def documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), BATCH):
            batch = list(texts[start : start + BATCH])
            response = await self.client.post(
                f"{config.EMBED_URL}/embeddings",
                json={"model": config.EMBED_MODEL, "input": batch},
            )
            response.raise_for_status()
            rows = sorted(response.json()["data"], key=lambda row: row["index"])
            if len(rows) != len(batch):
                raise ValueError("向量接口返回的数量与输入不一致")
            vectors.extend(row["embedding"] for row in rows)
        return vectors

    async def query(self, text: str) -> list[float]:
        return (await self.documents([QUERY_TEMPLATE.format(text)]))[0]
