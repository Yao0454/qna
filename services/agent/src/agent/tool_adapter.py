"""管理本地 MCP 会话，并将 MCP 工具适配到 LangChain。"""

import json
import os
import re
from collections.abc import AsyncGenerator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Any

import httpx
from langchain_core.messages import ToolMessage
from langchain_core.tools import StructuredTool, ToolException
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import CallToolResult, PaginatedRequestParams, Tool

from .model import local_url
from .voice import SERVICE_CENTER

# *   可以接多个 MCP 服务，地址用逗号分隔。默认依次是知识库检索和资料入库。
mcp_urls = [
    url.strip()
    for url in os.environ.get(
        "QNA_MCP_URL", "http://127.0.0.1:8765/mcp,http://127.0.0.1:8766/mcp"
    ).split(",")
    if url.strip()
]


# *   没查到时，小模型爱推荐并不存在的主题、编造部门和渠道，同样在结果旁边提醒。
NOT_FOUND_HINT = (
    "\n\n如果这些内容没有回答用户的问题，只回答一句“这个问题我暂时没查到，"
    f"可以到{SERVICE_CENTER}咨询”，不要说知识库或资料里没有收录什么。"
    "不要猜具体是哪个部门、网站或公众号，也不要列举其他可以查询的主题。"
)


# *   引用编号是八位小写十六进制。
REF_ID = re.compile(r"[0-9a-f]{8}")


def evidence_rows(data: Any) -> tuple[str, list[dict[str, Any]]] | None:
    """找出自带引用编号的列表，返回它的键和各行。没有时整个结果共用一个编号。"""
    for key, rows in data.items() if isinstance(data, dict) else ():
        if (
            isinstance(rows, list)
            and rows
            and all(
                isinstance(row, dict)
                and isinstance(row.get("ref_id"), str)
                and REF_ID.fullmatch(row["ref_id"])
                for row in rows
            )
        ):
            return key, rows
    return None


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
        and REF_ID.fullmatch(source["ref_id"])
        and isinstance(source.get("datasource"), str)
        and isinstance(envelope.get("data"), dict)
    ):
        return source
    return None


@asynccontextmanager
async def open_mcp_session(url: str) -> AsyncGenerator[ClientSession, None]:
    """连接并初始化一个 MCP 服务，会话在退出上下文时关闭。"""
    async with (
        httpx.AsyncClient(trust_env=False, timeout=30) as http_client,
        streamable_http_client(local_url(url), http_client=http_client) as (read, write, _),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        yield session


@asynccontextmanager
async def open_mcp_sessions() -> AsyncGenerator[list[ClientSession], None]:
    """按配置顺序连接全部 MCP 服务。任何一个连不上都会报错，避免悄悄缺少工具。"""
    async with AsyncExitStack() as stack:
        yield [await stack.enter_async_context(open_mcp_session(url)) for url in mcp_urls]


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
    envelope = result.structuredContent or {}
    source = envelope.get("source")
    if not isinstance(source, dict) or not source.get("ref_id"):
        return content, {"structured_content": result.structuredContent}
    if found := evidence_rows(envelope.get("data")):
        # *   每段原文带上自己的引用标记，模型照抄即可。不给出整个结果的编号，免得用错。
        key, rows = found
        marked = [
            {
                **{k: v for k, v in row.items() if k != "ref_id"},
                "引用标记": f"[{row['ref_id']}]",
            }
            for row in rows
        ]
        content = json.dumps({**envelope["data"], key: marked}, ensure_ascii=False, indent=2)
        content += NOT_FOUND_HINT + (
            "\n\n如果用到了这些内容，每个用到它的句子、列表项和表格后面都要写引用标记："
            "事实出自哪一段，就把那一段的引用标记原样抄在后面，八位编号要写全，不要换成 1、2 这样的序号。"
            "一句话用到几段就依次写几个，没有用到的段落不要引用。"
        )
    else:
        # *   小模型在长对话里容易漏写引用，把写法放在结果旁边。
        content += NOT_FOUND_HINT + (
            "\n\n如果用到了这条结果，每个用到它的句子、列表项和表格后面都要写引用标记，"
            f"写法照抄：[{source['ref_id']}]。"
            f"例如：报销须在 30 天内提交 [{source['ref_id']}]。"
        )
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
        # *   只读声明决定以前各轮的结果能否在发给模型前隐去。
        metadata={"readOnlyHint": bool(remote.annotations and remote.annotations.readOnlyHint)},
    )


async def list_tools(session: ClientSession) -> list[StructuredTool]:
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


async def load_tools(sessions: Sequence[ClientSession]) -> list[StructuredTool]:
    """合并各服务的工具。重名时模型无法区分该调用哪一个，直接报错。"""
    tools = [tool for session in sessions for tool in await list_tools(session)]
    names = [tool.name for tool in tools]
    if repeated := sorted({name for name in names if names.count(name) > 1}):
        raise ValueError(f"多个 MCP 服务提供了同名工具：{'、'.join(repeated)}")
    return tools
