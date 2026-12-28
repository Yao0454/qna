"""配置本地 vLLM 聊天模型，并为 vLLM 和 MCP 入口校验本地地址。"""

import json
import os
import re
from functools import cache
from urllib.parse import urlsplit

import httpx
from langchain_openai import ChatOpenAI

from .activity import NoteEdit, capture_reasoning

REPLY_MAX_TOKENS = 40_960
# *   每次检索后思考约 10 秒，回答质量没有提高，默认关闭，出字从十几秒降到几秒。
THINKING = os.environ.get("QNA_MODEL_THINKING", "").lower() in {"1", "true"}


def local_url(value: str) -> str:
    """返回通过校验的本地 HTTP 地址，供模型客户端和 MCP 客户端使用。"""
    url = urlsplit(value)
    if url.scheme != "http" or url.hostname != "127.0.0.1" or url.username is not None:
        raise ValueError("本地服务地址须使用 http://127.0.0.1:<端口>")
    return value


class RepeatedAnswerGuard:
    """识别模型在正文之后再次结束思考的情况，丢弃它随后重写的那一份正文。

    vLLM 只去掉思考结束标记，两份正文都会留在内容里。标记对应一个空片段，
    这里记下首次结束思考时的 token 编号，正文开始后再次遇到它就停止接收正文。
    """

    MAX_STREAMS = 64

    def __init__(self):
        self.streams: dict[str, dict] = {}

    def check(self, stream_id: str, choice: dict) -> None:
        delta = choice["delta"]
        state = self.streams.setdefault(
            stream_id, {"marker": None, "thought": False, "answered": False, "closed": False}
        )
        token_ids = choice.get("token_ids") or []
        if delta.get("reasoning") or delta.get("reasoning_content"):
            state["thought"] = True
        elif (delta.get("content") or "").strip():
            state["answered"] = True
        elif state["thought"] and len(token_ids) == 1 and not delta.get("tool_calls"):
            if state["marker"] is None and not state["answered"]:
                state["marker"] = token_ids[0]
            elif state["answered"] and token_ids[0] == state["marker"]:
                state["closed"] = True
        if state["closed"]:
            delta.pop("content", None)
        if choice.get("finish_reason"):
            del self.streams[stream_id]
        elif len(self.streams) > self.MAX_STREAMS:
            # *   中途取消的请求没有结束片段，从最早的开始清理。
            del self.streams[next(iter(self.streams))]


_answer_guard = RepeatedAnswerGuard()


class LocalChatModel(ChatOpenAI):
    """Convert vLLM reasoning deltas to presence signals at the model boundary."""

    def _get_request_payload(self, input_, *, stop=None, **kwargs):
        payload = super()._get_request_payload(input_, stop=stop, **kwargs)
        if not payload.get("extra_body", {}).get("chat_template_kwargs", {}).get("enable_thinking"):
            return payload
        if payload.get("stream"):
            payload["extra_body"] = {**payload["extra_body"], "return_token_ids": True}
        question = next(
            (m.get("content") for m in reversed(payload["messages"]) if m["role"] == "user"), None
        )
        # Reserve the fast path for short, single-purpose lookups and calculations.
        # An unrestricted thinking budget is important for open-ended analysis.
        if (
            isinstance(question, str)
            and len(question) <= 120
            and re.search(r"查一下|是多少|算出|算一下|一句话|两句话", question)
            and not re.search(r"原因|为什么|综合|对比|推断|详细|风险", question)
        ):
            payload["extra_body"] = {**payload["extra_body"], "thinking_token_budget": 64}
        return payload

    def _convert_chunk_to_generation_chunk(self, chunk, default_chunk_class, base_generation_info):
        choices = chunk.get("choices") or []
        if choices and choices[0].get("delta") is not None:
            delta = choices[0]["delta"]
            if chunk.get("id"):
                _answer_guard.check(chunk["id"], choices[0])
            # Discard both provider spellings before LangChain constructs the message.
            reasoning = delta.pop("reasoning", None)
            legacy_reasoning = delta.pop("reasoning_content", None)
            fragment = reasoning or legacy_reasoning
            has_reasoning = isinstance(fragment, str) and bool(fragment)
            if has_reasoning:
                capture_reasoning(fragment)
        else:
            has_reasoning = False
        converted = super()._convert_chunk_to_generation_chunk(
            chunk, default_chunk_class, base_generation_info
        )
        if has_reasoning and converted is not None:
            converted.message.response_metadata["reasoning_active"] = True
        return converted


# 基座和 Adapter 的客户端共用同一个 vLLM 地址和 HTTP 连接池。
base_url = local_url(os.environ.get("QNA_LLM_BASE_URL", "http://127.0.0.1:8000/v1"))
_http_client = httpx.Client(trust_env=False)
_http_async_client = httpx.AsyncClient(trust_env=False)


# 同一个模型名复用同一个 Python 客户端。vLLM 收到请求后才选择对应的 Adapter。
@cache
def get_local_model(model_id: str) -> ChatOpenAI:
    """为指定 vLLM 模型名复用本地客户端，模型名随每次请求发送。"""
    return LocalChatModel(
        model=model_id,
        base_url=base_url,
        api_key=os.environ.get("QNA_LLM_API_KEY", "local"),
        temperature=0.2,
        max_tokens=REPLY_MAX_TOKENS,
        use_responses_api=False,
        http_client=_http_client,
        http_async_client=_http_async_client,
        timeout=1200,
        max_retries=0,
        extra_body={"chat_template_kwargs": {"enable_thinking": THINKING}},
    )


# 由部署配置指定模型。
local_model = get_local_model(os.environ.get("QNA_LLM_MODEL", "Qwen3-14B-AWQ"))


async def short_completion(
    system: str,
    content: str,
    max_tokens: int,
    *,
    timeout: int = 10,
    response_format: dict | None = None,
) -> str | None:
    """不带思考过程的一次短回答，用于分类和写便签。没有完整结束时返回 None。"""
    response = await local_model.http_async_client.post(
        f"{base_url.rstrip('/')}/chat/completions",
        headers={"Authorization": f"Bearer {local_model.openai_api_key.get_secret_value()}"},
        json={
            "model": local_model.model_name,
            "chat_template_kwargs": {"enable_thinking": False},
            "temperature": 0,
            "max_tokens": max_tokens,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": content},
            ],
            **({"response_format": response_format} if response_format else {}),
        },
        timeout=timeout,
    )
    response.raise_for_status()
    choice = response.json()["choices"][0]
    text = (choice["message"].get("content") or "").strip()
    return text if choice["finish_reason"] == "stop" and text else None


async def summarize_reasoning(fragment: str, shown: tuple[str, ...]) -> NoteEdit | None:
    """Distill a live window and check semantic novelty before publishing it."""
    text = await short_completion(
        "从当前内容提取一项正在核对的具体事项，写成十到二十字的中文短语。"
        "用普通读者看得懂的动作写法，如核对什么或对照哪两项；遇到不确定的内容，用待核实的问题表达。"
        "省略内部用语、具体读数、结论和对写作规则的复述。"
        "只有寒暄或没有明确事项时输出 —。",
        fragment,
        64,
    )
    if not text or text == "—" or "\n" in text:
        return None
    text = re.sub(
        r"^(?:当前|本轮|这段)?(?:推理|思考)(?:片段|过程)?(?:主要)?(?:关注|考虑|聚焦)(?:的是|的是如何|的是怎样|于)?[：:，, ]*",
        "",
        text,
    )
    if not text or len(text) > 34 or re.search("推理片段|片段中|作为模型", text):
        return None
    if re.search(
        r"未找到|不存在|没有找到|"
        r"[a-z]_[a-z]|(?<![a-z])(?:true|false|null)(?![a-z])",
        text,
        re.I,
    ):
        return None
    if re.search(r"\d", text):
        return None
    if shown:
        verdict = await short_completion(
            "编辑实时便签。候选仅换措辞、重复疑问或笼统说还要核实：输出 0。"
            "候选把同一个问题说得更具体（如补上对象、条件或对照项）：输出该历史便签的序号，覆盖它。"
            "候选包含独立的依据或不同问题：输出 NEW。只输出一个编号或 NEW。",
            json.dumps({"已有便签": dict(enumerate(shown, 1)), "候选": text}, ensure_ascii=False),
            8,
        )
        if verdict == "NEW":
            return NoteEdit(text)
        if verdict and verdict.isascii() and verdict.isdigit() and 1 <= int(verdict) <= len(shown):
            return NoteEdit(text, int(verdict) - 1)
        return None
    return NoteEdit(text)
