"""语音要求只给模型看，安全分类和会话历史里只有用户说的话。"""

from agent import main as agent_main
from agent import server
from agent.voice import VOICE_INSTRUCTION, VOICE_MARK, spoken_question
from fastapi.testclient import TestClient
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from test_persistence import idle_mcp_session, no_mcp_tools
from test_safety import THREAD, ask


def test_client_suffix_is_removed():
    assert spoken_question(f"补卡多少钱\n\n{VOICE_MARK}要短") == "补卡多少钱"
    assert spoken_question("补卡多少钱") == "补卡多少钱"


def test_voice_instruction_never_reaches_later_turns(monkeypatch, tmp_path):
    seen, classified = [], []

    class Model(FakeMessagesListChatModel):
        def bind_tools(self, tools, **kwargs):
            return self

        def _generate(self, messages, *args, **kwargs):
            seen.append([m.text for m in messages if m.type == "human"])
            return super()._generate(messages, *args, **kwargs)

    async def classify(text):
        classified.append(text)
        return "NORMAL"

    model = Model(responses=[AIMessage("20 元"), AIMessage("好")])
    monkeypatch.setattr("agent.assemble.parent_model", lambda: model)
    monkeypatch.setattr(agent_main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(agent_main, "open_mcp_sessions", idle_mcp_session)
    monkeypatch.setattr(agent_main, "load_tools", no_mcp_tools)
    monkeypatch.setattr(server, "classify", classify)
    client = TestClient(server.app)
    spoken = f"补卡多少钱\n\n{VOICE_MARK}客户端附加的要求"
    first = ask(client, spoken, thread_id=THREAD, mode="voice")
    assert seen[0] == [f"补卡多少钱\n\n{VOICE_MARK}{VOICE_INSTRUCTION}"]
    ask(client, "谢谢", thread_id=THREAD, checkpoint_id=first[-1][1]["checkpoint_id"])
    assert seen[1] == ["补卡多少钱", "谢谢"]
    assert classified == ["补卡多少钱", "谢谢"]
