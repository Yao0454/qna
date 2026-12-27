"""把 MinerU 的结构化结果切成带页码和章节的文本块。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# *   单位是字符。同一章节的短段落会合并到 TARGET，任何一块都不超过 LIMIT。
TARGET = 800
LIMIT = 1200
# *   长段落切开时，后一块开头重复前一块末尾的完整句子，长度不超过 OVERLAP。
OVERLAP = 120

TITLES = {"doc_title", "paragraph_title", "title"}
# *   页眉、页脚和页码每页重复，不进入知识库。
SKIPPED = {"header", "footer", "page_header", "page_footer", "page_number"}
SENTENCE = re.compile(r".+?(?:[。！？!?；;\n]+|\.(?=\s)|$)", re.DOTALL)
# *   Markdown 表头下面的分隔行，如 | --- | :-: |。
RULE = re.compile(r"[\s|:-]*-[\s|:-]*")
# *   PDF 里拉开字距的标题会被识别成“第 四 章”，这里匹配汉字之间的空格。
# *   MinerU 常把“第八条 ……编制。”这样的整条条文认成标题。
CLAUSE = re.compile(r"第\s*[〇零一二三四五六七八九十百\d]+\s*条|.*[。；;，,]$", re.DOTALL)
# *   第一个标题之前的网址、发布单位等短文字并入后面的正文，不单独成块。
PREAMBLE = 200
HAN_GAP = re.compile(r"(?<=[\u4e00-\u9fff]) +(?=[\u4e00-\u9fff])")


@dataclass(frozen=True)
class Chunk:
    text: str
    # *   从 1 开始的页码。Word 没有固定分页，取 MinerU 给出的页序号。
    page_start: int
    page_end: int
    headings: tuple[str, ...]


def _notes(block: dict[str, Any], key: str) -> list[str]:
    return [note.get("content", "") for note in block.get(key) or [] if isinstance(note, dict)]


def _block_text(block: dict[str, Any]) -> str:
    parts = [*_notes(block, "captions"), block.get("content") or "", *_notes(block, "footnotes")]
    text = "\n".join(part.strip() for part in parts if part and part.strip())
    # 图片只留下说明文字，图片地址对检索没有意义。
    return re.sub(r"!\[[^\]]*\]\([^)]*\)", "", text).strip()


def _pack(pieces: list[str], limit: int) -> list[str]:
    """按顺序把小段拼到不超过 limit。单段仍然超长时按字符硬切。"""
    packed: list[str] = []
    current = ""
    for piece in pieces:
        while len(piece) > limit:
            if current:
                packed.append(current)
                current = ""
            packed.append(piece[:limit])
            piece = piece[limit:]
        if len(current) + len(piece) > limit:
            packed.append(current)
            current = ""
        current += piece
    if current.strip():
        packed.append(current)
    return packed


def _title(text: str) -> str:
    """字距被拉开的标题去掉空格。“第一章 休假”这类正常的单个空格保留。"""
    return HAN_GAP.sub("", text) if len(HAN_GAP.findall(text)) >= 3 else text


def _table_header(text: str) -> str | None:
    """取出表格的表头：Markdown 是前两行，HTML 是第一个 <tr>。"""
    if match := re.search(r"<tr\b.*?</tr>", text, re.DOTALL):
        return match[0]
    lines = text.splitlines()
    return "\n".join(lines[:2]) if len(lines) > 1 and RULE.fullmatch(lines[1]) else None


def _continue_table(header: str, text: str) -> str:
    """给跨页续表补上前一页的表头。续表自己的首行是数据，要还原成普通行。"""
    first = _table_header(text)
    if first is None or first == header or ("<tr" in first) != ("<tr" in header):
        return text
    if "<tr" in first:
        return text.replace(first, header + first, 1)
    if first.count("|") != header.count("|"):
        return text
    lines = text.splitlines()
    return "\n".join([header, lines[0], *lines[2:]])


def _join(before: str, after: str) -> str:
    """接上被分页断开的段落。两侧都是西文时补一个空格。"""
    space = " " if before[-1:].isascii() and after[:1].isascii() else ""
    return before + space + after


def _split_table(text: str) -> list[str] | None:
    """按行拆开长表格，每一段都带表头。不是表格时返回 None。"""
    if "</tr>" in text:
        start = text.find("<tr")
        head, body = text[:start], text[start:]
        *rows, tail = body.split("</tr>")
        rows = [row + "</tr>" for row in rows]
        header, close = head + rows[0], tail
    else:
        lines = text.splitlines(keepends=True)
        rule = next(
            (i for i, line in enumerate(lines) if RULE.fullmatch(line)),
            None,
        )
        if not rule or "|" not in lines[rule]:
            return None
        header, close = "".join(lines[: rule + 1]), ""
        rows = ["", *lines[rule + 1 :]]
    room = LIMIT - len(header) - len(close)
    #!   表头本身就占去大半时，重复表头会产生大量空块，改按普通文字切。
    if room < LIMIT // 3 or len(rows) < 2:
        return None
    return [header + part + close for part in _pack(rows[1:], room)]


def _split_long(text: str) -> list[str]:
    if len(text) <= LIMIT:
        return [text]
    if (table := _split_table(text)) is not None:
        return table
    parts = _pack(SENTENCE.findall(text), LIMIT - OVERLAP)
    result = parts[:1]
    for before, part in zip(parts, parts[1:], strict=False):
        tail = ""
        for sentence in reversed(SENTENCE.findall(before)):
            if len(tail) + len(sentence) > OVERLAP:
                break
            tail = sentence + tail
        result.append(tail + part)
    return result


def split_document(structured: dict[str, Any]) -> list[Chunk]:
    """按阅读顺序切片。遇到标题就开始新块，标题路径保存在 headings 里。"""
    chunks: list[Chunk] = []
    # *   当前位置的各级标题：级别、文字、所在页。
    path: list[tuple[int, str, int]] = []
    # *   path 里前多少级标题已经跟着某一块正文保存下来。
    used = 0
    buffer: list[str] = []
    pages: list[int] = []
    # *   上一个正文块的类型，以及最近一张表的表头，用来接上被分页断开的内容。
    previous = None
    header: str | None = None

    def flush() -> None:
        nonlocal used
        if buffer:
            text = "\n\n".join(buffer)
            chunks.append(Chunk(text, pages[0], pages[-1], tuple(title for _, title, _ in path)))
            used = len(path)
        buffer.clear()
        pages.clear()

    def leave(level: int) -> None:
        """离开同级和下级标题。其中没有正文的不会出现在任何一块里，要单独保存。"""
        nonlocal used
        kept = sum(depth < level for depth, _, _ in path)
        start = max(used, kept)
        if lost := path[start:]:
            text = "\n".join(title for _, title, _ in lost)
            above = tuple(title for _, title, _ in path[:start])
            chunks.append(Chunk(text, lost[0][2], lost[-1][2], above))
            used = kept
        used = min(used, kept)
        del path[kept:]

    for page in structured.get("pages") or []:
        number = int(page.get("page_idx", 0)) + 1
        for block in page.get("blocks") or []:
            kind = block.get("type")
            continued = block.get("continues_prev") is True and kind == previous
            if kind == "table" and (content := block.get("content")):
                if continued and header:
                    content = _continue_table(header, content)
                    block = {**block, "content": content}
                header = _table_header(content)
            text = _block_text(block)
            if not text or kind in SKIPPED:
                continue
            if kind in TITLES and CLAUSE.match(text):
                kind = "text"
            previous = kind
            if kind in TITLES:
                if path or sum(map(len, buffer)) > PREAMBLE:
                    flush()
                level = 0 if kind == "doc_title" else int(block.get("level") or 1)
                leave(level)
                path.append((level, _title(text), number))
                continue
            if continued and kind == "text" and buffer and len(buffer[-1]) + len(text) < LIMIT:
                buffer[-1] = _join(buffer[-1], text)
                pages.append(number)
                continue
            for part in _split_long(text):
                size = sum(map(len, buffer))
                opening = not chunks and size <= PREAMBLE
                if buffer and size + len(part) > (LIMIT if opening else TARGET):
                    flush()
                buffer.append(part)
                pages.append(number)
    flush()
    leave(-1)
    return chunks
