"""打开 SQLite 检查点，用于保存和恢复同一会话的图状态。"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver


@asynccontextmanager
async def open_checkpointer(database: Path | None) -> AsyncGenerator[AsyncSqliteSaver, None]:
    """打开异步检查点，database 为 None 时使用内存数据库。"""
    async with AsyncSqliteSaver.from_conn_string(
        str(database) if database is not None else ":memory:"
    ) as checkpointer:
        await checkpointer.setup()
        yield checkpointer
