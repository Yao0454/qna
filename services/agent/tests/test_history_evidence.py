"""以前各轮的查询结果不再发给模型，重复书写的正文会被截掉。"""

import asyncio
from types import SimpleNamespace

from agent.middleware import CurrentTurnEvidenceMiddleware, LookupFirstMiddleware
from agent.model import RepeatedAnswerGuard
from agent.tool_adapter import load_tools
from langchain.agents.middleware import ModelRequest
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from mcp.types import Tool, ToolAnnotations

END = 248069


def load(*remotes):
    async def list_tools(params=None):
        return SimpleNamespace(tools=list(remotes), nextCursor=None)

    return asyncio.run(load_tools([SimpleNamespace(list_tools=list_tools)]))


def test_only_earlier_read_only_results_are_hidden():
    schema = {"type": "object"}
    tools = load(
        Tool(name="search", inputSchema=schema, annotations=ToolAnnotations(readOnlyHint=True)),
        Tool(name="ingest", inputSchema=schema),
    )
    messages = [
        HumanMessage("住宿标准"),
        ToolMessage("旧原文", name="search", tool_call_id="1"),
        ToolMessage("job_id=abc", name="ingest", tool_call_id="2"),
        AIMessage("每晚 450 元 [1](#3fa9c01b)[3fa9c01b]。见[官网](https://example.com)"),
        HumanMessage("年假呢"),
        ToolMessage("新原文", name="search", tool_call_id="3"),
    ]
    request = SimpleNamespace(messages=messages, tools=tools)
    shown = [m.content for m in CurrentTurnEvidenceMiddleware().current_messages(request)]
    assert shown == [
        "住宿标准",
        CurrentTurnEvidenceMiddleware.OMITTED,
        "job_id=abc",
        "每晚 450 元。见[官网](https://example.com)",
        "年假呢",
        "新原文",
    ]
    assert messages[1].content == "旧原文"


def test_only_the_first_step_of_a_turn_must_call_a_tool():
    question = HumanMessage("年假呢")
    result = ToolMessage("原文", name="search", tool_call_id="1")
    tools = load(Tool(name="search", inputSchema={"type": "object"}))

    def choice(*messages):
        request = ModelRequest(model=None, messages=list(messages), tools=tools)
        return LookupFirstMiddleware().first_step(request).tool_choice

    assert choice(question) == "any"
    assert choice(question, AIMessage(""), result) is None


def visible(chunks):
    guard = RepeatedAnswerGuard()
    text = ""
    for delta, ids, finish in chunks:
        choice = {"delta": dict(delta), "token_ids": ids, "finish_reason": finish}
        guard.check("stream", choice)
        text += choice["delta"].get("content") or ""
    assert not guard.streams
    return text


def test_answer_rewritten_after_a_second_end_of_thinking_is_dropped():
    assert (
        visible(
            [
                ({"role": "assistant", "content": ""}, None, None),
                ({"reasoning": "想"}, [1], None),
                ({}, [END], None),
                ({"content": "\n\n"}, [2], None),
                ({"content": "答案"}, [3], None),
                ({}, [END], None),
                ({"content": "答案"}, [3], None),
                ({}, [4], "stop"),
            ]
        )
        == "\n\n答案"
    )


def test_other_empty_chunks_do_not_cut_the_answer():
    assert (
        visible(
            [
                ({"reasoning": "想"}, [1], None),
                ({}, [END], None),
                ({"content": "先查"}, [3], None),
                ({}, [5], None),
                ({"content": "一下"}, [3], None),
                ({"content": ""}, [4], "tool_calls"),
            ]
        )
        == "先查一下"
    )
