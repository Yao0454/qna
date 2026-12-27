#!/usr/bin/env python3
"""把各服务的日志合成一条彩色日志流，开头显示图标和各服务地址。只用标准库。

一般通过 scripts/logs.sh 运行，它会先读入 env.sh 里的端口。
  logs.py [--all]        查看日志。--all 连例行请求一起显示
  logs.py write <服务>   从标准输入读日志，加上时间写入 data/logs，由 start-all.sh 调用
"""

import argparse
import os
import re
import shutil
import socket
import sys
import time
import urllib.request
from datetime import datetime
from pathlib import Path

LOG_DIR = Path(__file__).resolve().parents[1] / "data" / "logs"
# *   单个日志文件的上限，超过后改名为 .1，只留一份旧的。
MAX_BYTES = 10 * 1024 * 1024
HISTORY_LINES = 60
HISTORY_BYTES = 256 * 1024

# *   名称、端口变量、默认端口、说明、256 色编号。
SERVICES = [
    ("frontend", "QNA_WEB_PORT", 5173, "网页", 80),
    ("backend", "QNA_AGENT_PORT", 28766, "智能体后端", 111),
    ("search", "QNA_SEARCH_PORT", 8765, "知识库检索", 114),
    ("ingest", "QNA_INGEST_PORT", 8766, "上传、同步和入库", 179),
    ("speech", "QNA_SPEECH_PORT", 8767, "语音识别和朗读", 182),
    ("mineru", "QNA_MINERU_PORT", 8002, "文档解析", 176),
    ("qdrant", "QNA_QDRANT_PORT", 6333, "向量库", 168),
    ("vllm", "QNA_CHAT_PORT", 8000, "对话模型", 208),
    ("embed", "QNA_EMBED_PORT", 8001, "向量模型", 144),
]
# *   证书续期没有常驻端口，只显示日志。
COLORS = {name: color for name, _, _, _, color in SERVICES} | {"tls": 110}
WIDTH = max(map(len, COLORS)) + 2
ACCENT = 173

LOGO = r"""
         _ygggggggy_
      _g@@@@PPFPP@@@@g_
    _g@@P~   ___   ~4@@g_
   _@@F   _g@@@@@g_   ~@@_
  _@@`   g@@F~~~4@@,   `@@_
  @@F     ~~     @@$    4@@
 4@@         _ya@@@      @@l
 4@@L        #@@P~       @@F
  $@$         `         _@@`
  J@@F       _g_       _@@`
  $@@        "P"     _g@@`
 a@@ __yggy_______yg@@@F
y@@@@@@@@@@@@@@@@@@@F~
4@RP~~`    ``~~~``
""".strip("\n").splitlines()

SGR = re.compile(r"\x1b\[[0-9;]*m")
# *   除颜色以外的终端控制序列，例如清屏和移动光标，会打乱合并后的画面。
CONTROL = re.compile(
    r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-9;?>=]*[@-ln-~]|\x1b[()][A-Z0-9]|\x1b[=>78cM]"
    r"|[\x00-\x08\x0b-\x0c\x0e-\x1a\x1c-\x1f\x7f]"
)
# *   成功的例行请求，每隔几秒就有，默认不显示。失败的请求仍会显示。
ROUTINE = re.compile(
    r'actix_web::middleware::logger:.*HTTP/1\.1" 2\d\d '
    r'|INFO:httpx:HTTP Request: .*"HTTP/1\.1 2\d\d'
    r'|"GET /(?:health|v1/tasks/\S+) HTTP/1\.1" 200'
    r"|Avg prompt throughput: 0\.0 tokens/s, Avg generation throughput: 0\.0 tokens/s, Running: 0"
)
# *   没有时间开头的行不是 write 写的，无法排序，跳过。
STAMPED = re.compile(r"\d{4}-\d\d-\d\dT\S+ ")
ERROR = re.compile(r'\b(?:ERROR|CRITICAL|FATAL|Traceback|[A-Z]\w*Error:)|HTTP/1\.1" 5\d\d')
WARNING = re.compile(r'\b(?:WARNING|WARN)\b|HTTP/1\.1" 4\d\d')


# ------------------------------ 写入 ------------------------------ #
def clean(raw: bytes) -> str:
    text = CONTROL.sub("", raw.decode("utf-8", "replace").rstrip("\r\n"))
    # *   进度条用回车反复重写同一行，只留最后的样子。
    return text.rsplit("\r", 1)[-1].rstrip()


def write(name: str) -> None:
    LOG_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = LOG_DIR / f"{name}.log"
    file = path.open("a", encoding="utf-8")
    for raw in iter(sys.stdin.buffer.readline, b""):
        if not SGR.sub("", text := clean(raw)).strip():
            continue
        if file.tell() > MAX_BYTES:
            file.close()
            path.replace(path.with_suffix(".log.1"))
            file = path.open("a", encoding="utf-8")
        file.write(f"{datetime.now().isoformat(timespec='milliseconds')} {text}\n")
        file.flush()


# ------------------------------ 显示 ------------------------------ #
class Screen:
    def __init__(self) -> None:
        self.color = (
            sys.stdout.isatty()
            and "NO_COLOR" not in os.environ
            and os.environ.get("TERM") != "dumb"
        )

    def paint(self, text: str, color: int, *, bold: bool = False) -> str:
        return f"\x1b[{'1;' if bold else ''}38;5;{color}m{text}\x1b[0m" if self.color else text

    def line(self, name: str, text: str) -> None:
        plain = SGR.sub("", text)
        if not self.color:
            text = plain
        elif ERROR.search(plain):
            text = self.paint(plain, 203)
        elif WARNING.search(plain):
            text = self.paint(plain, 221)
        label = self.paint(f"[{name}]", COLORS.get(name, ACCENT), bold=True)
        reset = "\x1b[0m" if self.color else ""
        print(f"{label}{' ' * (WIDTH - len(name) - 2)} {text}{reset}", flush=True)


def port(variable: str, default: int) -> int:
    return int(os.environ.get(variable) or default)


def host_ip() -> str:
    """本机在局域网里的地址。UDP 的 connect 只查路由，不会发出数据。"""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"


def check(before: dict[str, bool]) -> dict[str, bool]:
    result = {}
    for name, variable, default, _, _ in SERVICES:
        address = ("127.0.0.1", port(variable, default))
        try:
            with socket.create_connection(address, timeout=0.3):
                result[name] = True
            #!   容器一启动端口就能连上，此时模型还没加载完，要看健康检查。
            if name in {"vllm", "embed"} and not before.get(name):
                opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
                with opener.open(f"http://{address[0]}:{address[1]}/health", timeout=1):
                    pass
        except OSError:
            result[name] = False
    return result


def banner(screen: Screen, state: dict[str, bool], show_all: bool) -> None:
    info = [
        screen.paint("小塔 · 知识库问答助手", ACCENT, bold=True),
        f"主机 {socket.gethostname()}  {host_ip()}",
        "",
    ]
    for name, variable, default, label, color in SERVICES:
        dot = screen.paint("●", 78) if state[name] else screen.paint("○", 203)
        address = f"127.0.0.1:{port(variable, default)}"
        title = screen.paint(name.ljust(WIDTH), color, bold=True)
        info.append(f"{dot} {title}{address.ljust(17)}{label}{'' if state[name] else '（未就绪）'}")
    hint = "显示全部日志" if show_all else "已隐藏例行请求，加 --all 显示全部"
    info += ["", screen.paint("Ctrl+C 只退出日志，不停止服务", 245), screen.paint(hint, 245)]

    art_width = max(map(len, LOGO))
    print()
    if shutil.get_terminal_size().columns >= art_width + 60:
        top = (len(LOGO) - len(info)) // 2
        for index, art in enumerate(LOGO):
            right = info[index - top] if 0 <= index - top < len(info) else ""
            print(f" {screen.paint(art.ljust(art_width), ACCENT)}   {right}")
    else:
        print("\n".join(screen.paint(art, ACCENT) for art in LOGO), "\n")
        print("\n".join(info))
    print(flush=True)


class Tail:
    """跟随一个日志文件，文件轮换后从新文件开头继续。"""

    def __init__(self, name: str):
        self.name = name
        self.path = LOG_DIR / f"{name}.log"
        self.file = None
        self.rest = ""
        if self._open() and (size := os.fstat(self.file.fileno()).st_size) > HISTORY_BYTES:
            self.file.seek(size - HISTORY_BYTES)
            self.file.readline()

    def _open(self) -> bool:
        try:
            self.file = self.path.open("rb")
        except FileNotFoundError:
            return False
        return True

    def read(self) -> list[tuple[str, str, str]]:
        if self.file is None and not self._open():
            return []
        data = self.file.read()
        try:
            if os.fstat(self.file.fileno()).st_ino != self.path.stat().st_ino:
                data += self.file.read()
                self.file.close()
                self._open()
                data += self.file.read()
        except FileNotFoundError:
            pass
        *lines, self.rest = (self.rest + data.decode("utf-8", "replace")).split("\n")
        return [self._parse(line) for line in lines if STAMPED.match(line)]

    def _parse(self, line: str) -> tuple[str, str, str]:
        stamp, text = line.split(" ", 1)
        # *   两个模型的容器日志在同一个窗口里，向量模型的行由 start-vllm.sh 加了标记。
        if self.name == "vllm" and text.startswith("[embed] "):
            return stamp, "embed", text.removeprefix("[embed] ")
        return stamp, self.name, text


def follow(show_all: bool) -> None:
    screen = Screen()
    state = check({})
    banner(screen, state, show_all)
    tails = [Tail(name) for name in COLORS if name != "embed"]
    first, checked = True, time.monotonic()
    while True:
        # *   按写入时间排序，各服务自己的时间格式不同，有的没有时间。
        rows = sorted((row for tail in tails for row in tail.read()), key=lambda row: row[0])
        if not show_all:
            rows = [row for row in rows if not ROUTINE.search(SGR.sub("", row[2]))]
        for _, name, text in rows[-HISTORY_LINES:] if first else rows:
            screen.line(name, text)
        first = False
        if time.monotonic() - checked > 3:
            current = check(state)
            for name, variable, default, _, _ in SERVICES:
                if current[name] != state[name]:
                    where = f"127.0.0.1:{port(variable, default)}"
                    text = f"已就绪 {where}" if current[name] else f"已停止 {where}"
                    screen.line(name, screen.paint(text, 78 if current[name] else 203, bold=True))
            state, checked = current, time.monotonic()
        time.sleep(0.2)


def main() -> None:
    if sys.argv[1:2] == ["write"]:
        return write(sys.argv[2])
    parser = argparse.ArgumentParser(description="合并显示各服务的日志")
    parser.add_argument("--all", action="store_true", help="连例行请求一起显示")
    try:
        follow(parser.parse_args().all)
    except KeyboardInterrupt:
        print("\n已退出日志，服务仍在运行。重新打开：./scripts/logs.sh")
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())


if __name__ == "__main__":
    main()
