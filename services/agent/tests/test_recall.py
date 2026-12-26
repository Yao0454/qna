"""用户询问对话本身时，模型拿到标明说话人的记录。"""

from agent import main as agent_main
from agent import server
from agent.scope import conversation_record, create_reply_tool
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from langchain_core.tools import StructuredTool
from test_persistence import idle_mcp_session
from test_safety import THREAD, ask

LOOKUP = {"name": "search", "args": {}, "id": "1", "type": "tool_call"}


def test_record_names_the_speaker_and_leaves_out_tool_results():
    messages = [
        HumanMessage("补卡多少钱"),
        AIMessage("", tool_calls=[LOOKUP]),
        ToolMessage("检索原文", tool_call_id="1"),
        AIMessage("\n\n工本费 20 元 [1](#aaaa1111)[bbbb2222]。"),
        HumanMessage("我上一句话是什么"),
    ]
    record = conversation_record(messages)
    assert record.splitlines()[1:] == ["用户：补卡多少钱", "你：工本费 20 元。"]
    assert "第一句话" in conversation_record(messages[-1:])


def test_record_is_limited_to_recent_turns():
    messages = [m for n in range(9) for m in (HumanMessage(f"问{n}"), AIMessage("答" * 999))]
    lines = conversation_record([*messages, HumanMessage("我问过什么")]).splitlines()[1:]
    assert lines[0] == "用户：问3" and len(lines) == 12
    assert len(lines[1]) < 320


def test_only_the_reason_is_shown_to_the_model():
    assert set(create_reply_tool([]).tool_call_schema.model_json_schema()["properties"]) == {
        "reason"
    }


def test_the_running_agent_receives_the_record(monkeypatch, tmp_path):
    seen = []

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            seen.append(messages[-1].text)
            return super()._generate(messages, *args, **kwargs)

    recall = {"name": "reply_without_lookup", "args": {"reason": "recall"}, "id": "r"}
    model = Model(
        responses=[
            AIMessage("你好呀"),
            AIMessage("", tool_calls=[{**recall, "type": "tool_call"}]),
            AIMessage("你说的是“你好”"),
        ]
    )

    async def load_tools(sessions):
        return [StructuredTool.from_function(lambda: "", name="search", description="检索")]

    monkeypatch.setattr("agent.assemble.parent_model", lambda: model)
    monkeypatch.setattr(agent_main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_main, "open_mcp_sessions", idle_mcp_session)
    monkeypatch.setattr(agent_main, "load_tools", load_tools)
    client = TestClient(server.app)
    first = ask(client, "你好", thread_id=THREAD)[-1][1]["checkpoint_id"]
    events = ask(client, "我刚才说了什么？", thread_id=THREAD, checkpoint_id=first)
    assert events[-1][0] == "done"
    assert seen[-1].endswith("用户：你好\n你：你好呀")
