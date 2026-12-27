"""网页解析前的清理，以及解析后的核对。

MinerU 会整块删掉 <form> 等标签，还会自己挑选“正文区域”，挑错时不报错。
这里从网页原文独立取一遍文字，和切片结果逐行比对，缺的补回去。
"""

from __future__ import annotations

import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import replace
from html.parser import HTMLParser
from typing import Any

from .chunking import LIMIT, Chunk, split_document

log = logging.getLogger(__name__)
# *   不少学校网站和 ASP.NET 网站把整页正文放在 <form> 里。只去掉标签，保留里面的内容。
FORM_TAG = re.compile(rb"""</?form\b(?:[^>"']|"[^"]*"|'[^']*')*>""", re.IGNORECASE)
CHARSET = re.compile(rb"""charset\s*=\s*["']?([\w-]+)""", re.IGNORECASE)
# *   不是给人看的内容，以及控件。
HIDDEN = re.compile(
    r"<!--.*?-->|<(script|style|noscript|template|head|select|button|svg|iframe)\b.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)
# *   导航和页脚本来就不该入库，核对时不算丢失。
CHROME = re.compile(r"<(nav|footer)\b.*?</\1\s*>", re.IGNORECASE | re.DOTALL)
# *   切片里的标签和链接地址，比对时去掉，免得把连续的一句话隔开。
MARKUP = re.compile(r"<[^>]*>|\]\([^)\s]*\)")
INLINE = frozenset(
    "a abbr b bdi bdo big cite code del em font i img ins kbd label mark q s samp small span "
    "strike strong sub sup time tt u var wbr".split()
)
# *   每连续几个字比对一次。一行里有一半对不上就算缺少。
GRAM = 4
# *   补回的文字不超过这么多字时并入最后一段，多为作者和审核人，不值得单独成段。
SHORT = 200


def unwrap_forms(content: bytes) -> bytes:
    return FORM_TAG.sub(b"\n", content)


def decode(content: bytes) -> str:
    if content.startswith((b"\xff\xfe", b"\xfe\xff")):
        return content.decode("utf-16", errors="replace")
    declared = CHARSET.search(content[:4096])
    for encoding in ("utf-8-sig", declared[1].decode() if declared else "gb18030", "gb18030"):
        try:
            return content.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
    return content.decode("utf-8", errors="replace")


class _Reader(HTMLParser):
    """按块取出文字。表格每行是一块，单元格用竖线隔开。"""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.blocks: list[dict[str, Any]] = []
        self.buffer: list[str] = []
        self.links = 0
        self.linked = 0
        self.level = 0
        self.in_row = False

    def flush(self) -> None:
        text = " ".join("".join(self.buffer).split()).strip("| ")
        self.buffer.clear()
        if text:
            title = {"type": "paragraph_title", "level": self.level} if self.level else None
            block = {**(title or {"type": "text"}), "content": text}
            # *   菜单和相关文章整行都是链接，没有入库不算丢失。
            self.blocks.append({**block, "menu": self.linked * 2 > len(text)})
        self.linked = 0

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag == "a":
            self.links += 1
        elif tag == "tr":
            self.flush()
            self.in_row = True
        elif tag in {"td", "th"}:
            self.buffer.append(" | ")
        elif tag not in INLINE:
            self.boundary()
            if re.fullmatch("h[1-6]", tag) and not self.in_row:
                self.level = int(tag[1])

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self.links = max(0, self.links - 1)
        elif tag in {"tr", "table"}:
            self.flush()
            self.in_row = False
        elif tag not in INLINE:
            self.boundary()
            if re.fullmatch("h[1-6]", tag):
                self.level = 0

    def boundary(self) -> None:
        if self.in_row:
            self.buffer.append(" ")
        else:
            self.flush()

    def handle_data(self, data: str) -> None:
        self.buffer.append(data)
        if self.links:
            self.linked += len(data.strip())


def _blocks(html: str) -> list[dict[str, Any]]:
    reader = _Reader()
    reader.feed(html)
    reader.close()
    reader.flush()
    return reader.blocks


def full_text(content: bytes) -> dict[str, Any]:
    """不挑选正文，取出网页里全部能看到的文字，格式和 MinerU 的结果相同。"""
    return {"pages": [{"page_idx": 0, "blocks": _blocks(HIDDEN.sub(" ", decode(content)))}]}


def _plain(text: str) -> str:
    return re.sub(r"[\W_]", "", unicodedata.normalize("NFKC", text))


def missing(content: bytes, chunks: Sequence[Chunk]) -> tuple[list[dict[str, Any]], int]:
    """网页里有、切片里没有的各行，以及网页正文的总字数。"""
    html = CHROME.sub(" ", HIDDEN.sub(" ", decode(content)))
    stored = _plain(MARKUP.sub("", "\n".join("\n".join([*c.headings, c.text]) for c in chunks)))
    lost, total = [], 0
    for block in _blocks(html):
        text = _plain(block["content"])
        if block["menu"] or not text:
            continue
        total += len(text)
        grams = [text[i : i + GRAM] for i in range(max(1, len(text) - GRAM + 1))]
        if sum(gram in stored for gram in grams) * 2 < len(grams):
            lost.append(block)
    return lost, total


def restore(content: bytes, chunks: list[Chunk]) -> list[Chunk]:
    """补上解析时丢掉的文字。丢了一半以上时改用全文，保持原来的顺序。"""
    lost, total = missing(content, chunks)
    if not chunks or sum(len(_plain(block["content"])) for block in lost) * 2 > total:
        return split_document(full_text(content)) or chunks
    if not lost:
        return chunks
    last = chunks[-1]
    text = "\n\n".join([last.text, *(block["content"] for block in lost)])
    if len(text) - len(last.text) <= SHORT and len(text) <= LIMIT:
        return [*chunks[:-1], replace(last, text=text)]
    log.warning("解析漏掉 %d 行网页文字，已补回", len(lost))
    title = chunks[0].headings[:1]
    added = split_document({"pages": [{"page_idx": 0, "blocks": lost}]})
    return [*chunks, *(replace(c, headings=c.headings or title) for c in added)]
