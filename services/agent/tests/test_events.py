"""Exercise the workbench adapter with a compiled graph, including parallel tool results."""

import asyncio
import json

import pytest
from agent import events
from agent.events import graph_events
from agent.model import local_model
from langchain.agents import create_agent
from langchain_core.language_models.fake_chat_models import (
    FakeListChatModel,
)
from langchain_core.messages import AIMessage, AIMessageChunk, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from langchain_core.tools import tool
from langgraph.graph import END, START, MessagesState, StateGraph


def call(name, ident, **args):
    return {"name": name, "id": ident, "args": args, "type": "tool_call"}


def test_stream_text_parallel_evidence_and_draft_reset(monkeypatch):
    monkeypatch.setitem(
        events.TOOL_DISPLAY, "get_document", ("文档", (("meta.pages", "页数", "页"),))
    )

    async def check():
        finish_model = asyncio.Event()
        second_document_ready = asyncio.Event()
        calls = [
            call("get_document", "first", doc_id="d2"),
            call("get_document", "second", doc_id="d3"),
            call("read_file", "skill", file_path="/skills/test"),
            call("get_document", "missing", doc_id="d4"),
            call("get_note", "new", doc_id="d2"),
            call("get_note", "invalid", doc_id="d3"),
        ]

        class TestModel(FakeListChatModel):
            def bind_tools(self, tools, **kwargs):
                return self

            async def _astream(self, messages, **kwargs):
                for key in ("reasoning", "reasoning_content"):
                    chunk = local_model._convert_chunk_to_generation_chunk(
                        {"choices": [{"delta": {key: "PRIVATE_TEST_MARKER"}}]}, AIMessageChunk, {}
                    )
                    assert "PRIVATE_TEST_MARKER" not in chunk.model_dump_json()
                    yield chunk
                if isinstance(messages[-1], ToolMessage):
                    yield ChatGenerationChunk(message=AIMessageChunk(content="真"))
                    # A buffered implementation would hang before sending this chunk.
                    await finish_model.wait()
                    yield ChatGenerationChunk(message=AIMessageChunk(content="实回复"))
                else:
                    yield ChatGenerationChunk(message=AIMessageChunk(content="正在查"))
                    chunks = [
                        {
                            "index": i,
                            "id": c["id"],
                            "name": c["name"],
                            "args": json.dumps(c["args"]),
                        }
                        for i, c in enumerate(calls)
                    ]
                    yield ChatGenerationChunk(
                        message=AIMessageChunk(content="", tool_call_chunks=chunks)
                    )

        @tool(response_format="content_and_artifact")
        async def get_document(doc_id: str) -> tuple[str, dict]:
            """读取测试文档。"""
            # The tool node schedules the calls concurrently; finish d3 before d2.
            if doc_id == "d2":
                await second_document_ready.wait()
            if doc_id == "d3":
                second_document_ready.set()
            envelope = {
                "source": {
                    "ref_id": "123abcde" if doc_id == "d2" else "cdef9876",
                    "tool": "get_document",
                    "datasource": "local_file",
                },
                "data": {"meta": {"pages": 12}},
            }
            if doc_id == "d4":
                envelope = {"error": {"code": "NOT_FOUND", "message": "找不到文档。"}}
            return "摘要", {"structured_content": envelope}

        @tool
        async def read_file(file_path: str) -> str:
            """读取测试技能。"""
            return "技能"

        @tool(response_format="content_and_artifact")
        async def get_note(doc_id: str) -> tuple[str, dict]:
            """读取测试备注。"""
            return "备注", {
                "structured_content": {
                    "source": {
                        "ref_id": "8bac0123" if doc_id == "d2" else "invalid",
                        "tool": "get_note",
                        "datasource": "local_file",
                    },
                    "data": {"note": "测试备注"},
                }
            }

        graph = create_agent(
            TestModel(responses=[]), tools=[get_document, read_file, get_note]
        ).with_config(configurable={"mcp_tool_names": ("get_document", "get_note")})
        flow = graph_events(graph, [{"role": "user", "content": "比较这几份文档"}])
        received = []
        answer = ""
        async with asyncio.timeout(8):
            async for name, data in flow:
                received.append((name, data))
                if name == "token_reset":
                    assert answer == "正在查"
                    answer = ""
                if name == "token":
                    answer += data["text"]
                    if answer == "真":
                        # A buffered implementation would hang before sending this chunk.
                        finish_model.set()

        assert answer == "真实回复"
        phases = [d for n, d in received if n == "activity" and d["kind"] == "thinking"]
        assert [(d["id"], d["status"]) for d in phases] == [
            ("thinking-1", "start"),
            ("thinking-1", "end"),
            ("thinking-2", "start"),
            ("thinking-2", "end"),
        ]
        assert all(d["duration_ms"] >= 0 for d in phases if d["status"] == "end")
        assert "PRIVATE_TEST_MARKER" not in str(received)
        assert [data["call_id"] for name, data in received if name == "tool_call"] == [
            "first",
            "second",
            "missing",
            "new",
            "invalid",
        ]
        assert sorted(data["call_id"] for name, data in received if name == "tool_result") == [
            "first",
            "invalid",
            "missing",
            "new",
            "second",
        ]
        assert len([data for name, data in received if name == "step"]) == 10
        citations = {
            data["ref_id"]: data["target"] for name, data in received if name == "citation"
        }
        assert [ref for ref, target in citations.items() if target["tool"] == "get_document"] == [
            "cdef9876",
            "123abcde",
        ]
        assert set(citations) == {"cdef9876", "123abcde", "8bac0123"}
        assert citations["8bac0123"] == {
            "title": "get_note",
            "tool": "get_note",
            "detail": "local_file",
            "fields": [],
        }
        assert any(
            name == "step" and data["step_id"] == "new" and data["name"] == "get_note"
            for name, data in received
        )
        assert citations["cdef9876"]["fields"] == [
            {
                "path": "meta.pages",
                "label": "页数",
                "unit": "页",
                "value": 12,
            }
        ]
        assert any(
            name == "tool_result" and data.get("code") == "NOT_FOUND" for name, data in received
        )

    asyncio.run(check())


@pytest.mark.parametrize(
    "message",
    [
        AIMessage(content="", tool_calls=[call("read_file", "skill", file_path="/skills/test")]),
        AIMessage(content="\n \n"),
    ],
)
def test_missing_final_answer_is_reported(message):
    async def check():
        graph = StateGraph(MessagesState)
        graph.add_node(
            "model",
            lambda _: {"messages": [message]},
        )
        graph.add_edge(START, "model")
        graph.add_edge("model", END)
        events = [
            item
            async for item in graph_events(graph.compile(), [{"role": "user", "content": "hi"}])
        ]
        assert len(events) == 1
        assert events[0][0] == "error" and events[0][1]["code"] == "NO_FINAL_ANSWER"

    asyncio.run(check())


def test_subgraph_tool_message_emits_one_citation():
    artifact = {
        "structured_content": {
            "source": {
                "ref_id": "abc12345",
                "tool": "search_passages",
                "datasource": "local_file",
            },
            "data": {"passages": []},
        }
    }

    def child(_state):
        return {
            "messages": [
                AIMessage(
                    content="",
                    tool_calls=[call("search_passages", "wf", doc_id="d2")],
                ),
                ToolMessage(
                    content="特征",
                    tool_call_id="wf",
                    name="search_passages",
                    status="success",
                    artifact=artifact,
                ),
            ]
        }

    nested = StateGraph(MessagesState)
    nested.add_node("work", child)
    nested.add_edge(START, "work")
    nested.add_edge("work", END)
    parent = StateGraph(MessagesState)
    parent.add_node("child", nested.compile())
    parent.add_node("model", lambda _: {"messages": [AIMessage(content="资料已核对。")]})
    parent.add_edge(START, "child")
    parent.add_edge("child", "model")
    parent.add_edge("model", END)
    graph = parent.compile().with_config(configurable={"mcp_tool_names": ("search_passages",)})

    async def check():
        events = [
            item async for item in graph_events(graph, [{"role": "user", "content": "查资料"}])
        ]
        citations = [data for name, data in events if name == "citation"]
        assert [item["ref_id"] for item in citations] == ["abc12345"]
        assert "资料已核对" in "".join(data["text"] for name, data in events if name == "token")

    asyncio.run(check())


def test_length_limited_report_is_reported_as_incomplete():
    async def check():
        graph = StateGraph(MessagesState)
        graph.add_node(
            "model",
            lambda _: {
                "messages": [
                    AIMessage(content="主要差异：", response_metadata={"finish_reason": "length"})
                ]
            },
        )
        graph.add_edge(START, "model")
        graph.add_edge("model", END)
        events = [e async for e in graph_events(graph.compile(), [("user", "对比资料")])]
        assert events[-1][0] == "error"
        assert events[-1][1]["code"] == "ANSWER_TRUNCATED"

    asyncio.run(check())
