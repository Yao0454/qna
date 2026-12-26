import asyncio
from contextlib import asynccontextmanager

import agent.main as agent_main
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage
from pydantic import Field


class RecordingModel(FakeMessagesListChatModel):
    system_prompts: list[str] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        return self.bind(tools=tools, **kwargs)

    def _generate(self, messages, stop=None, run_manager=None, **kwargs):
        self.system_prompts.append(messages[0].text)
        return super()._generate(messages, stop, run_manager, **kwargs)


@asynccontextmanager
async def idle_mcp_session():
    yield object()


async def no_mcp_tools(session):
    return []


def save_preference(value, call_id):
    return AIMessage(
        content="",
        tool_calls=[
            {
                "name": "remember_preference",
                "args": {"preference": "detail", "value": value},
                "id": call_id,
            }
        ],
    )


def test_resume_conversation_and_save_only_long_term_preferences(tmp_path, monkeypatch):
    model = RecordingModel(
        responses=[
            save_preference("brief", "save-first"),
            AIMessage(content="已保存。"),
            save_preference("detailed", "temporary"),
            AIMessage(content="这轮详细回答。"),
            AIMessage(content="你好。"),
            save_preference("detailed", "update"),
            AIMessage(content="已更新。"),
            AIMessage(content="欢迎回来。"),
        ]
    )
    monkeypatch.setattr(agent_main, "DATA_DIR", tmp_path)
    monkeypatch.setattr("agent.assemble.parent_model", lambda mode: model)
    monkeypatch.setattr(agent_main, "open_mcp_sessions", idle_mcp_session)
    monkeypatch.setattr(agent_main, "load_tools", no_mcp_tools)

    async def exercise():
        async with agent_main.open_agent_for_user("QA", thread_id="chat-1") as agent:
            result = await agent.ainvoke({"messages": [HumanMessage(content="以后回答简短一点")]})
            [saved] = [msg for msg in result["messages"] if isinstance(msg, ToolMessage)]
            assert "已保存长期偏好" in saved.text
            assert "# 固定规则" in model.system_prompts[0]

        async with agent_main.open_agent_for_user("qa", thread_id="chat-1") as agent:
            result = await agent.ainvoke({"messages": [HumanMessage(content="这次详细一点")]})
            user_messages = [
                msg.text for msg in result["messages"] if isinstance(msg, HumanMessage)
            ]
            assert user_messages == ["以后回答简短一点", "这次详细一点"]
            assert "- 简短回答" in model.system_prompts[2]
            blocked = next(
                msg for msg in reversed(result["messages"]) if isinstance(msg, ToolMessage)
            )
            assert "未授权保存" in blocked.text

        async with agent_main.open_agent_for_user("default", thread_id="chat-1") as agent:
            result = await agent.ainvoke({"messages": [HumanMessage(content="你好")]})
            assert len(result["messages"]) == 2
            assert "- 简短回答" in model.system_prompts[-1]
            await agent.ainvoke({"messages": [HumanMessage(content="以后默认回答详细一点")]})

        async with agent_main.open_agent_for_user("qa", thread_id="chat-2") as agent:
            result = await agent.ainvoke({"messages": [HumanMessage(content="你好")]})
            assert len(result["messages"]) == 2
            assert "- 详细回答" in model.system_prompts[-1]
            assert "- 简短回答" not in model.system_prompts[-1]

    asyncio.run(exercise())
    assert (tmp_path / "checkpoints.sqlite3").is_file()
    assert (tmp_path / "store.sqlite3").is_file()
