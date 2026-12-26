"""Agent 中间件组件。新增能力通过 create_optional_middleware() 按需组装。"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from time import monotonic

import httpx
from deepagents import FilesystemMiddleware
from deepagents.middleware.summarization import (
    DEEPAGENTS_DEFAULT_SUMMARY_PROMPT,
    SummarizationMiddleware,
)
from langchain.agents.middleware import (
    AgentMiddleware,
    ModelCallLimitMiddleware,
    ModelRequest,
    ModelResponse,
    ModelRetryMiddleware,
    ToolCallLimitMiddleware,
    ToolCallRequest,
    ToolRetryMiddleware,
)
from langchain.agents.middleware.summarization import ContextSize, TriggerClause
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import BaseTool
from openai import APIConnectionError, APIStatusError

from .backend import backend
from .subagents import preserve_task_evidence
from .tool_adapter import evidence_rows, tool_envelope

log = logging.getLogger(__name__)
SUMMARY_INSTRUCTIONS = (
    "用中文保留用户目标、当前讨论的对象、尚未完成的任务和明确的回复偏好。"
    "准确保留必要的数值、单位、数据来源、ref_id 及工具报错，标明缺失的依据。"
    "保留不同对象之间的归属关系，仅总结已有事实。历史引用须回到原始工具结果核实。"
)
# *   引用标记有 [编号] 和 [序号](#编号) 两种写法。
CITATION_LINK = re.compile(r"\s*\[[^\]\n]*\]\(#[^)\s]*\)|\s*\[[0-9a-f]{8}\](?!\()")
REFERENCE = re.compile(r"(?<![0-9a-zA-Z])[0-9a-f]{8}(?![0-9a-zA-Z])")


def transient_error(error: Exception) -> bool:
    """只重试连接、超时和服务端临时错误。"""
    if isinstance(
        error,
        (
            TimeoutError,
            ConnectionError,
            httpx.TimeoutException,
            httpx.NetworkError,
            httpx.RemoteProtocolError,
            APIConnectionError,
        ),
    ):
        return True
    if isinstance(error, (httpx.HTTPStatusError, APIStatusError)):
        status = error.response.status_code
        return status in (408, 429) or status >= 500
    return False


class ExecutionLoggingMiddleware(AgentMiddleware):
    """使用标准 logging 记录耗时及异常类型，日志由应用配置输出位置。"""

    def __init__(self, logger: logging.Logger = log):
        self.logger = logger

    @contextmanager
    def record(self, kind: str, name: str) -> Iterator[None]:
        started = monotonic()
        self.logger.info("agent_call kind=%s name=%s status=start", kind, name)
        status = "end"
        try:
            yield
        except BaseException as error:
            status = type(error).__name__
            raise
        finally:
            self.logger.info(
                "agent_call kind=%s name=%s status=%s duration_ms=%d",
                kind,
                name,
                status,
                round((monotonic() - started) * 1000),
            )

    def wrap_model_call(self, request, handler):
        with self.record("model", type(request.model).__name__):
            return handler(request)

    async def awrap_model_call(self, request, handler):
        with self.record("model", type(request.model).__name__):
            return await handler(request)

    def wrap_tool_call(self, request, handler):
        with self.record("tool", request.tool_call["name"]):
            result = handler(request)
            self.record_tool_error(result)
            return result

    async def awrap_tool_call(self, request, handler):
        with self.record("tool", request.tool_call["name"]):
            result = await handler(request)
            self.record_tool_error(result)
            return result

    def record_tool_error(self, result):
        if isinstance(result, ToolMessage):
            error = tool_envelope(result).get("error")
            if result.status == "error" or error:
                self.logger.warning(
                    "agent_tool_error name=%s call_id=%s code=%s",
                    result.name,
                    result.tool_call_id,
                    error.get("code") if isinstance(error, dict) else "TOOL_ERROR",
                )


class _RetryableToolResult(Exception):
    def __init__(self, message: ToolMessage):
        super().__init__("MCP reported a retryable error")
        self.message = message


class MCPToolRetryMiddleware(ToolRetryMiddleware):
    """仅对调用方明确指定的只读工具重试，支持 MCP error.retryable 信封。"""

    def __init__(self, tools: Sequence[str], *, max_retries: int = 1, initial_delay: float = 0.5):
        super().__init__(
            tools=list(tools),
            max_retries=max_retries,
            initial_delay=initial_delay,
            max_delay=2,
            retry_on=lambda error: (
                isinstance(error, _RetryableToolResult) or transient_error(error)
            ),
            on_failure="error",
        )

    @staticmethod
    def check_result(result):
        if isinstance(result, ToolMessage):
            error = tool_envelope(result).get("error")
            if isinstance(error, dict) and error.get("retryable") is True:
                raise _RetryableToolResult(result)
        return result

    def wrap_tool_call(self, request, handler):
        def checked(call):
            return self.check_result(handler(call))

        try:
            return super().wrap_tool_call(request, checked)
        except _RetryableToolResult as error:
            return error.message

    async def awrap_tool_call(self, request, handler):
        async def checked(call):
            return self.check_result(await handler(call))

        try:
            return await super().awrap_tool_call(request, checked)
        except _RetryableToolResult as error:
            return error.message


class ToolResultCacheMiddleware(AgentMiddleware):
    """复用本轮已完成的只读查询，缓存跟随图状态，各会话互相隔离。"""

    def __init__(self, tools: Sequence[str]):
        self.read_only_tools = frozenset(tools)

    def cached_result(self, request: ToolCallRequest) -> ToolMessage | None:
        call = request.tool_call
        if call["name"] not in self.read_only_tools:
            return None
        messages = []
        for message in reversed(request.state["messages"]):
            if isinstance(message, HumanMessage):
                break
            messages.append(message)
        calls = {}
        for message in reversed(messages):
            if isinstance(message, AIMessage):
                calls.update((item["id"], item) for item in message.tool_calls)
            elif isinstance(message, ToolMessage):
                previous = calls.get(message.tool_call_id)
                envelope = tool_envelope(message)
                if (
                    previous is not None
                    and previous["name"] == call["name"]
                    and previous["args"] == call["args"]
                    and message.status == "success"
                    and "data" in envelope
                    and not envelope.get("error")
                ):
                    return message.model_copy(
                        update={"id": None, "tool_call_id": call["id"], "name": call["name"]},
                        deep=True,
                    )
        return None

    def wrap_tool_call(self, request, handler):
        cached = self.cached_result(request)
        return cached if cached is not None else handler(request)

    async def awrap_tool_call(self, request, handler):
        cached = self.cached_result(request)
        return cached if cached is not None else await handler(request)


class CurrentTurnEvidenceMiddleware(AgentMiddleware):
    """发给模型前隐去以前各轮的只读查询结果和引用编号，图状态保持不变。

    知识库可能已经更新，旧编号在本轮也没有对应的证据卡片，需要时由模型重新查询。
    会改变状态的工具结果保留，后续追问要用到其中的任务编号。
    """

    OMITTED = "以前的查询结果已省略。需要这些内容时重新查询。"

    def current_messages(self, request: ModelRequest) -> list:
        messages = list(request.messages)
        start = max((i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=0)
        read_only = {
            tool.name
            for tool in request.tools
            if isinstance(tool, BaseTool) and (tool.metadata or {}).get("readOnlyHint")
        }
        for index, message in enumerate(messages[:start]):
            if isinstance(message, ToolMessage) and message.name in read_only:
                messages[index] = message.model_copy(
                    update={"content": self.OMITTED, "artifact": None}
                )
            elif isinstance(message, AIMessage) and isinstance(message.content, str):
                messages[index] = message.model_copy(
                    update={"content": CITATION_LINK.sub("", message.content)}
                )
        return messages

    def wrap_model_call(self, request, handler):
        return handler(request.override(messages=self.current_messages(request)))

    async def awrap_model_call(self, request, handler):
        return await handler(request.override(messages=self.current_messages(request)))


class LookupFirstMiddleware(AgentMiddleware):
    """每轮的第一步必须调用工具：查询知识库，或用 reply_without_lookup 说明为什么不用查。"""

    def first_step(self, request: ModelRequest) -> ModelRequest:
        if request.tools and isinstance(request.messages[-1], HumanMessage):
            return request.override(tool_choice="any")
        return request

    def wrap_model_call(self, request, handler):
        return handler(self.first_step(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.first_step(request))


class CitationValidationError(ValueError):
    """引用修正次数耗尽，阻止未经验证的回答作为最终消息保存。"""


class CitationValidationMiddleware(AgentMiddleware):
    """核对引用来源，有限次要求模型修正。数值与业务结论需另行校验。"""

    def __init__(self, *, max_corrections: int = 1, require_citations: bool = True):
        if max_corrections < 0:
            raise ValueError("max_corrections 必须大于或等于 0")
        self.max_corrections = max_corrections
        self.require_citations = require_citations

    def valid_references(self, request: ModelRequest) -> set[str]:
        calls = {
            call["id"]: call
            for message in request.state["messages"]
            if isinstance(message, AIMessage)
            for call in message.tool_calls
        }
        refs = set()
        for message in request.messages:
            if not isinstance(message, ToolMessage) or message.status != "success":
                continue
            envelope = tool_envelope(message)
            source = envelope.get("source")
            call = calls.get(message.tool_call_id)
            if (
                call is not None
                and not envelope.get("error")
                and "data" in envelope
                and isinstance(source, dict)
                and source.get("tool") == call["name"]
                and isinstance(source.get("datasource"), str)
                and isinstance(source.get("ref_id"), str)
                and REFERENCE.fullmatch(source["ref_id"])
            ):
                found = evidence_rows(envelope["data"])
                rows = found[1] if found else [source]
                refs.update(row["ref_id"] for row in rows)
        return refs

    def correction(self, response: ModelResponse, refs: set[str]) -> str | None:
        answer = response.result[-1] if response.result else None
        if not isinstance(answer, AIMessage) or answer.tool_calls:
            return None
        used = set(REFERENCE.findall(answer.text))
        used.update(re.findall(r"\]\(#([^\s)]+)\)", answer.text))
        if not used - refs and (used or not refs or not self.require_citations):
            return None
        allowed = "、".join(sorted(refs)) or "当前没有可引用的工具结果"
        return (
            f"修正本次回答的来源引用。有效 ref_id 为 {allowed}。"
            "仅使用这些来源，写成 [序号](#ref_id)，保留缺失或查询失败的说明。"
        )

    def prepare_request(self, request: ModelRequest) -> ModelRequest:
        # 禁止校验前的文字通过 token 流提前展示。
        tags = [*(request.model.tags or []), "nostream"]
        model = request.model.model_copy(update={"disable_streaming": True, "tags": tags})
        return request.override(model=model)

    def repair_request(self, request: ModelRequest, instruction: str) -> ModelRequest:
        system = request.system_message
        content = system.content if system else ""
        if isinstance(content, str):
            content = f"{content}\n\n{instruction}"
        else:
            content = [*content, {"type": "text", "text": instruction}]
        updated = (
            system.model_copy(update={"content": content})
            if system
            else SystemMessage(content=content)
        )
        return request.override(system_message=updated)

    def wrap_model_call(self, request, handler):
        refs = self.valid_references(request)
        request = self.prepare_request(request)
        for _ in range(self.max_corrections + 1):
            response = handler(request)
            instruction = self.correction(response, refs)
            if instruction is None:
                return response
            request = self.repair_request(request, instruction)
        raise CitationValidationError("回答的引用未通过来源校验")

    async def awrap_model_call(self, request, handler):
        refs = self.valid_references(request)
        request = self.prepare_request(request)
        for _ in range(self.max_corrections + 1):
            response = await handler(request)
            instruction = self.correction(response, refs)
            if instruction is None:
                return response
            request = self.repair_request(request, instruction)
        raise CitationValidationError("回答的引用未通过来源校验")


def create_summary_middleware(
    model: BaseChatModel,
    *,
    trigger: ContextSize | TriggerClause | list[ContextSize | TriggerClause] = ("tokens", 6000),
    keep: ContextSize = ("messages", 8),
    instructions: str = SUMMARY_INSTRUCTIONS,
    history_backend=backend,
) -> SummarizationMiddleware:
    """配置摘要模型、压缩阈值、保留策略和历史存储，替换 Deep Agents 默认摘要。"""
    instructions = instructions.replace("{", "{{").replace("}", "}}")
    prompt = DEEPAGENTS_DEFAULT_SUMMARY_PROMPT.replace(
        "\n<messages>\n", f"\n{instructions}\n\n<messages>\n", 1
    )
    return SummarizationMiddleware(
        model=model, backend=history_backend, trigger=trigger, keep=keep, summary_prompt=prompt
    )


def create_optional_middleware(
    model: BaseChatModel, *, read_only_tools: Sequence[str]
) -> list[AgentMiddleware]:
    """返回待接入的组件列表，可按需增删、替换或单独构造。"""
    return [
        ExecutionLoggingMiddleware(),
        ModelCallLimitMiddleware(run_limit=10, exit_behavior="error"),
        CitationValidationMiddleware(),
        ModelRetryMiddleware(
            max_retries=1,
            initial_delay=0.5,
            max_delay=2,
            retry_on=transient_error,
            on_failure="error",
        ),
        ToolResultCacheMiddleware(read_only_tools),
        MCPToolRetryMiddleware(read_only_tools),
        create_summary_middleware(model),
    ]


middleware = [
    FilesystemMiddleware(backend=backend, tools=["read_file"]),
    preserve_task_evidence,
    CurrentTurnEvidenceMiddleware(),
    # *   超出次数的调用不执行，模型依据已有结果作答。模型调用上限防止它一直重试。
    ToolCallLimitMiddleware(run_limit=8, exit_behavior="continue"),
    ModelCallLimitMiddleware(run_limit=12, exit_behavior="error"),
]
