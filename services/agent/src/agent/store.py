"""打开 SQLite Store，为多个会话提供按命名空间和键访问的持久数据。"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from langgraph.store.sqlite.aio import AsyncSqliteStore


@asynccontextmanager
async def open_store(database: Path) -> AsyncGenerator[AsyncSqliteStore, None]:
    """打开用于保存本地用户偏好的异步 Store。"""
    async with AsyncSqliteStore.from_conn_string(str(database)) as store:
        await store.setup()
        yield store
