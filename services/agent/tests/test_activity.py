import asyncio
from contextlib import aclosing, asynccontextmanager

import agent.main as agent_main
import pytest
from agent.activity import stream_with_activity
from agent.events import graph_events
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage


def test_mcp_start_precedes_handshake_and_disconnect_releases_session(monkeypatch, tmp_path):
    async def check():
        connecting = asyncio.Event()
        release = asyncio.Event()
        handshake_done = asyncio.Event()
        closed = asyncio.Event()

        @asynccontextmanager
        async def connect():
            try:
                connecting.set()
                await release.wait()
                handshake_done.set()
                yield object()
            finally:
                closed.set()

        monkeypatch.setattr(agent_main, "DATA_DIR", tmp_path)
        monkeypatch.setattr(agent_main, "open_mcp_sessions", connect)

        async def run():
            async with agent_main.open_agent():
                yield "token", {"text": "unexpected"}

        async with asyncio.timeout(4), aclosing(stream_with_activity(run)) as events:
            kind, item = await anext(events)
            assert kind == "activity" and item["id"] == "mcp-connect" and item["status"] == "start"
            await connecting.wait()
            assert not handshake_done.is_set()
        assert closed.is_set()

    asyncio.run(check())


def test_mcp_discovery_error_carries_no_internal_error_text(monkeypatch, tmp_path):
    @asynccontextmanager
    async def connect():
        yield object()

    async def failed(session):
        raise ValueError("private transport detail")

    async def run():
        async with agent_main.open_agent():
            yield "token", {"text": "unexpected"}

    async def check():
        events = []
        with pytest.raises(ValueError, match="private transport detail"):
            async for item in stream_with_activity(run):
                events.append(item)
        assert [(data["id"], data["status"]) for _, data in events] == [
            ("mcp-connect", "start"),
            ("mcp-connect", "end"),
            ("mcp-tools", "start"),
            ("mcp-tools", "error"),
        ]
        assert "private transport detail" not in str(events)

    monkeypatch.setattr(agent_main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_main, "open_mcp_sessions", connect)
    monkeypatch.setattr(agent_main, "load_tools", failed)
    asyncio.run(check())


def test_deepagent_distinguishes_indexed_and_read_skills(monkeypatch):
    class TestModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

    calls = [
        {
            "name": "read_file",
            "id": ident,
            "args": {"file_path": f"/skills/{name}/{file}"},
        }
        for ident, name, file in [
            ("ok", "knowledge-qa", "SKILL.md"),
            ("missing", "no-such-skill", "SKILL.md"),
        ]
    ]
    model = TestModel(responses=[AIMessage("", tool_calls=calls), AIMessage("已完成")])
    monkeypatch.setattr("agent.assemble.parent_model", lambda: model)

    async def check():
        from agent.assemble import create_workbench_agent

        graph = create_workbench_agent()
        data = [
            event
            async for typ, event in graph_events(graph, [{"role": "user", "content": "读取技能"}])
            if typ == "activity"
        ]
        index = [item for item in data if item["kind"] == "skills"]
        assert [item["status"] for item in index] == ["start", "end"]
        assert index[-1]["detail"] == "knowledge-qa"
        assert [(item["status"], item["name"]) for item in data if item["id"] == "skill-ok"] == [
            ("start", "读取技能 knowledge-qa"),
            ("end", "读取技能 knowledge-qa"),
        ]
        assert [
            (item["status"], item["name"]) for item in data if item["id"] == "skill-missing"
        ] == [("start", "读取技能 no-such-skill"), ("error", "读取技能 no-such-skill")]
        assert "/skills/" not in str(data)

    asyncio.run(check())


def test_thinking_is_short_and_only_after_the_search():
    from agent.model import NO_THINKING, THINKING_TOKENS, local_model
    from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

    asked = HumanMessage("校园卡丢了怎么办")
    call = {"name": "search_knowledge", "id": "1", "args": {"query": "补卡"}}
    search = AIMessage("", tool_calls=[call])
    found = ToolMessage("原文", tool_call_id="1")

    def options(*messages, **kwargs):
        return local_model._get_request_payload(list(messages), **kwargs)["extra_body"]

    assert options(asked) == NO_THINKING
    answering = options(asked, search, found)
    assert answering["thinking_token_budget"] == THINKING_TOKENS
    assert answering["chat_template_kwargs"]["enable_thinking"]
    assert options(asked, extra_body=NO_THINKING) == NO_THINKING


def test_live_notes_come_from_reasoning_and_expire_before_the_answer():
    from agent.activity import NoteEdit, capture_reasoning

    async def check():
        delivered = asyncio.Event()
        busy = asyncio.Event()
        cancelled = asyncio.Event()
        fragment = "PRIVATE" * 12

        async def summarize(snapshot, shown):
            if snapshot == fragment:
                assert shown == ()
                return NoteEdit("核对两份文档的范围")
            assert shown == ("核对两份文档的范围",)
            busy.set()
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        async def run():
            capture_reasoning(fragment)
            yield "activity", {"kind": "thinking", "id": "r1", "status": "start"}
            await delivered.wait()
            capture_reasoning("SECOND" * 16)
            await busy.wait()
            yield "activity", {"kind": "thinking", "id": "r1", "status": "end"}
            yield "token", {"text": "最终答复"}

        items = []
        async with asyncio.timeout(3), aclosing(stream_with_activity(run, summarize)) as events:
            async for name, data in events:
                items.append((name, data))
                if name == "progress_text":
                    delivered.set()
        assert [n for n, _ in items] == ["activity", "progress_text", "activity", "token"]
        assert items[1][1]["text"] == "核对两份文档的范围"
        assert cancelled.is_set()
        assert fragment not in str(items)

    asyncio.run(check())


def test_live_note_reuses_its_slot_and_later_round_receives_its_latest_text():
    from agent.activity import NoteEdit, capture_reasoning

    async def check():
        acknowledgments = [asyncio.Event() for _ in range(3)]
        updates = ["核对日期", "核对两份文档的发布日期", "比较两处定义"]
        contexts = []

        async def summarize(fragment, shown):
            i = len(contexts)
            contexts.append(shown)
            return NoteEdit(updates[i], 0 if i == 1 else None)

        async def run():
            for i, phase in enumerate(["r1", "r1", "r2"]):
                capture_reasoning(str(i) * 70)
                if i != 1:
                    yield "activity", {"kind": "thinking", "id": phase, "status": "start"}
                await acknowledgments[i].wait()
                if i != 0:
                    yield "activity", {"kind": "thinking", "id": phase, "status": "end"}

        ids = []
        async with asyncio.timeout(3), aclosing(stream_with_activity(run, summarize)) as events:
            async for name, data in events:
                if name == "progress_text":
                    acknowledgments[len(ids)].set()
                    ids.append(data["id"])
        assert ids == ["r1-1", "r1-1", "r2-1"]
        assert contexts == [(), (updates[0],), (updates[1],)]

    asyncio.run(check())


def test_fast_reply_gives_inflight_first_note_time_to_arrive():
    from agent.activity import NoteEdit, capture_reasoning

    async def check():
        started = asyncio.Event()
        closing_thinking = asyncio.Event()

        async def summarize(fragment, shown):
            assert len(fragment) == 40
            assert not shown
            started.set()
            await closing_thinking.wait()
            return NoteEdit("核对定义")

        async def run():
            capture_reasoning("abcd" * 10)
            yield "activity", {"kind": "thinking", "id": "r1", "status": "start"}
            await started.wait()
            closing_thinking.set()
            yield "activity", {"kind": "thinking", "id": "r1", "status": "end"}
            yield "token", {"text": "定义见第二节"}

        async with asyncio.timeout(2), aclosing(stream_with_activity(run, summarize)) as events:
            items = [name async for name, _ in events]
        assert items == ["activity", "progress_text", "activity", "token"]

    asyncio.run(check())
