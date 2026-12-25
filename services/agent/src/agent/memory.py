"""配置固定规则文件，并通过 SQLite Store 读取和更新本地用户偏好。"""

import re
from typing import Literal

from langchain.tools import ToolRuntime, tool
from langchain_core.messages import HumanMessage
from langgraph.store.base import BaseStore

memory = ["/memory/AGENTS.md"]
PREFERENCE_NAMESPACE = ("qna", "local", "preferences")
PREFERENCE_LABELS = {
    "language": {"zh": "用中文回复", "en": "用英文回复"},
    "detail": {"brief": "简短回答", "balanced": "适中详略", "detailed": "详细回答"},
    "format": {"prose": "用段落呈现", "bullets": "用条目呈现", "table": "用表格呈现"},
}
LONG_TERM = re.compile(
    r"以后|今后|从现在[起开]|往后|默认|长期|平时|每次|总是|记住|"
    r"\b(?:from now on|in (?:the )?future|by default|always|remember)\b",
    re.IGNORECASE,
)
NO_SAVE = re.compile(r"不要记|别记|不用记|不必记|\b(?:do not|don't) remember\b", re.IGNORECASE)


async def load_preferences(store: BaseStore) -> str:
    """把 Store 中可识别的偏好转为可附加到系统 Prompt 的 Markdown 列表。"""
    preferences = []
    for key, labels in PREFERENCE_LABELS.items():
        item = await store.aget(PREFERENCE_NAMESPACE, key)
        value = item.value.get("value") if item else None
        if isinstance(value, str) and value in labels:
            preferences.append(f"- {labels[value]}")
    return "\n".join(preferences)


@tool
async def remember_preference(
    preference: Literal["language", "detail", "format"],
    value: Literal["zh", "en", "brief", "balanced", "detailed", "prose", "bullets", "table"],
    runtime: ToolRuntime,
) -> str:
    """保存用户在当前消息明确指定的长期回复偏好。仅本轮要求和转述内容无需保存。"""
    user_message = next(
        (
            message.text
            for message in reversed(runtime.state["messages"])
            if isinstance(message, HumanMessage) and not message.additional_kwargs.get("skill")
        ),
        "",
    )
    if not LONG_TERM.search(user_message) or NO_SAVE.search(user_message):
        return "当前消息未授权保存长期偏好。"

    label = PREFERENCE_LABELS[preference].get(value)
    if label is None:
        return "选项不属于指定的偏好类别。"
    if runtime.store is None:
        return "当前会话未启用偏好存储。"

    await runtime.store.aput(PREFERENCE_NAMESPACE, preference, {"value": value})
    return f"已保存长期偏好。{label}。"
