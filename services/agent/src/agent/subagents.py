"""描述各模式可以委派的专职步骤。

本文件只生成规格。父图由组装模块创建，这里不建图，也不打开会话。
"""

from __future__ import annotations

from collections.abc import Sequence
from contextvars import ContextVar
from typing import Literal

from deepagents import FilesystemPermission
from deepagents.middleware.filesystem import FilesystemMiddleware
from langchain.agents.middleware import (
    ModelCallLimitMiddleware,
    ToolCallLimitMiddleware,
    ToolCallRequest,
    wrap_tool_call,
)
from langchain.agents.middleware.model_call_limit import ModelCallLimitExceededError
from langchain.agents.middleware.tool_call_limit import ToolCallLimitExceededError
from langchain.agents.structured_output import ToolStrategy
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import ToolMessage
from langchain_core.tools import BaseTool
from pydantic import BaseModel, ConfigDict, Field

from .backend import backend, deny_memory_write, deny_skill_access
from .tool_adapter import tool_evidence_source

# 一个子代理达到限额后停止查询，父图仍可使用已取得的证据。
MAXIMUM_SUBAGENT_MODEL_CALLS = 6
# *   一个子代理最多调用工具的次数，读技能文件也计入。
MAXIMUM_SUBAGENT_TOOL_CALLS = 8

# *   每个专职步骤共用的输出要求。{skill} 会替换成该步骤要阅读的技能名。
SUBAGENT_OUTPUT_INSTRUCTIONS = """你负责一项资料收集。只阅读技能 {skill}，并使用已注册的只读工具。
输入任务之外没有对话历史，对象、范围和问题都写在任务里。
用结构化结果返回状态和正文。正文用中文写证据摘要，每条事实附上工具返回的八位引用编号，写成 [1](#a1b2c3d4) 这样的形式。
查不到或工具失败时说明缺哪一项。
"""


# ------------------------------ 返回给父图的结果 ------------------------------ #
class SubagentReport(BaseModel):
    """子代理交还给父图的结构化摘要。父图看不到子步骤内部的工具消息。"""

    #!   拒绝未声明的字段，避免模型多写的内容被当成正式结果。
    model_config = ConfigDict(extra="forbid")
    # *   这轮证据收集的完成程度：完成、部分完成、需要确认对象、失败。
    status: Literal["success", "partial", "needs_clarification", "failed"] = Field(
        description="完成、只拿到部分证据、需要确认对象、失败"
    )
    # *   给父图转写的中文摘要，里面要带八位引用编号。
    text: str = Field(min_length=1, description="中文证据摘要，包含八位引用编号")


# 同一轮可以并行委派。每个 task 的调用上下文只收集该子代理的工具结果，键为引用编号。
_task_evidence: ContextVar[dict[str, str] | None] = ContextVar("task_evidence", default=None)


@wrap_tool_call
async def capture_subagent_evidence(request: ToolCallRequest, handler):
    result = await handler(request)
    collected = _task_evidence.get()
    if collected is not None and isinstance(result, ToolMessage):
        source = tool_evidence_source(result, request.tool_call)
        if source is not None:
            collected[source["ref_id"]] = result.text
    return result


@wrap_tool_call
async def preserve_task_evidence(request: ToolCallRequest, handler):
    """子代理达到调用上限时，把已经查到的证据交还父图。"""
    if request.tool_call["name"] != "task":
        return await handler(request)

    collected: dict[str, str] = {}
    token = _task_evidence.set(collected)
    try:
        return await handler(request)
    except (ModelCallLimitExceededError, ToolCallLimitExceededError):
        text = "子任务达到调用上限，证据尚未查全。"
        if collected:
            text = "\n".join([text, *collected.values()])
        report = SubagentReport(status="partial" if collected else "failed", text=text)
        return ToolMessage(
            content=report.model_dump_json(),
            name="task",
            tool_call_id=request.tool_call["id"],
        )
    finally:
        _task_evidence.reset(token)


# ------------------------------ 组装前的配置 ------------------------------ #
class SubagentDefinition:
    """一条专职步骤在变成库要求的字典之前的配置。"""

    def __init__(
        self, name: str, description: str, skill: str, tools: frozenset[str], modes: frozenset[str]
    ):
        self.name = name  # *   父图委派该步骤时使用的调用名
        self.description = description  # *   父模型据此决定要不要把任务交过来
        self.skill = skill  # *   该步骤要阅读的技能名
        self.tools = tools  # *   允许使用的 MCP 工具名称
        self.modes = modes  # *   哪些工作台模式会挂上这一步


# *   全部专职步骤。需要委派时在这里登记，父图会据此出现 task 工具。
SUBAGENT_DEFINITIONS: tuple[SubagentDefinition, ...] = ()
# *   每个模式的技能目录，父图和专职步骤共用。
SKILL_ROOTS = {"default": "/skills/Default/", "qa": "/skills/QA/"}


def _permissions(root: str) -> list[FilesystemPermission]:
    """允许读取该模式的技能，并拒绝改写技能和记忆。"""
    # *   规则按书写顺序匹配，所以允许阅读放在全量拒绝之前。
    return [
        FilesystemPermission(paths=[f"{root}**"], operations=["read"]),
        deny_skill_access,
        deny_memory_write,
    ]


def build_subagents(
    mode: str, data_tools: Sequence[BaseTool], *, model: BaseChatModel
) -> list[dict]:
    """把当前模式需要的专职步骤变成库可以接收的规格列表。

    data_tools 是本轮已经发现的 MCP 工具。某个名称不在其中时，该步骤仍会创建，只是少这一个工具。
    没有登记专职步骤的模式返回空列表，父图因此不会出现任务调用。
    """
    tools_by_name = {tool.name: tool for tool in data_tools}
    root = SKILL_ROOTS[mode]
    definitions = []
    for definition in SUBAGENT_DEFINITIONS:
        if mode not in definition.modes:
            continue
        definitions.append(
            {
                "name": definition.name,
                "description": definition.description,
                "system_prompt": SUBAGENT_OUTPUT_INSTRUCTIONS.format(skill=definition.skill),
                "model": model,
                "tools": [
                    tools_by_name[name]
                    for name in sorted(definition.tools)
                    if name in tools_by_name
                ],
                "skills": [root],
                "permissions": _permissions(root),
                "response_format": ToolStrategy(SubagentReport),
                "middleware": [
                    FilesystemMiddleware(backend=backend, tools=["read_file"]),
                    capture_subagent_evidence,
                    ModelCallLimitMiddleware(
                        run_limit=MAXIMUM_SUBAGENT_MODEL_CALLS, exit_behavior="error"
                    ),
                    ToolCallLimitMiddleware(
                        run_limit=MAXIMUM_SUBAGENT_TOOL_CALLS, exit_behavior="error"
                    ),
                ],
            }
        )
    return definitions
