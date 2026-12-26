import asyncio
from types import SimpleNamespace

import pytest
from agent.tool_adapter import load_tools
from mcp.types import Tool


class FakeSession:
    def __init__(self, *pages):
        self.pages = pages

    async def list_tools(self, params=None):
        index = int(params.cursor) if params else 0
        more = str(index + 1) if index + 1 < len(self.pages) else None
        tools = [Tool(name=name, inputSchema={"type": "object"}) for name in self.pages[index]]
        return SimpleNamespace(tools=tools, nextCursor=more)


def test_tools_from_every_service_and_page_are_merged():
    tools = asyncio.run(load_tools([FakeSession(["a"], ["b"]), FakeSession(["c"])]))
    assert [tool.name for tool in tools] == ["a", "b", "c"]


def test_duplicate_tool_names_are_rejected():
    with pytest.raises(ValueError, match="同名工具：a"):
        asyncio.run(load_tools([FakeSession(["a"]), FakeSession(["a", "b"])]))
