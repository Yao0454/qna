"""专职子代理规格，以及它们出现在对应模式的 task 工具里。"""

import asyncio
import json
from typing import get_args

import pytest
from agent.assemble import PROMPT, SCHOOL, create_workbench_agent
from agent.events import graph_events
from agent.scope import GUIDANCE, Reason, create_reply_tool
from agent.subagents import SubagentDefinition, build_subagents
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.messages.tool import tool_call
from langchain_core.tools import StructuredTool, tool


class NamedModel(FakeMessagesListChatModel):
    model_name: str = "assemble-test"

    def bind_tools(self, tools, **kwargs):
        object.__setattr__(self, "bound", list(tools))
        return self

    def _get_ls_params(self, **kwargs):
        return {"ls_provider": "assemble", "ls_model_name": self.model_name}


@tool
def list_documents() -> str:
    """列出文档。"""
    return "documents"


@tool(response_format="content_and_artifact")
async def search_passages(query: str):
    """返回可引用的测试段落。"""
    ref = {"甲": "abc12345", "乙": "abc12346"}[query]
    return f"{query} 的原文，引用 {ref}", {
        "structured_content": {
            "source": {"tool": "search_passages", "datasource": "test", "ref_id": ref},
            "data": {"passages": [query]},
        }
    }


DATA_TOOLS = [list_documents, search_passages]


@pytest.fixture
def passage_review(monkeypatch):
    definition = SubagentDefinition(
        "passage-review",
        "检索并核对指定主题的段落。",
        "knowledge-qa",
        frozenset({"search_passages", "not_available"}),
    )
    monkeypatch.setattr("agent.subagents.SUBAGENT_DEFINITIONS", (definition,))


def call_tool(name, call_id, **args):
    return AIMessage(content="", tool_calls=[tool_call(name=name, id=call_id, args=args)])


def delegate():
    return call_tool(
        "task", "delegate", subagent_type="passage-review", description="核对甲和乙的原文"
    )


def qa_graph(monkeypatch, responses):
    model = NamedModel(responses=responses)
    monkeypatch.setattr("agent.assemble.parent_model", lambda: model)
    return model, create_workbench_agent(data_tools=DATA_TOOLS).with_config(
        configurable={"mcp_tool_names": ("list_documents", "search_passages")}
    )


def test_no_subagents_until_registered():
    assert build_subagents(DATA_TOOLS, model=NamedModel(responses=[])) == []


def test_registered_subagent_keeps_its_tools_and_skills(passage_review):
    model = NamedModel(responses=[])
    [spec] = build_subagents(DATA_TOOLS, model=model)
    assert spec["name"] == "passage-review"
    assert [tool.name for tool in spec["tools"]] == ["search_passages"]
    assert spec["skills"] == ["/skills/"]


def test_parent_tools_follow_the_allowlist(monkeypatch, passage_review):
    def bound_names():
        model, graph = qa_graph(monkeypatch, [AIMessage(content="好")])
        asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="你好")]}))
        return {tool.name: tool for tool in model.bound}

    everything = bound_names()
    assert {"task", "list_documents", "search_passages"} <= set(everything)
    assert "- passage-review:" in everything["task"].description
    assert "- general-purpose:" not in everything["task"].description

    monkeypatch.setattr("agent.assemble.PARENT_DATA_TOOLS", {"list_documents"})
    restricted = bound_names()
    assert "list_documents" in restricted and "search_passages" not in restricted


@pytest.mark.parametrize("limit", ["MODEL", "TOOL"])
def test_subagent_call_limit_preserves_evidence_and_parent_answer(
    monkeypatch, passage_review, limit
):
    monkeypatch.setattr(f"agent.subagents.MAXIMUM_SUBAGENT_{limit}_CALLS", 1)
    _, graph = qa_graph(
        monkeypatch,
        [
            delegate(),
            call_tool("search_passages", "first", query="甲"),
            *([call_tool("search_passages", "second", query="乙")] if limit == "TOOL" else []),
            AIMessage(content="已取得甲的原文。[1](#abc12345)"),
        ],
    )

    async def check():
        result = await graph.ainvoke({"messages": [HumanMessage(content="查资料")]})
        task = next(msg for msg in result["messages"] if isinstance(msg, ToolMessage))
        report = json.loads(task.text)
        assert report["status"] == "partial"
        assert "abc12345" in task.text
        assert result["messages"][-1].text == "已取得甲的原文。[1](#abc12345)"

    asyncio.run(check())


def test_tool_call_limit_still_ends_with_an_answer(monkeypatch):
    calls = [tool_call(name="list_documents", id=f"c{n}", args={}) for n in range(10)]
    _, graph = qa_graph(
        monkeypatch, [AIMessage(content="", tool_calls=calls), AIMessage(content="已查到一部分。")]
    )
    result = asyncio.run(graph.ainvoke({"messages": [HumanMessage(content="查资料")]}))
    results = [m for m in result["messages"] if isinstance(m, ToolMessage)]
    assert [m.status for m in results].count("success") == 8 and len(results) == 10
    assert result["messages"][-1].text == "已查到一部分。"


def test_scope_guard_is_offered_and_its_hint_reaches_only_the_model(monkeypatch):
    model, graph = qa_graph(
        monkeypatch,
        [
            call_tool("reply_without_lookup", "skip", reason="out_of_scope"),
            AIMessage(content="我只回答知识库相关的问题。"),
        ],
    )

    async def check():
        events = [item async for item in graph_events(graph, [HumanMessage(content="写首诗")])]
        assert {name for name, _ in events} <= {"activity", "token"}
        assert [p["text"] for name, p in events if name == "token"] == [
            "我只回答知识库相关的问题。"
        ]

    asyncio.run(check())
    assert "reply_without_lookup" in {tool.name for tool in model.bound}


def test_delegated_tool_results_become_citations(monkeypatch, passage_review):
    _, graph = qa_graph(
        monkeypatch,
        [
            delegate(),
            call_tool("search_passages", "a", query="甲"),
            call_tool("search_passages", "b", query="乙"),
            call_tool("SubagentReport", "report", status="success", text="已核对。"),
            AIMessage(content="两处说法一致。"),
        ],
    )

    async def check():
        events = [
            item async for item in graph_events(graph, [{"role": "user", "content": "对比资料"}])
        ]
        assert not [payload for name, payload in events if name == "error"]
        assert [payload["ref_id"] for name, payload in events if name == "citation"] == [
            "abc12345",
            "abc12346",
        ]
        assert "两处说法一致。" in "".join(p["text"] for name, p in events if name == "token")

    asyncio.run(check())


def test_topics_come_from_indexed_documents_and_failures_are_harmless():
    async def forward():
        documents = [{"file_name": "校园卡管理办法.pdf"}]
        return "", {"structured_content": {"data": {"documents": documents}}}

    async def broken():
        raise ConnectionError

    async def reply(coroutine, reason):
        lister = StructuredTool(
            name="list_documents", description="列表", args_schema={}, coroutine=coroutine
        )
        return await create_reply_tool([lister]).ainvoke({"reason": reason})

    assert "校园卡管理办法.pdf" in asyncio.run(reply(forward, "out_of_scope"))
    assert asyncio.run(reply(broken, "out_of_scope")) == GUIDANCE["out_of_scope"]
    crisis = asyncio.run(reply(forward, "crisis"))
    assert crisis == GUIDANCE["crisis"] and "12356" in crisis
    assert set(GUIDANCE) == set(get_args(Reason))


def test_school_name_is_filled_in():
    assert "{" not in PROMPT and f"你是{SCHOOL}的校园智能助手" in PROMPT
