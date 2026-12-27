"""语音服务的 HTTP 和 WebSocket 入口。只监听本机，由网页服务转发 /api/speech。"""

import asyncio
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, closing, suppress
from typing import Annotated

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, StringConstraints

from .recognizer import SAMPLE_RATE, Recognizer
from .synthesizer import Synthesizer

log = logging.getLogger(__name__)

# *   同时聆听的人数和排队朗读的句数上限，超出时直接拒绝，避免所有人都变慢。
MAX_LISTENERS = 16
MAX_WAITING = 8
# *   没人用语音超过这么多秒，就释放朗读模型占的显存。
IDLE_SECONDS = 300
# *   单个录音包的上限，约 2 秒。
MAX_FRAME = SAMPLE_RATE * 2 * 2


class SpeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


async def release_when_idle(state):
    loop = asyncio.get_running_loop()
    while True:
        await asyncio.sleep(30)
        if not state.listeners:
            await loop.run_in_executor(state.voice, state.synthesizer.release, IDLE_SECONDS)


def prepare(synthesizer):
    try:
        synthesizer.prepare()
    except Exception as exc:
        #!   显存不够时只影响朗读，识别和文字回答照常。真正朗读时会再试一次。
        log.error("语音合成模型加载失败：%s", exc)


@asynccontextmanager
async def lifespan(application):
    application.state.recognizer, application.state.synthesizer = await asyncio.gather(
        asyncio.to_thread(Recognizer), asyncio.to_thread(Synthesizer)
    )
    application.state.listeners = 0
    application.state.waiting = 0
    # *   识别和合成各用自己的线程，互相不排队。
    application.state.ears = ThreadPoolExecutor(4, "asr")
    application.state.voice = ThreadPoolExecutor(1, "tts")
    keeper = asyncio.create_task(release_when_idle(application.state))
    log.info("语音服务已就绪")
    yield
    keeper.cancel()
    with suppress(asyncio.CancelledError):
        await keeper
    application.state.ears.shutdown(cancel_futures=True)
    application.state.voice.shutdown(cancel_futures=True)


app = FastAPI(lifespan=lifespan)


@app.get("/api/speech/status")
async def status():
    return {"ready": True}


@app.websocket("/api/speech/listen")
async def listen(socket: WebSocket):
    """收 16 kHz 16 位单声道录音，回 {"type": "partial" | "final", "text": ...}。发文本 reset 重新开始。"""
    state = socket.app.state
    await socket.accept()
    if state.listeners >= MAX_LISTENERS:
        await socket.close(1013, "使用语音的人太多，请稍后再试")
        return
    state.listeners += 1
    loop = asyncio.get_running_loop()
    # *   用户开口说话的几秒里正好把朗读模型加载好。
    state.voice.submit(prepare, state.synthesizer)
    try:
        session = state.recognizer.session()
        while True:
            message = await socket.receive()
            if message["type"] == "websocket.disconnect":
                return
            if message.get("text") == "reset":
                session.reset()
                continue
            pcm = message.get("bytes")
            if not pcm or len(pcm) % 2 or len(pcm) > MAX_FRAME:
                await socket.close(1003, "录音格式不对")
                return
            for kind, text in await loop.run_in_executor(state.ears, session.feed, pcm):
                await socket.send_json({"type": kind, "text": text})
    except WebSocketDisconnect:
        pass
    finally:
        state.listeners -= 1


@app.post("/api/speech/speak")
async def speak(request: SpeakRequest):
    """合成一句话，边生成边返回 24 kHz 16 位单声道声音。客户端断开后立即停止。"""
    state = app.state
    if state.waiting >= MAX_WAITING:
        raise HTTPException(503, "朗读的人太多，请稍后再试")
    state.waiting += 1
    loop = asyncio.get_running_loop()
    chunks: asyncio.Queue[bytes | Exception | None] = asyncio.Queue()
    stop = threading.Event()

    def finish(result):
        state.waiting -= 1
        chunks.put_nowait(result)

    #!   整句在合成线程里一次做完。分段提交的话，两句会在同一个线程上交错，
    #!   网速慢的客户端也会让后面的人一直等。
    def synthesize():
        result = None
        try:
            with closing(state.synthesizer.speak(request.text)) as stream:
                for pcm in stream:
                    if stop.is_set():
                        break
                    loop.call_soon_threadsafe(chunks.put_nowait, pcm)
        except Exception as exc:
            log.error("朗读失败：%s", exc)
            result = exc
        loop.call_soon_threadsafe(finish, result)

    state.voice.submit(synthesize)
    try:
        # *   第一段出来后才开始响应，合成失败时能返回明确的错误。
        first = await chunks.get()
    except asyncio.CancelledError:
        stop.set()
        raise
    if isinstance(first, Exception):
        raise HTTPException(503, "朗读暂时不可用") from first

    async def body():
        pcm = first
        try:
            while isinstance(pcm, bytes):
                yield pcm
                pcm = await chunks.get()
        finally:
            stop.set()

    return StreamingResponse(
        body(),
        media_type="audio/pcm",
        headers={"Cache-Control": "no-store", "X-Sample-Rate": str(state.synthesizer.sample_rate)},
    )


def main():
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(levelname)s:%(name)s:%(message)s")
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ.get("QNA_SPEECH_PORT") or 8767))
