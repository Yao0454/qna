"""语音要求只给模型看，安全分类和会话历史里只有用户说的话。"""

from agent import main as agent_main
from agent import server
from agent.model import NO_THINKING
from agent.voice import (
    SEARCH_AGAIN,
    SERVICE_CENTER,
    TEXT_NOTE,
    VOICE_INSTRUCTION,
    VOICE_MARK,
    CompleteAnswerMiddleware,
    VoiceMiddleware,
    spoken_question,
    unseen_names,
)
from fastapi.testclient import TestClient
from langchain.agents.middleware import ModelRequest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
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


def test_complete_answer_note_follows_search_results_only():
    note = CompleteAnswerMiddleware().with_note
    asked = HumanMessage("卡丢了怎么办")

    def request(*messages):
        return ModelRequest(model=None, messages=list(messages))

    found = ToolMessage("原文", tool_call_id="1", name="search_knowledge")
    sent = note(request(asked, found))
    assert [m.text for m in sent.messages] == ["卡丢了怎么办", f"原文\n\n{TEXT_NOTE}{SEARCH_AGAIN}"]
    assert found.content == "原文"
    blocks = found.model_copy(update={"content": [{"type": "text", "text": "原文"}]})
    assert note(request(asked, blocks)).messages[-1].content[-1]["text"] == TEXT_NOTE + SEARCH_AGAIN

    # 补查只在本轮第一次检索后提醒，上一轮的检索不算。
    again = found.model_copy(update={"tool_call_id": "2"})
    assert note(request(asked, found, again)).messages[-1].text == f"原文\n\n{TEXT_NOTE}"
    later = note(request(asked, found, HumanMessage("在哪办"), again))
    assert later.messages[-1].text.endswith(SEARCH_AGAIN)

    chat = ToolMessage("提示", tool_call_id="1", name="reply_without_lookup")
    assert note(request(asked)).messages == [asked]
    replied = note(request(asked, chat))
    assert replied.messages == [asked, chat]
    assert replied.model_settings["extra_body"] == NO_THINKING


def test_names_missing_from_the_results_are_pointed_out():
    def found(text, ident="1"):
        result = '{"query": "WebVPN 地址", "passages": [{"text": "' + text + '"}]}'
        return ToolMessage(result, tool_call_id=ident, name="search_knowledge")

    def names(*messages):
        return unseen_names(ModelRequest(model=None, messages=list(messages)))

    asked = HumanMessage("怎么访问 WebVPN")
    # 结果里重复的查询词不算资料。
    assert "“WebVPN”" in names(asked, found("L2TP 客户端"))
    assert names(asked, found("登录 webvpn 后访问")) == ""
    assert names(asked, found("webvpn"), found("L2TP", "2")) == ""
    assert names(HumanMessage("补卡多少钱"), found("20 元")) == ""
    assert names(asked) == ""
    # 上一轮查到的不算本轮。
    assert "WebVPN" in names(asked, found("webvpn"), asked, found("L2TP", "2"))

    spoken = VoiceMiddleware().with_instruction(
        ModelRequest(model=None, messages=[asked, found("L2TP 客户端")])
    )
    assert "名称核对" in spoken.messages[-1].text


def test_service_center_reaches_every_prompt():
    from agent import assemble, tool_adapter

    prompt = next(v for v in vars(assemble).values() if isinstance(v, str) and "# 小塔" in v)
    texts = (prompt, TEXT_NOTE, VOICE_INSTRUCTION, tool_adapter.NOT_FOUND_HINT)
    for text in texts:
        assert SERVICE_CENTER in text
        assert "{" not in text
