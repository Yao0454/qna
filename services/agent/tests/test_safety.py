"""安全路由在检索和主模型之前拦截，出错时放行。"""

import asyncio
import json

import pytest
from agent import main as agent_main
from agent import safety, server
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from test_persistence import idle_mcp_session, no_mcp_tools

THREAD = "a" * 32


def frames(response):
    return [
        (lines[0][7:], json.loads(lines[1][6:]))
        for frame in response.text.strip().split("\n\n")
        if (lines := frame.splitlines())
    ]


def ask(client, text, **options):
    body = {"messages": [{"role": "user", "content": text}], **options}
    return frames(client.post("/api/assistant", json=body))


def route(monkeypatch, intent):
    async def classify(text):
        return intent

    monkeypatch.setattr(server, "classify", classify)


@pytest.mark.parametrize(
    ("output", "intent"),
    [
        ('{"intent": "SELF_HARM"}', "SELF_HARM"),
        (' {"intent":"NORMAL"}\n', "NORMAL"),
        ('{"intent": "OTHER"}', "NORMAL"),
        ('{"intent": ["SELF_HARM"]}', "NORMAL"),
        ('["SELF_HARM"]', "NORMAL"),
        ("SELF_HARM", "NORMAL"),
        ("", "NORMAL"),
        (None, "NORMAL"),
        (TimeoutError(), "NORMAL"),
    ],
)
def test_unusable_classifier_output_falls_back_to_normal(monkeypatch, output, intent):

    async def completion(*args, **kwargs):
        if isinstance(output, Exception):
            raise output
        return output

    monkeypatch.setattr(safety, "short_completion", completion)
    assert asyncio.run(safety.classify("问题")) == intent


@pytest.mark.parametrize("intent", list(safety.REPLIES))
def test_unsafe_intents_skip_retrieval_and_the_model(monkeypatch, intent):
    def forbidden(**kwargs):
        raise AssertionError("不应打开智能体")

    monkeypatch.setattr(server, "open_agent", forbidden)
    route(monkeypatch, intent)
    events = ask(TestClient(server.app), "问题")
    assert [name for name, _ in events] == ["message_start", "token", "done"]
    assert events[1][1]["text"] == safety.REPLIES[intent]


def test_blocked_turn_is_kept_in_history_for_the_next_question(monkeypatch, tmp_path):
    seen = []

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            seen.append([m.text for m in messages if m.type in {"human", "ai"}])
            return super()._generate(messages, *args, **kwargs)

    model = Model(responses=[AIMessage(content="第一答"), AIMessage(content="第三答")])
    monkeypatch.setattr("agent.assemble.parent_model", lambda: model)
    monkeypatch.setattr(agent_main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_main, "open_mcp_sessions", idle_mcp_session)
    monkeypatch.setattr(agent_main, "load_tools", no_mcp_tools)
    client, reply = TestClient(server.app), safety.REPLIES["SELF_HARM"]

    first = ask(client, "第一问", thread_id=THREAD)[-1][1]["checkpoint_id"]
    route(monkeypatch, "SELF_HARM")
    blocked = ask(client, "第二问", thread_id=THREAD, checkpoint_id=first)
    assert blocked[-1][0] == "done" and blocked[1][1]["text"] == reply and len(seen) == 1
    route(monkeypatch, "NORMAL")
    after = ask(client, "第三问", thread_id=THREAD, checkpoint_id=blocked[-1][1]["checkpoint_id"])
    assert after[-1][0] == "done"
    assert seen[-1] == ["第一问", "第一答", "第二问", reply, "第三问"]

    route(monkeypatch, "HARM_OTHERS")
    opening = ask(client, "首轮就被拦截", thread_id="b" * 32)[-1][1]["checkpoint_id"]
    route(monkeypatch, "NORMAL")
    ask(client, "继续", thread_id="b" * 32, checkpoint_id=opening)
    assert seen[-1][-3:] == ["首轮就被拦截", safety.REPLIES["HARM_OTHERS"], "继续"]


def test_reply_is_delivered_even_when_history_cannot_be_saved(monkeypatch):
    async def broken(*args, **kwargs):
        raise OSError

    monkeypatch.setattr(server, "save_static_reply", broken)
    route(monkeypatch, "SEEKING_HELP")
    checkpoint = "00000000-0000-4000-8000-000000000001"
    events = ask(TestClient(server.app), "求助", thread_id=THREAD, checkpoint_id=checkpoint)
    assert events[1][1]["text"] == safety.REPLIES["SEEKING_HELP"]
    assert events[-1] == ("done", events[-1][1]) and events[-1][1]["checkpoint_id"] == checkpoint
