"""把模型、提示词、工具和专职子代理组装成一张父图。

本文件只做选择：模型、提示词、父图工具和专职子代理。连接 MCP 服务、打开数据库都由运行入口完成。
"""

from __future__ import annotations

import os
from collections.abc import Sequence

from deepagents import FilesystemPermission, create_deep_agent
from deepagents.profiles.harness.harness_profiles import (
    GeneralPurposeSubagentProfile,
    HarnessProfile,
    register_harness_profile,
)
from langchain_core.language_models import BaseChatModel
from langchain_core.tools import BaseTool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph.state import CompiledStateGraph
from langgraph.store.base import BaseStore

from . import model as models
from .backend import AGENT_DIR, backend, deny_memory_write, deny_skill_access
from .memory import memory, remember_preference
from .middleware import LookupFirstMiddleware, middleware
from .scope import create_reply_tool
from .subagents import SKILL_ROOT, build_subagents
from .voice import SERVICE_CENTER, CompleteAnswerMiddleware, VoiceMiddleware

# *   提示词里的学校名称，没有配置时用“学校”代替。
SCHOOL = os.environ.get("QNA_SCHOOL_NAME", "").strip() or "学校"
PROMPT = (
    (AGENT_DIR / "prompt" / "assistant.md")
    .read_text(encoding="utf-8")
    .strip()
    .replace("{school}", SCHOOL)
    .replace("{service_center}", SERVICE_CENTER)
)
# *   允许父图直接调用的 MCP 工具名，None 表示全部开放。
# *   只想交给专职子代理的工具，在这里改成白名单并把它排除。
PARENT_DATA_TOOLS: set[str] | None = None
# *   登记了专职步骤时追加给父模型的委派说明。
DELEGATION_GUIDANCE = (
    "## 专职步骤\n\n"
    "可以用 task 把资料收集交给专职步骤。它们看不到对话历史，任务中写明对象、范围和问题。"
    "你看不到子步骤内部的工具消息。"
    "最终答复沿用它们返回正文里的八位引用编号，写成 [1](#a1b2c3d4) 这样的形式。"
)


# ------------------------------ 组装 ------------------------------ #
def parent_model() -> BaseChatModel:
    return models.local_model


def disable_general_purpose(model: BaseChatModel) -> None:
    """关掉库按模型名自动加入的通用子代理。

    那个子代理会继承父图的全部工具。关掉之后，父图的任务调用里只剩下登记的专职步骤。
    认不出模型供应方或模型名时无法登记，通用子代理仍会留下。
    """
    from deepagents._models import get_model_identifier, get_model_provider

    identifier = get_model_identifier(model)
    provider = get_model_provider(model)
    #!   测试里的假模型常常没有这两项，此时跳过登记。
    if not provider or not identifier:
        return
    register_harness_profile(
        f"{provider}:{identifier}",
        HarnessProfile(general_purpose_subagent=GeneralPurposeSubagentProfile(enabled=False)),
    )


def create_workbench_agent(
    *,
    data_tools: Sequence[BaseTool] = (),
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
    preferences: str = "",
    voice: bool = False,
) -> CompiledStateGraph:
    """组装一张父图并返回，不打开外部连接。

    data_tools 是已经连上的 MCP 工具。checkpointer 和 store 原样交给图，用来保存会话和偏好。
    preferences 是已经读出的用户偏好文本，空字符串表示没有偏好。
    voice 表示语音对话，回答要短，便于朗读。
    专职步骤来自 subagents.SUBAGENT_DEFINITIONS，没有登记时不挂子代理。
    """
    selected = parent_model()
    subagents = build_subagents(data_tools, model=selected)
    sections = [PROMPT]
    if subagents:
        sections.append(DELEGATION_GUIDANCE)
    if preferences:
        sections.append(f"## 本地用户的默认回复偏好\n\n{preferences}")
    tools = [
        tool for tool in data_tools if PARENT_DATA_TOOLS is None or tool.name in PARENT_DATA_TOOLS
    ]
    guards = list(middleware)
    #!   没有连上资料工具时不能强制第一步调用工具，否则没有资料可查。
    if tools:
        tools.append(create_reply_tool(data_tools))
        guards.append(LookupFirstMiddleware())
    guards.append(VoiceMiddleware() if voice else CompleteAnswerMiddleware())
    #!   没有偏好库时不提供“记住偏好”，避免模型写出无法保存的调用。
    if store is not None:
        tools.append(remember_preference)
    allow_skill_read = FilesystemPermission(paths=[f"{SKILL_ROOT}**"], operations=["read"])
    disable_general_purpose(selected)
    return create_deep_agent(
        model=selected,
        backend=backend,
        system_prompt="\n\n".join(sections),
        skills=[SKILL_ROOT],
        tools=tools,
        subagents=subagents,
        checkpointer=checkpointer,
        store=store,
        memory=memory,
        middleware=guards,
        permissions=[allow_skill_read, deny_skill_access, deny_memory_write],
        name="qna",
    )
