import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager

from agent import server
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage


def test_assistant_passes_history_to_the_graph_and_streams(monkeypatch):
    history = [
        {"role": "user", "content": "查这份文档"},
        {"role": "assistant", "content": "已查到记录"},
    ]
    question = {"role": "user", "content": "它的范围呢？"}
    received = []

    @asynccontextmanager
    async def connect(*, thread_id, persist_history, voice):
        assert thread_id is None and not persist_history and not voice
        yield object()

    async def events(graph, messages, *, parent_checkpoint_id):
        assert parent_checkpoint_id is None
        received.extend(messages)
        yield "token", {"text": "查询中"}
        yield "error", {"code": "NO_FINAL_ANSWER", "message": "未完成"}

    monkeypatch.setattr(server, "open_agent", connect)
    monkeypatch.setattr(server, "graph_events", events)
    with TestClient(server.app) as client:
        response = client.post("/api/assistant", json={"messages": [*history, question]})
    assert response.headers["content-type"].startswith("text/event-stream")
    frames = [frame.splitlines() for frame in response.text.strip().split("\n\n")]
    assert [frame[0] for frame in frames] == [
        "event: message_start",
        "event: token",
        "event: error",
    ]
    assert len({json.loads(frame[1][6:])["trace_id"] for frame in frames}) == 1
    assert received == [*history, question]


def test_invalid_history_is_rejected_before_mcp():
    with TestClient(server.app) as client:
        for role in ("system", "assistant"):
            response = client.post(
                "/api/assistant", json={"messages": [{"role": role, "content": "x"}]}
            )
            assert response.status_code == 422


def test_workbench_resumes_the_selected_sqlite_checkpoint(tmp_path, monkeypatch):
    import agent.main as agent_main

    recorded = []

    class RecordingModel(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self.bind(tools=tools, **kwargs)

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            recorded.append([message.text for message in messages if message.type == "human"])
            return super()._generate(messages, stop, run_manager, **kwargs)

    @asynccontextmanager
    async def idle_mcp():
        yield object()

    async def no_tools(session):
        return []

    model = RecordingModel(
        responses=[
            AIMessage(content="首次"),
            AIMessage(content="停止的回答"),
            AIMessage(content="没有收到的回答"),
            AIMessage(content="重试成功"),
            AIMessage(content=""),
            AIMessage(content="独立会话"),
            AIMessage(content="旧客户端"),
        ]
    )
    monkeypatch.setattr(agent_main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_main, "open_mcp_sessions", idle_mcp)
    monkeypatch.setattr(agent_main, "load_tools", no_tools)
    monkeypatch.setattr("agent.assemble.parent_model", lambda: model)
    thread_id = "a" * 32

    def send(client, messages, **metadata):
        response = client.post(
            "/api/assistant",
            json={
                "messages": [
                    {"role": "user" if i % 2 == 0 else "assistant", "content": text}
                    for i, text in enumerate(messages)
                ],
                **metadata,
            },
        )
        assert response.status_code == 200, response.text
        return [
            (lines[0][7:], json.loads(lines[1][6:]))
            for frame in response.text.strip().split("\n\n")
            if (lines := frame.splitlines())
        ][-1]

    with TestClient(server.app) as client:
        event, payload = send(client, ["旧问题", "旧回答", "查这份文档"], thread_id=thread_id)
        assert event == "done"
        parent_checkpoint = payload["checkpoint_id"]

    async def stop_before_done():
        response = await server.assistant(
            server.AssistantRequest(
                thread_id=thread_id,
                checkpoint_id=parent_checkpoint,
                messages=[{"role": "user", "content": "中途停止"}],
            )
        )
        events = response.body_iterator
        assert (await anext(events)).startswith("event: message_start\n")
        try:
            first = await anext(events)
            while first.startswith("event: activity\n"):
                first = await anext(events)
            assert first.startswith("event: token\n")
        finally:
            await events.aclose()

    asyncio.run(stop_before_done())

    # New client and newly opened SQLite connection have no in-memory graph state.
    with TestClient(server.app) as client:
        event, abandoned = send(
            client, ["未收到的后续"], thread_id=thread_id, checkpoint_id=parent_checkpoint
        )
        assert event == "done"
        event, retried = send(
            client,
            ["重试后的提问"],
            thread_id=thread_id,
            checkpoint_id=parent_checkpoint,
        )
        assert event == "done" and retried["checkpoint_id"] != abandoned["checkpoint_id"]
        event, payload = send(
            client,
            ["另一会话不应读取这段历史"],
            thread_id="b" * 32,
            checkpoint_id=retried["checkpoint_id"],
        )
        assert event == "error" and payload["code"] == "SESSION_STATE_MISSING"
        event, payload = send(client, ["失败的首轮"], thread_id="b" * 32)
        assert event == "error" and payload["code"] == "NO_FINAL_ANSWER"
        assert send(client, ["独立会话"], thread_id="b" * 32)[0] == "done"
        event, payload = send(client, ["旧客户端"])
        assert event == "done" and "checkpoint_id" not in payload

    assert recorded == [
        ["旧问题", "查这份文档"],
        ["旧问题", "查这份文档", "中途停止"],
        ["旧问题", "查这份文档", "未收到的后续"],
        ["旧问题", "查这份文档", "重试后的提问"],
        ["失败的首轮"],
        ["独立会话"],
        ["旧客户端"],
    ]
    with sqlite3.connect(tmp_path / "checkpoints.sqlite3") as db:
        assert db.execute("SELECT COUNT(DISTINCT thread_id) FROM checkpoints").fetchone() == (2,)
