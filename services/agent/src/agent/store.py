"""打开 SQLite Store，为多个会话提供按命名空间和键访问的持久数据。"""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from langgraph.store.sqlite.aio import AsyncSqliteStore

_setup = asyncio.Lock()


@asynccontextmanager
async def open_store(database: Path) -> AsyncGenerator[AsyncSqliteStore, None]:
    """打开用于保存本地用户偏好的异步 Store。"""
    async with AsyncSqliteStore.from_conn_string(str(database)) as store:
        # *   第一次建库时几个人同时提问，会重复建表而报错。
        async with _setup:
            await store.setup()
        yield store
