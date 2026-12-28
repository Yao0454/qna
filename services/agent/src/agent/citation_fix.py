"""改正模型抄错的引用编号。

小模型抄写八位编号时偶尔会错一两个字符，网页找不到对应的来源，只能显示成一串编号。
"""

import re
from collections.abc import AsyncIterator, Collection
from contextlib import aclosing

from .activity import Event

# *   抄错时可能多一位或少一位。
CANDIDATE = re.compile(r"(?<![0-9A-Za-z])[0-9A-Za-z]{7,9}(?![0-9A-Za-z])")
# *   还没写完的编号或单词，等后面的文字到了再判断。
UNFINISHED = re.compile(r"[0-9A-Za-z]*\Z")
#!   两个随机编号几乎不可能只差两位以内，再放宽就可能把别的数字改掉。
MAX_DISTANCE = 2


def distance(left: str, right: str) -> int:
    """把一个字符串改成另一个，最少要增、删、换几个字符。"""
    row = list(range(len(right) + 1))
    for i, a in enumerate(left, 1):
        previous, row[0] = row[0], i
        for j, b in enumerate(right, 1):
            previous, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, previous + (a != b))
    return row[-1]


def correct(text: str, refs: Collection[str]) -> str:
    """把差一两个字符的编号换成本轮真实的编号。有两个同样接近时不改。"""

    def nearest(match: re.Match) -> str:
        word = match[0]
        if word in refs:
            return word
        ranked = sorted((distance(word.lower(), ref), ref) for ref in refs)
        if not ranked or ranked[0][0] > MAX_DISTANCE:
            return word
        if len(ranked) > 1 and ranked[1][0] == ranked[0][0]:
            return word
        return ranked[0][1]

    return CANDIDATE.sub(nearest, text)


async def correct_citations(events: AsyncIterator[Event]) -> AsyncIterator[Event]:
    """改正正文里的引用编号，其他事件原样转发。只暂存末尾没写完的编号，不影响逐字显示。"""
    refs: set[str] = set()
    held = ""
    async with aclosing(events) as source:
        async for name, payload in source:
            if name == "token":
                text = held + payload["text"]
                cut = UNFINISHED.search(text).start()
                ready, held = text[:cut], text[cut:]
                if ready:
                    yield "token", {**payload, "text": correct(ready, refs)}
                continue
            if name == "token_reset":
                held = ""
            elif held:
                yield "token", {"text": correct(held, refs)}
                held = ""
            if name == "citation":
                refs.add(payload["ref_id"])
            yield name, payload
    if held:
        yield "token", {"text": correct(held, refs)}
