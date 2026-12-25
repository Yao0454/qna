"""工作台 HTTP 入口。会话内的模型选择和工具调用由当前 Agent 图负责。"""

import json
import logging
import os
from contextlib import aclosing, asynccontextmanager
from time import monotonic
from typing import Annotated, Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from .activity import stream_with_activity
from .events import graph_events
from .images import IMAGE_PROMPT, ChatImage
from .main import (
    DATA_DIR,
    open_agent_for_user,
    route_turn,
    save_clarification,
)
from .model import summarize_reasoning
from .turn_runner import TurnRunner

log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application):
    manager = TurnRunner(DATA_DIR / "assistant-runs.sqlite3")
    application.state.runs = manager
    await manager.recover(execute_run)
    try:
        yield
    finally:
        await manager.shutdown()


app = FastAPI(title="QnA Agent", docs_url=None, redoc_url=None, lifespan=lifespan)
Mode = Literal["default", "qa"]
MessageText = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)
]
ThreadId = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
CheckpointId = Annotated[str, Field(pattern=r"^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$")]
# An explicit, nonexistent checkpoint starts a fresh branch even after an interrupted first turn.
EMPTY_CHECKPOINT = "00000000-0000-0000-0000-000000000000"


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError):
    if any("image" in error.get("loc", ()) for error in exc.errors()):
        return JSONResponse(
            {"error": "图片无效，请选择 10 MiB 以内的 PNG、JPEG 或 WebP 图片。"},
            status_code=422,
        )
    if isinstance(exc.body, dict) and "image" in exc.body:
        return JSONResponse({"error": "含图片的请求格式无效。"}, status_code=422)
    return await request_validation_exception_handler(request, exc)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: MessageText


class AssistantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    messages: list[ChatMessage] = Field(min_length=1, max_length=13)
    mode: Mode = "default"
    auto_route: bool = False
    retry_mode: Mode | None = None
    run_id: ThreadId | None = None
    thread_id: ThreadId | None = None
    checkpoint_id: CheckpointId | None = None
    image: ChatImage | None = None

    @model_validator(mode="after")
    def conversation_order(self):
        if self.checkpoint_id is not None and (self.thread_id is None or len(self.messages) != 1):
            raise ValueError("续聊须提供会话编号，且只发送本轮提问")
        roles = ["user" if i % 2 == 0 else "assistant" for i in range(len(self.messages))]
        if self.messages[-1].role != "user" or [m.role for m in self.messages] != roles:
            raise ValueError("消息须从用户开始，交替排列，并以本轮提问结束")
        if sum(len(m.content) for m in self.messages[:-1]) > 8000:
            raise ValueError("历史消息超过长度上限")
        return self


def stream_response(events, trace):
    async def frames():
        async with aclosing(events):
            async for name, payload in events:
                data = json.dumps(
                    {**payload, "trace_id": trace}, ensure_ascii=False, allow_nan=False
                )
                yield f"event: {name}\ndata: {data}\n\n"

    return StreamingResponse(
        frames(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


async def answer_events(request, trace, *, turn_mode=None, started=None):
    messages = [m.model_dump() for m in request.messages]
    if started is None:
        started = monotonic()
        yield "message_start", start_event(trace, request)
    checkpoint_id = None
    parent = (request.checkpoint_id or EMPTY_CHECKPOINT) if request.thread_id else None
    options = {"turn_mode": turn_mode} if turn_mode else {}
    if request.image:
        image_input = image_mode()
        if is_image_only(request) and image_input == "text_only":
            yield "token", {"text": "图片已收到。当前模型仅支持文字，可以描述你希望查看的内容。"}
            done = {
                "message_id": trace,
                "duration_ms": round((monotonic() - started) * 1000),
                "image_receipt": True,
            }
            if request.checkpoint_id:
                done["checkpoint_id"] = request.checkpoint_id
            yield "done", done
            return
        messages[-1]["content"] = request.image.user_content(messages[-1]["content"], image_input)

    async def run():
        async with open_agent_for_user(
            thread_id=request.thread_id, persist_history=request.thread_id is not None, **options
        ) as graph:
            if request.checkpoint_id:
                snapshot = await graph.aget_state(
                    {"configurable": {"checkpoint_id": request.checkpoint_id}}
                )
                if not snapshot.values.get("messages") or snapshot.next:
                    yield (
                        "error",
                        {
                            "code": "SESSION_STATE_MISSING",
                            "message": "找不到可恢复的会话状态，请新建会话后重试。",
                        },
                    )
                    return
            async with aclosing(
                graph_events(graph, messages, parent_checkpoint_id=parent)
            ) as events:
                async for item in events:
                    yield item

    try:
        async with aclosing(stream_with_activity(run, summarize_reasoning)) as events:
            async for name, payload in events:
                if name == "checkpoint":
                    checkpoint_id = payload["checkpoint_id"]
                else:
                    yield name, payload
                    if name == "error":
                        return
        if request.thread_id and not checkpoint_id:
            raise RuntimeError("completed turn has no checkpoint")
    except Exception as exc:
        log.warning("Agent 请求 %s 失败 (%s)", trace, type(exc).__name__)
        yield "error", {"code": "AGENT_UNAVAILABLE", "message": "助手服务暂时不可用，请重试。"}
        return
    done = {"message_id": trace, "duration_ms": round((monotonic() - started) * 1000)}
    if checkpoint_id:
        done["checkpoint_id"] = checkpoint_id
    yield "done", done


def image_mode() -> Literal["vision", "text_only"]:
    if os.environ.get("QNA_MODEL_SUPPORTS_IMAGES", "").lower() in {"1", "true"}:
        return "vision"
    return "text_only"


def is_image_only(request: AssistantRequest) -> bool:
    return request.image is not None and request.messages[-1].content == IMAGE_PROMPT


def start_event(trace, request):
    event = {"message_id": trace}
    if request.image:
        event["image_input"] = image_mode()
    return event


async def execute_run(data, ctx):
    request = AssistantRequest.model_validate(data)
    started = monotonic()
    ctx.emit("message_start", start_event(request.run_id, request))
    mode = request.retry_mode or request.mode
    if ctx.restored_offer:
        mode = await ctx.offer(ctx.restored_offer)
    elif mode == "default" and request.retry_mode is None and not is_image_only(request):
        messages = [m.model_dump() for m in request.messages]
        route = await route_turn(
            messages,
            thread_id=request.thread_id,
            checkpoint_id=request.checkpoint_id,
        )
        decision = route.decision
        if decision.needs_clarification:
            question = decision.clarification_question
            done = {"message_id": request.run_id}
            if request.thread_id:
                done["checkpoint_id"] = await save_clarification(
                    messages,
                    question,
                    thread_id=request.thread_id,
                    checkpoint_id=request.checkpoint_id,
                )
            ctx.emit("mode_selected", {"mode": "default"})
            ctx.emit("token", {"text": question})
            ctx.emit("done", done)
            return
        if decision.intent == "qa":
            mode = decision.intent if request.auto_route else await ctx.offer(decision.intent)
    ctx.emit("mode_selected", {"mode": mode})
    async with aclosing(
        answer_events(request, request.run_id, turn_mode=mode, started=started)
    ) as events:
        async for name, payload in events:
            ctx.emit(name, payload)


@app.post("/api/assistant")
async def assistant(request: AssistantRequest):
    if request.run_id is None:
        if request.mode != "default" or request.auto_route or request.retry_mode is not None:
            raise HTTPException(422, "选择模式需要 run_id")
        trace = uuid4().hex
        return stream_response(answer_events(request, trace), trace)
    manager = app.state.runs
    try:
        await manager.create(request.run_id, request.model_dump(), execute_run)
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    return stream_response(manager.stream(request.run_id), request.run_id)


@app.get("/api/assistant/runs/{run_id}/events")
async def resume(run_id: ThreadId):
    if not app.state.runs.exists(run_id):
        raise HTTPException(404, "未找到本轮请求")
    return stream_response(app.state.runs.stream(run_id), run_id)


class RoutingChoice(BaseModel):
    choice: Literal["continue", "stay", "stop"]


@app.post("/api/assistant/runs/{run_id}/decision")
async def decide(run_id: ThreadId, decision: RoutingChoice):
    try:
        return await app.state.runs.decide(run_id, decision.choice)
    except KeyError as exc:
        raise HTTPException(404, "未找到本轮请求") from exc
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
