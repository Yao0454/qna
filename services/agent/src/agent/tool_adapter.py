"""管理本地 MCP 会话，并将 MCP 工具适配到 LangChain。"""

import os
import re
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool, ToolException
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, PaginatedRequestParams, Tool

from .model import local_url

mcp_url = os.environ.get("QNA_MCP_URL", "http://127.0.0.1:8765/mcp")


def tool_envelope(message: ToolMessage) -> dict[str, Any]:
    artifact = message.artifact if isinstance(message.artifact, dict) else {}
    envelope = artifact.get("structured_content")
    return envelope if isinstance(envelope, dict) else {}


def tool_evidence_source(message: ToolMessage, call: dict) -> dict[str, Any] | None:
    envelope = tool_envelope(message)
    source = envelope.get("source")
    if (
        message.status == "success"
        and not envelope.get("error")
        and isinstance(source, dict)
        and source.get("tool") == call["name"]
        and isinstance(source.get("ref_id"), str)
        and re.fullmatch(r"[0-9a-f]{8}", source["ref_id"])
        and isinstance(source.get("datasource"), str)
        and isinstance(envelope.get("data"), dict)
    ):
        return source
    return None


@asynccontextmanager
async def open_mcp_session() -> AsyncGenerator[ClientSession, None]:
    """连接并初始化 MCP，会话在退出上下文时关闭。"""
    async with (
        httpx.AsyncClient(trust_env=False, timeout=30) as http_client,
        streamable_http_client(local_url(mcp_url), http_client=http_client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


def convert_result(result: CallToolResult) -> tuple[str, dict[str, Any]]:
    """生成给模型的文本和保留结构化数据的 artifact。"""
    parts = []
    for block in result.content:
        if block.type != "text":
            raise NotImplementedError(f"暂不支持的 MCP 内容类型：{block.type}")
        parts.append(block.text)
    content = "\n".join(parts)
    if result.isError:
        raise ToolException(content or "MCP 工具执行失败")
    return content, {"structured_content": result.structuredContent}


def adapt_tool(session: ClientSession, remote: Tool) -> StructuredTool:
    """用 MCP 声明的名称、说明和参数格式构造一个 LangChain 工具。"""

    async def forward(**arguments: Any) -> tuple[str, dict[str, Any]]:
        result = await session.call_tool(remote.name, arguments=arguments)
        return convert_result(result)

    return StructuredTool(
        name=remote.name,
        description=remote.description or "",
        args_schema=remote.inputSchema,
        coroutine=forward,
        response_format="content_and_artifact",
        handle_tool_error=True,
    )


async def load_tools(session: ClientSession) -> list[StructuredTool]:
    """用已初始化的 MCP 会话读取全部工具声明，并逐个创建执行对象。"""

    tools = []

    cursor = None
    while True:
        params = PaginatedRequestParams(cursor=cursor) if cursor else None
        page = await session.list_tools(params=params)

        tools.extend(adapt_tool(session, remote) for remote in page.tools)

        if not page.nextCursor:
            return tools

        cursor = page.nextCursor
