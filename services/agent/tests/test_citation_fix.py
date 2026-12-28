"""模型抄错引用编号时改成正确的，其他数字和文字不变。"""

import asyncio
import random

import pytest
from agent.citation_fix import correct, correct_citations

REFS = {"73fef0f3", "7800dd7e", "4913413d"}


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        ("工本费20元 [73fef5f3]。", "工本费20元 [73fef0f3]。"),
        ("少一位 [73fef0f]，多一位 [7800dd77e]", "少一位 [73fef0f3]，多一位 [7800dd7e]"),
        ("[1](#4913413b)", "[1](#4913413d)"),
        ("正确的不变 [7800dd7e][73fef0f3]", "正确的不变 [7800dd7e][73fef0f3]"),
        ("差得太多 [abcdef01]", "差得太多 [abcdef01]"),
        ("电话 027-67843672，日期 20261228", "电话 027-67843672，日期 20261228"),
        ("http://selfservice.scuec.edu.cn/", "http://selfservice.scuec.edu.cn/"),
    ],
)
def test_correct(written, expected):
    assert correct(written, REFS) == expected


def test_ambiguous_reference_is_left_alone():
    assert correct("[aaaaaaa1]", {"aaaaaaa2", "aaaaaaa3"}) == "[aaaaaaa1]"
    assert correct("[73fef5f3]", set()) == "[73fef5f3]"


def run(events):
    async def source():
        for event in events:
            yield event

    async def collect():
        return [event async for event in correct_citations(source())]

    return asyncio.run(collect())


def test_split_reference_is_corrected_without_losing_text():
    text = "补卡 20 元 [73fef5f3]，原卡作废 [7800dd7e]，见 IPv6 说明 4913413b"
    expected = "补卡 20 元 [73fef0f3]，原卡作废 [7800dd7e]，见 IPv6 说明 4913413d"
    cited = [("citation", {"ref_id": ref}) for ref in sorted(REFS)]
    rng = random.Random(0)
    for _ in range(200):
        cuts = sorted(rng.sample(range(1, len(text)), rng.randint(0, 20)))
        parts = [text[a:b] for a, b in zip([0, *cuts], [*cuts, None], strict=True)]
        tokens = [("token", {"text": part}) for part in parts]
        received = run([*cited, *tokens, ("checkpoint", {})])
        assert "".join(data["text"] for name, data in received if name == "token") == expected
        assert received[-1] == ("checkpoint", {})


def test_text_is_not_delayed_and_reset_drops_the_draft():
    assert run([("token", {"text": "真"}), ("token", {"text": "实"})]) == [
        ("token", {"text": "真"}),
        ("token", {"text": "实"}),
    ]
    assert run([("token", {"text": "查 abc"}), ("token_reset", {}), ("token", {"text": "好"})]) == [
        ("token", {"text": "查 "}),
        ("token_reset", {}),
        ("token", {"text": "好"}),
    ]
