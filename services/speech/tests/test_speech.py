"""不加载模型，只检查接口的约定：增量结果、边合成边返回、断开即停、限流。"""

import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest
from fastapi.testclient import TestClient
from speech import server
from starlette.websockets import WebSocketDisconnect

FRAME = b"\0\0" * 1600


class FakeSession:
    def __init__(self):
        self.count = 0

    def feed(self, pcm):
        self.count += 1
        return (
            [("final", "补卡多少钱？")] if self.count == 3 else [("partial", f"第{self.count}段")]
        )

    def reset(self):
        self.count = 0


class FakeRecognizer:
    session = staticmethod(FakeSession)


class FakeSynthesizer:
    sample_rate = 24000
    closed = 0

    def prepare(self):
        pass

    def release(self, idle_seconds):
        pass

    def speak(self, text):
        if text == "显存不够":
            raise RuntimeError("out of memory")
        try:
            for char in text:
                yield char.encode("utf-16-le")
        finally:
            FakeSynthesizer.closed += 1


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(server, "Recognizer", FakeRecognizer)
    monkeypatch.setattr(server, "Synthesizer", FakeSynthesizer)
    with TestClient(server.app) as client:
        yield client


def test_listen_streams_partial_then_final(client):
    with client.websocket_connect("/api/speech/listen") as socket:
        socket.send_bytes(FRAME)
        assert socket.receive_json() == {"type": "partial", "text": "第1段"}
        socket.send_text("reset")
        for expected in ("第1段", "第2段", "补卡多少钱？"):
            socket.send_bytes(FRAME)
            assert socket.receive_json()["text"] == expected
    assert server.app.state.listeners == 0


def test_listen_rejects_bad_audio_and_crowds(client):
    with client.websocket_connect("/api/speech/listen") as socket:
        socket.send_bytes(b"\0")
        with pytest.raises(WebSocketDisconnect):
            socket.receive_json()
    server.app.state.listeners = server.MAX_LISTENERS
    with client.websocket_connect("/api/speech/listen") as socket:
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
    assert closed.value.code == 1013


def test_speak_returns_audio_and_releases_the_slot(client):
    before = FakeSynthesizer.closed
    response = client.post("/api/speech/speak", json={"text": "二十元"})
    assert response.content.decode("utf-16-le") == "二十元"
    assert response.headers["x-sample-rate"] == "24000"
    assert (server.app.state.waiting, FakeSynthesizer.closed) == (0, before + 1)


def test_speak_limits_length_and_queue(client):
    assert client.post("/api/speech/speak", json={"text": "长" * 201}).status_code == 422
    assert client.post("/api/speech/speak", json={"text": "  "}).status_code == 422
    server.app.state.waiting = server.MAX_WAITING
    assert client.post("/api/speech/speak", json={"text": "你好"}).status_code == 503


def test_failed_synthesis_is_reported_and_releases_the_slot(client):
    assert client.post("/api/speech/speak", json={"text": "显存不够"}).status_code == 503
    assert server.app.state.waiting == 0


def test_model_is_loaded_on_demand_and_released_when_idle(monkeypatch, tmp_path):
    from speech import synthesizer

    for name in (synthesizer.TALKER, synthesizer.CODEC):
        (tmp_path / name).touch()
    monkeypatch.setenv("QNA_TTS_PATH", str(tmp_path))
    monkeypatch.setattr(synthesizer, "load_native", lambda: None)
    voice = synthesizer.Synthesizer()
    assert voice.engine is None

    class Engine:
        closed = False

        def close(self):
            self.closed = True

    voice.engine = engine = Engine()
    voice.used_at = synthesizer.time.monotonic()
    voice.release(300)
    assert voice.engine is engine
    voice.release(0)
    assert voice.engine is None and engine.closed


def test_sentences_microphones_and_idle_checks_do_not_block_each_other(monkeypatch, tmp_path):
    """两句同时请求，朗读途中又有人打开麦克风、又到了闲置检查的时间。"""
    from speech import synthesizer

    for name in (synthesizer.TALKER, synthesizer.CODEC):
        (tmp_path / name).touch()
    monkeypatch.setenv("QNA_TTS_PATH", str(tmp_path))
    monkeypatch.setattr(synthesizer, "load_native", lambda: None)
    active = []

    class Engine:
        def stream(self, text, **_):
            active.append(text)
            try:
                for _ in range(10):
                    assert len(active) == 1, "两句交错了"
                    time.sleep(0.02)
                    yield np.zeros(4, dtype=np.float32), 24000
            finally:
                active.remove(text)

        def close(self):
            pass

    class Voice(synthesizer.Synthesizer):
        def __init__(self):
            super().__init__()
            self.engine = Engine()

    monkeypatch.setattr(server, "Recognizer", FakeRecognizer)
    monkeypatch.setattr(server, "Synthesizer", Voice)
    with TestClient(server.app) as client, ThreadPoolExecutor(3) as pool:
        state = server.app.state

        def say(text):
            return client.post("/api/speech/speak", json={"text": text})

        replies = [pool.submit(say, text) for text in ("第一句", "第二句", "第三句")]
        time.sleep(0.05)
        idle = state.voice.submit(state.synthesizer.release, 300)
        with client.websocket_connect("/api/speech/listen") as socket:
            socket.send_bytes(FRAME)
            assert socket.receive_json()["type"] == "partial"
        for reply in replies:
            assert len(reply.result(timeout=5).content) == 80
        idle.result(timeout=5)
        assert state.waiting == 0


def test_long_pauses_are_shortened_without_touching_speech():
    from speech.synthesizer import FRAME as STEP
    from speech.synthesizer import PAUSE_HEAD, PAUSE_TAIL, shorten_pauses

    def sound(frames):
        return np.full(frames * STEP, 0.1, dtype=np.float32)

    def quiet(frames):
        return np.linspace(0, 0.001, frames * STEP, dtype=np.float32)

    short, long = quiet(10), quiet(50)
    audio = np.concatenate([sound(3), short, sound(4), long, sound(2), np.full(7, 0.1)])
    head, tail = long[: PAUSE_HEAD * STEP], long[-PAUSE_TAIL * STEP :]
    expected = np.concatenate([sound(3), short, sound(4), head, tail, sound(2), np.full(7, 0.1)])
    # *   分段的位置不影响结果，也不会把整段都攒着。
    for size in (100, STEP, 7680, len(audio)):
        parts = [audio[i : i + size] for i in range(0, len(audio), size)]
        np.testing.assert_array_equal(np.concatenate(list(shorten_pauses(parts))), expected)
    assert len(next(shorten_pauses(iter([sound(2), sound(2)])))) == 2 * STEP
