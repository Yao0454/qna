"""流式语音识别。sherpa-onnx 在 CPU 上运行，不占显存。"""

import os
import re
from pathlib import Path

SAMPLE_RATE = 16000
# *   模型在中文标点后多输出一个空格。
GAP = re.compile(r"(?<=[，。？！、；：])\s+")


def model_dir() -> Path:
    default = Path.home() / "models" / "x-asr-480ms-streaming-zh-en-punct-int8"
    path = Path(os.environ.get("QNA_ASR_PATH") or default)
    if not (path / "tokens.txt").is_file():
        raise FileNotFoundError(f"找不到语音识别模型：{path}")
    return path


def one(path: Path, pattern: str) -> str:
    # *   同一模型可能同时带有 int8 和原始精度的文件，优先用 int8。
    files = sorted(path.glob(pattern), key=lambda file: (".int8." not in file.name, file.name))
    if not files:
        raise FileNotFoundError(f"{path} 里没有 {pattern}")
    return str(files[0])


class Recognizer:
    """一个模型服务全部连接，每个连接有自己的 Session。"""

    def __init__(self):
        import sherpa_onnx

        path = model_dir()
        self.engine = sherpa_onnx.OnlineRecognizer.from_transducer(
            tokens=str(path / "tokens.txt"),
            encoder=one(path, "encoder*.onnx"),
            decoder=one(path, "decoder*.onnx"),
            joiner=one(path, "joiner*.onnx"),
            num_threads=2,
            sample_rate=SAMPLE_RATE,
            enable_endpoint_detection=True,
            # *   一直没说话时每隔一段时间重置；说完停顿超过 rule2 就算一句。
            rule1_min_trailing_silence=8,
            rule2_min_trailing_silence=float(os.environ.get("QNA_ASR_SILENCE") or 0.8),
            rule3_min_utterance_length=30,
        )

    def session(self) -> "Session":
        return Session(self.engine)


class Session:
    def __init__(self, engine):
        self.engine = engine
        self.stream = engine.create_stream()
        self.last = ""

    def feed(self, pcm: bytes) -> list[tuple[str, str]]:
        """送入 16 位单声道录音，返回新的结果。partial 会不断更新，final 表示一句说完。"""
        import numpy as np

        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        self.stream.accept_waveform(SAMPLE_RATE, samples)
        while self.engine.is_ready(self.stream):
            self.engine.decode_stream(self.stream)
        text = GAP.sub("", self.engine.get_result(self.stream).strip())
        events = []
        if self.engine.is_endpoint(self.stream):
            if text:
                events.append(("final", text))
            self.reset()
        elif text != self.last:
            self.last = text
            events.append(("partial", text))
        return events

    def reset(self) -> None:
        self.engine.reset(self.stream)
        self.last = ""
