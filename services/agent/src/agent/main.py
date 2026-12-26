"""运行入口：打开会话、恢复检查点、保存澄清。

建图本身在组装模块。这里负责连接 MCP 服务和本地数据库，再把现成的工具交出去。
"""

from __future__ import annotations

import json
import os
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from uuid import uuid4

from langchain_core.messages import AIMessage
from langgraph.graph.state import CompiledStateGraph

from .activity import Activity, report_activity
from .assemble import create_workbench_agent
from .backend import AGENT_DIR
from .check import open_checkpointer
from .memory import load_preferences
from .model import routing_model
from .router import RouteResult, route_message
from .store import open_store
from .tool_adapter import load_tools, open_mcp_sessions

# *   会话检查点、偏好和本轮运行记录都放在这个目录，权限只给当前用户。
DATA_DIR = AGENT_DIR.parents[1] / "data" / "agent"
# *   未指定角色时使用的模式。环境变量可以把它改成问答。
default_user_role = os.environ.get("QNA_USER_ROLE", "default")


@asynccontextmanager
async def open_agent_for_user(
    user_role: str = default_user_role,
    *,
    thread_id: str | None = None,
    persist_history: bool = True,
    turn_mode: str | None = None,
) -> AsyncGenerator[CompiledStateGraph, None]:
    """打开一轮可以恢复的会话，离开时关闭工具服务和数据库连接。

    user_role 决定会话存在哪一条历史里。turn_mode 是这一轮实际使用的模式；
    没有本轮模式时，就用角色本身。persist_history 为假时不写检查点。
    """
    role = user_role.strip().lower() or "default"
    session_key = json.dumps([role, thread_id or uuid4().hex], ensure_ascii=False)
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
            turn_mode or role,
            data_tools=data_tools,
            checkpointer=checkpointer,
            store=store,
            preferences=await load_preferences(store),
        )
        yield agent.with_config(
            configurable={
                "thread_id": session_key,
                "turn_mode": turn_mode,
                "mcp_tool_names": tuple(tool.name for tool in data_tools),
            }
        )


def _branch_config(thread_id: str, checkpoint_id: str | None) -> dict:
    """拼出读取或写入某一条历史分支所需的配置。"""
    # *   没有父检查点时使用一个不存在的编号，让这一轮从新的分支开始。
    return {
        "configurable": {
            "thread_id": json.dumps(
                [default_user_role.strip().lower() or "default", thread_id], ensure_ascii=False
            ),
            "checkpoint_id": checkpoint_id or "00000000-0000-0000-0000-000000000000",
        }
    }


async def route_turn(messages, *, thread_id=None, checkpoint_id=None) -> RouteResult:
    """在分类之前恢复用户选中的历史，让分类器看到追问的上文。"""
    history = list(messages[:-1])
    if checkpoint_id:
        if not thread_id:
            raise ValueError("checkpoint 需要会话编号")
        async with open_checkpointer(DATA_DIR / "checkpoints.sqlite3") as saver:
            graph = create_workbench_agent("default", checkpointer=saver)
            snapshot = await graph.aget_state(_branch_config(thread_id, checkpoint_id))
            if not snapshot.values.get("messages") or snapshot.next:
                raise ValueError("找不到已完成的历史分支")
        history = [*snapshot.values["messages"], *history]
    return await route_message(
        messages[-1]["content"],
        history=history,
        model=routing_model,
    )


async def save_clarification(messages, question, *, thread_id, checkpoint_id=None) -> str:
    """把澄清问题写进同一条历史，返回新的检查点编号。

    下一轮用户补充信息时，仍能看到原来的问题和这次追问。
    找不到指定的历史分支时抛出 ValueError。
    """
    DATA_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    async with open_checkpointer(DATA_DIR / "checkpoints.sqlite3") as saver:
        graph = create_workbench_agent("default", checkpointer=saver)
        config = _branch_config(thread_id, checkpoint_id)
        if checkpoint_id:
            previous = await graph.aget_state(config)
            if not previous.values.get("messages") or previous.next:
                raise ValueError("找不到已完成的历史分支")
        updated = await graph.aupdate_state(
            config, {"messages": [*messages, AIMessage(content=question)]}, as_node="model"
        )
        #!   若写入后还有未走完的中间步骤，直接标为结束，不再发起第二次模型调用。
        if (await graph.aget_state(updated)).next:
            updated = await graph.aupdate_state(updated, None, as_node="__end__")
        return updated["configurable"]["checkpoint_id"]
