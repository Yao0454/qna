"""把已经确定的工作台模式组装成一张父图。

本文件只做选择：模型、提示词、父图工具和专职子代理。连接 MCP 服务、打开数据库都由运行入口完成。
"""

from __future__ import annotations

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
from .subagents import SKILL_ROOTS, build_subagents

# ------------------------------ 模式与提示词 ------------------------------ #
PROMPT_DIR = AGENT_DIR / "prompt"
# *   工作台的两种模式。日常交流和直接查询写作 default，知识库问答写作 qa。
MODES = {"default", "qa"}
# *   按文件名读入的角色提示词。
PROMPTS_BY_ROLE = {
    path.stem.lower(): path.read_text(encoding="utf-8").strip()
    for path in PROMPT_DIR.glob("*.md")
    if path.is_file()
}
# ------------------------------ 父图工具 ------------------------------ #
# *   每个模式允许父图直接调用的 MCP 工具名，None 表示全部开放。
# *   只想交给专职子代理的工具，在这里改成白名单并把它排除。
PARENT_DATA_TOOLS: dict[str, set[str] | None] = {"default": None, "qa": None}
# *   登记了专职步骤时追加给父模型的委派说明。
DELEGATION_GUIDANCE = (
    "## 专职步骤\n\n"
    "可以用 task 把资料收集交给专职步骤。它们看不到对话历史，任务中写明对象、范围和问题。"
    "你看不到子步骤内部的工具消息。"
    "最终答复沿用它们返回正文里的八位引用编号，写成 [1](#a1b2c3d4) 这样的形式。"
)

# *   两种模式共用的表达要求。父模型按这些句子撰写给用户的正文。
USER_FACING_GUIDANCE = """## 面向用户的表达

- 先给能从当前依据支持的结论，随后用简短中文说明依据。单项查询可以简短；对比和归纳默认详细。用户明确要短答时遵从。解释必要的专业术语，不要求读者懂软件开发。
- 直接回答当前问题。除非用户明确请求选项，不要在结尾附上“下一步可选分析”，也不要把未执行的检查写成函数调用清单。
- 只呈现用户关心的内容。不要在最终答复中出现函数或工具名称、接口名称、工具服务名称、技能、内部资源地址、字段键名或实现细节。用户询问代码或技术资料本身时除外。
- 每条来自查询结果的事实，句末都要加引用标记，写成 `[序号](#编号)`。编号照抄该工具结果中 `source.ref_id` 的八位字符，同一结果重复引用时序号不变。例如结果里 `ref_id` 为 `3fa9c01b` 时写：报销须在 30 天内提交（《财务制度.pdf》第 5 页）[1](#3fa9c01b)。例子里的编号和内容不能用于实际回答。
- 以前各轮的查询结果不会保留。本轮回答涉及知识库内容时，先重新查询再回答。只改写或缩短上一条回答时不用查询。
- 区分资料原文、由资料推出的结论和一般常识，不要把推断写成原文。
- 依据不足时，用简短句子说明还缺哪一项。用“可能”只描述有依据支持的推测。"""


# ------------------------------ 组装 ------------------------------ #
def normalize_mode(mode: str) -> str:
    """把调用方传入的模式收成合法取值之一。

    空字符串、空白和无法识别的文字都变成默认模式。大小写会先被忽略。
    """
    chosen = (mode or "default").strip().lower()
    return chosen if chosen in MODES else "default"


def parent_model(mode: str) -> BaseChatModel:
    """按模式选择父模型。问答可以单独配置模型，默认模式用基座。"""
    #!   这里假定 mode 已经是合法取值。调用前先经过 normalize_mode。
    if mode == "qa":
        return models.get_local_model(models.specialist_model_id())
    return models.local_model


def disable_general_purpose(model: BaseChatModel) -> None:
    """关掉库按模型名自动加入的通用子代理。

    那个子代理会继承父图的全部工具。关掉之后，父图的任务调用里只剩下本模式声明的专职步骤。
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
    mode: str,
    *,
    data_tools: Sequence[BaseTool] = (),
    checkpointer: BaseCheckpointSaver | None = None,
    store: BaseStore | None = None,
    preferences: str = "",
) -> CompiledStateGraph:
    """组装一张父图并返回，不打开外部连接。

    data_tools 是已经连上的 MCP 工具。checkpointer 和 store 原样交给图，用来保存会话和偏好。
    preferences 是已经读出的用户偏好文本，空字符串表示没有偏好。
    专职步骤来自 subagents.SUBAGENT_DEFINITIONS，没有登记时不挂子代理。
    """
    # *   1. 收成合法模式，并按它选出父模型。
    active = normalize_mode(mode)
    selected = parent_model(active)
    subagents = build_subagents(active, data_tools, model=selected)
    sections = [PROMPTS_BY_ROLE[active], USER_FACING_GUIDANCE]
    if subagents:
        sections.append(DELEGATION_GUIDANCE)
    if preferences:
        sections.append(f"## 本地用户的默认回复偏好\n\n{preferences}")
    # *   2. 只留下该模式允许父图直接调用的工具。
    allowed = PARENT_DATA_TOOLS[active]
    tools = [tool for tool in data_tools if allowed is None or tool.name in allowed]
    tools_from_mcp = bool(tools)
    #!   没有偏好库时不提供“记住偏好”，避免模型写出无法保存的调用。
    if store is not None:
        tools.append(remember_preference)
    #!   技能加载器只扫描来源目录下的子目录，所以父图指向整个模式目录。
    skills = [SKILL_ROOTS[active]]
    allow_skill_read = FilesystemPermission(
        paths=[f"{path}**" for path in skills], operations=["read"]
    )
    # *   3. 关掉通用子代理，再把专职步骤和父图一次交给建图函数。
    disable_general_purpose(selected)
    return create_deep_agent(
        model=selected,
        backend=backend,
        system_prompt="\n\n".join(sections),
        skills=skills,
        tools=tools,
        subagents=subagents,
        checkpointer=checkpointer,
        store=store,
        memory=memory,
        #!   没有连上资料工具时不能强制调用，否则只剩读取技能可选。
        middleware=[*middleware, LookupFirstMiddleware()]
        if active == "qa" and tools_from_mcp
        else middleware,
        permissions=[allow_skill_read, deny_skill_access, deny_memory_write],
        name=f"qna-{active}",
    )
