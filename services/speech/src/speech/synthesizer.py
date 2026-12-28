"""流式语音合成。Qwen3-TTS 的 4 比特量化版在显卡上运行，边生成边返回声音。"""

import ctypes
import importlib.util
import logging
import os
import time
from collections import deque
from collections.abc import Iterable, Iterator
from pathlib import Path

log = logging.getLogger(__name__)

TALKER = "qwen-talker-1.7b-customvoice-Q4_K_M.gguf"
CODEC = "qwen-tokenizer-12hz-Q8_0.gguf"
STYLE = "用轻快自然的口语说话，语速稍快，一口气说完，语气亲切，不要一字一顿，不要像播音。"
# *   每段都用同一个种子，前后两段的音色和语气才一致。
SEED = 7
TEMPERATURE = 0.6
# *   20 毫秒一格，音量低于 SILENCE 算停顿。模型常在标点处停近一秒，超出的部分剪掉，
# *   保留停顿的开头和结尾，下一个字的起音才不会被切掉。
FRAME = 480
SILENCE = 0.012
PAUSE_HEAD = 12
PAUSE_TAIL = 5


def shorten_pauses(chunks: Iterable) -> Iterator:
    """把过长的停顿缩短到约 0.35 秒，边收边返回。"""
    import numpy as np

    rest = np.zeros(0, dtype=np.float32)
    quiet = 0
    tail = deque(maxlen=PAUSE_TAIL)
    for chunk in chunks:
        rest = np.concatenate([rest, chunk])
        usable = len(rest) // FRAME * FRAME
        ready = []
        for frame in rest[:usable].reshape(-1, FRAME):
            if np.sqrt(np.mean(frame**2)) >= SILENCE:
                ready += [*tail, frame]
                tail.clear()
                quiet = 0
            elif quiet < PAUSE_HEAD:
                ready.append(frame)
                quiet += 1
            else:
                tail.append(frame)
        rest = rest[usable:]
        if ready:
            yield np.concatenate(ready)
    if len(rest) or tail:
        yield np.concatenate([*tail, rest])


def load_native() -> str | None:
    """先载入显卡相关的库，合成库按名字找它们时就能找到。返回自己编译的合成库的位置。"""

    def package(name: str) -> list[Path]:
        spec = importlib.util.find_spec(name)
        return [Path(path) for path in spec.submodule_search_locations] if spec else []

    # *   顺序不能变，后面的依赖前面的。
    wanted = [
        ("nvidia", f"*/lib/{name}.so.12") for name in ("libcudart", "libcublasLt", "libcublas")
    ]
    wanted += [
        ("qwentts_cpp", f"lib/{name}.so.0")
        for name in ("libggml-base", "libggml-cpu", "libggml-cuda", "libggml")
    ]
    for name, pattern in wanted:
        if found := next((file for root in package(name) for file in root.glob(pattern)), None):
            ctypes.CDLL(str(found), mode=ctypes.RTLD_GLOBAL)
    # *   build-native.sh 编译的版本少占约 670 MB 显存。没有编译过就用包里自带的。
    slim = Path(__file__).resolve().parents[2] / "native" / "libqwen.so"
    return str(slim) if slim.is_file() else None


class Synthesizer:
    """用到时才加载模型（约 2 秒），闲置后释放显存，留给显卡上的其他程序。

    不能多线程同时使用，由 server 的单个合成线程依次调用。
    """

    sample_rate = 24000

    def __init__(self):
        path = Path(os.environ.get("QNA_TTS_PATH") or Path.home() / "models" / "Qwen3-TTS-GGUF")
        for name in (TALKER, CODEC):
            if not (path / name).is_file():
                raise FileNotFoundError(f"找不到语音合成模型：{path / name}")
        self.path = path
        self.speaker = os.environ.get("QNA_TTS_SPEAKER") or "serena"
        self.style = os.environ.get("QNA_TTS_STYLE") or STYLE
        self.library = load_native()
        self.engine = None
        self.used_at = 0.0

    def prepare(self) -> None:
        """提前加载，用户第一次提问就不用等。"""
        self._load()

    def _load(self) -> None:
        self.used_at = time.monotonic()
        if self.engine is not None:
            return
        from qwentts_cpp import QwenTTS

        self.engine = QwenTTS(
            self.path / TALKER, self.path / CODEC, library_path=self.library, log_level="warning"
        )
        # *   第一次合成要建计算图，先念一句短的。
        for _ in self._stream("你好。"):
            pass
        log.info("语音合成模型已加载")

    def release(self, idle_seconds: float) -> None:
        """闲置超过这么久就释放模型。"""
        if self.engine is None or time.monotonic() - self.used_at < idle_seconds:
            return
        self.engine.close()
        self.engine = None
        log.info("语音合成闲置，已释放显存")

    def _stream(self, text: str):
        return self.engine.stream(
            text=text,
            lang="chinese",
            speaker=self.speaker,
            instruct=self.style,
            # *   每秒约 12.5 步。按字数给上限，偶尔停不下来时不会一直念下去。
            max_new_tokens=min(700, 60 + len(text) * 8),
            codec_chunk_sec=0.32,
            seed=SEED,
            temperature=TEMPERATURE,
        )

    def speak(self, text: str) -> Iterator[bytes]:
        """逐段返回 24 kHz 16 位单声道声音。提前关闭迭代器会立即结束合成。"""
        import numpy as np

        self._load()
        stream = self._stream(text)
        try:
            for audio in shorten_pauses(audio for audio, _ in stream):
                yield (np.clip(audio, -1, 1) * 32767).astype("<i2").tobytes()
        finally:
            stream.close()
            self.used_at = time.monotonic()
