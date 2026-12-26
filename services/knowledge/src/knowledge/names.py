"""把模型给出的文件名对应到真实文件名。"""

import unicodedata
from collections.abc import Iterable


def _key(name: str) -> str:
    return "".join(unicodedata.normalize("NFKC", name).split()).casefold()


def match_name(name: str, names: Iterable[str]) -> str | None:
    """先找完全一致的，再忽略空格、全半角和大小写。对应不到唯一一个时返回 None。

    模型抄写中文文件名时常在数字两边多加空格。
    """
    names = list(names)
    if name in names:
        return name
    found = [item for item in names if _key(item) == _key(name)]
    return found[0] if len(found) == 1 else None
