"""Forward workbench progress from the task that owns the Agent's MCP session."""

import asyncio
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import aclosing, asynccontextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal

import anyio

log = logging.getLogger(__name__)

Event = tuple[str, dict]
ActivityKind = Literal["mcp", "skills", "skill", "thinking"]
Status = Literal["start", "end", "error"]
_sender = ContextVar("workbench_activity_sender", default=None)


@dataclass
class Activity:
    id: str
    kind: ActivityKind
    name: str
    detail: str = ""
    started: float = field(default_factory=monotonic)

    def event(self, status: Status) -> Event:
        payload = {"id": self.id, "kind": self.kind, "name": self.name, "status": status}
        if self.detail:
            payload["detail"] = self.detail
        if status != "start":
            payload["duration_ms"] = round((monotonic() - self.started) * 1000)
        return "activity", payload


@asynccontextmanager
async def report_activity(activity: Activity):
    sender = _sender.get()
    if sender is None:
        yield activity
        return
    await sender.send(activity.event("start"))
    try:
        yield activity
    except Exception:
        await sender.send(activity.event("error"))
        raise
    else:
        await sender.send(activity.event("end"))


_reasoning_buffer = ContextVar("workbench_reasoning_buffer", default=None)


class ReasoningBuffer:
    """Request-local bounded window. Only the local summarizer can read the fragments."""

    def __init__(self):
        self.window = ""
        self.unread = 0
        self.changed = asyncio.Event()

    def append(self, fragment: str):
        self.window = (self.window + fragment)[-1200:]
        self.unread += len(fragment)
        if self.unread >= 32:
            self.changed.set()

    def clear(self):
        self.window = ""
        self.unread = 0
        self.changed.clear()

    async def snapshot(self):
        await self.changed.wait()
        self.changed.clear()
        self.unread = 0
        return self.window


def capture_reasoning(fragment: str):
    buffer = _reasoning_buffer.get()
    if buffer is not None:
        buffer.append(fragment)


@dataclass
class NoteEdit:
    text: str
    replace: int | None = None


async def stream_with_activity(
    run: Callable[[], AsyncGenerator[Event, None]],
    summarize: Callable[[str, tuple[str, ...]], Awaitable[NoteEdit | None]] | None = None,
) -> AsyncIterator[Event]:
    """Keep summary generation concurrent with the current model invocation."""
    send, receive = anyio.create_memory_object_stream[Event](8)
    buffer = ReasoningBuffer()

    history: list[str] = []
    seen: set[str] = set()
    preview_started = asyncio.Event()
    note_sent = asyncio.Event()

    async def publish(round_id: str):
        shown: list[str] = []
        prior = history[-12:]
        while True:
            fragment = await buffer.snapshot()
            preview_started.set()
            try:
                context = (prior + shown)[-12:]
                edit = await summarize(fragment, tuple(context))
            except Exception as exc:
                log.debug("Unable to summarize current thinking window (%s)", type(exc).__name__)
                continue
            if edit is None:
                continue
            key = "".join(edit.text.split()).casefold().rstrip("。.!！?？")
            if not key or key in seen:
                continue
            slot = len(shown)
            if edit.replace is not None:
                if not 0 <= edit.replace < len(context):
                    continue
                local_index = len(shown) - len(context) + edit.replace
                if local_index >= 0:
                    slot = local_index
            if slot == len(shown):
                shown.append(edit.text)
                history.append(edit.text)
            else:
                history[len(history) - len(shown) + slot] = edit.text
                shown[slot] = edit.text
            seen.add(key)
            await send.send(("progress_text", {"id": f"{round_id}-{slot + 1}", "text": edit.text}))
            note_sent.set()

    async def produce():
        async with send, aclosing(run()) as events:
            token = _sender.set(send)
            buffer_token = _reasoning_buffer.set(buffer if summarize else None)
            preview = None
            offered_first_note_grace = False
            try:
                async for event in events:
                    name, data = event
                    is_thinking = name == "activity" and data["kind"] == "thinking"
                    if is_thinking and data["status"] != "start":
                        if preview is not None:
                            if (
                                preview_started.is_set()
                                and not note_sent.is_set()
                                and not offered_first_note_grace
                            ):
                                # The first note may already be in flight when a fast reply begins.
                                offered_first_note_grace = True
                                with suppress(TimeoutError):
                                    await asyncio.wait_for(note_sent.wait(), timeout=0.65)
                            preview.cancel()
                            with suppress(asyncio.CancelledError):
                                await preview
                            preview = None
                        buffer.clear()
                    await send.send(event)
                    if is_thinking and data["status"] == "start" and summarize and preview is None:
                        preview_started.clear()
                        preview = asyncio.create_task(publish(data["id"]))
            finally:
                if preview is not None:
                    preview.cancel()
                    with suppress(asyncio.CancelledError):
                        await preview
                buffer.clear()
                _reasoning_buffer.reset(buffer_token)
                _sender.reset(token)

    worker = asyncio.create_task(produce())
    async with receive:
        try:
            async for event in receive:
                yield event
            await worker
        finally:
            if not worker.done():
                worker.cancel()
                with suppress(asyncio.CancelledError):
                    await worker
