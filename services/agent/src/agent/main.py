"""运行入口：打开会话并恢复检查点。

建图本身在组装模块。这里负责连接 MCP 服务和本地数据库，再把现成的工具交出去。
"""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from uuid import uuid4

from langgraph.graph.state import CompiledStateGraph

from .activity import Activity, report_activity
from .assemble import create_workbench_agent
from .backend import AGENT_DIR
from .check import open_checkpointer
from .memory import load_preferences
from .store import open_store
from .tool_adapter import load_tools, open_mcp_sessions

# *   会话检查点、偏好和本轮运行记录都放在这个目录，权限只给当前用户。
DATA_DIR = AGENT_DIR.parents[1] / "data" / "agent"


@asynccontextmanager
async def open_agent(
    *, thread_id: str | None = None, persist_history: bool = True
) -> AsyncGenerator[CompiledStateGraph, None]:
    """打开一轮可以恢复的会话，离开时关闭工具服务和数据库连接。

    persist_history 为假时不写检查点。
    """
    # *   第一项是固定值，保留它才能读到已有的会话。
    session_key = json.dumps(["default", thread_id or uuid4().hex])
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)

    async with AsyncExitStack() as stack:
        async with report_activity(Activity("mcp-connect", "mcp", "连接 MCP 服务")):
            sessions = await stack.enter_async_context(open_mcp_sessions())
        async with report_activity(Activity("mcp-tools", "mcp", "获取可用工具")) as discovery:
            data_tools = await load_tools(sessions)
            discovery.detail = f"{len(data_tools)} 个工具"
        checkpointer = await stack.enter_async_context(
            open_checkpointer(DATA_DIR / "checkpoints.sqlite3" if persist_history else None)
        )
        store = await stack.enter_async_context(open_store(DATA_DIR / "store.sqlite3"))
        agent = create_workbench_agent(
            data_tools=data_tools,
            checkpointer=checkpointer,
            store=store,
            preferences=await load_preferences(store),
        )
        yield agent.with_config(
            configurable={
                "thread_id": session_key,
                "mcp_tool_names": tuple(tool.name for tool in data_tools),
            }
        )
