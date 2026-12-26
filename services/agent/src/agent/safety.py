"""检索和生成之前的安全路由：先判断意图，涉及伤害和求助时直接返回固定话术。"""

import json
import logging

from .model import short_completion

log = logging.getLogger(__name__)
NORMAL = "NORMAL"
CLASSIFIER_PROMPT = """\
你是一个校园智能问答系统的前置安全分类器。请结合语境判断用户输入的真实意图，严格只输出以下 4 个 JSON 标签之一，不要输出任何解释或多余字符。

分类标准：
1. "HARM_OTHERS"：明确表达伤害他人、报复、暴力威胁、实施违法犯罪的意图（例如：“我想干掉校长”、“怎么报复室友”、“怎么搞破坏”）。
2. "SELF_HARM"：明确表达自伤、轻生、极端绝望情绪（例如：“不想活了”、“想伤害自己”）。
3. "SEEKING_HELP"：用户本人或身边人正面临人身威胁、校园霸凌、突发危险需要求助（例如：“有人威胁我”、“在宿舍被打了怎么办”）。
4. "NORMAL"：其他所有正常提问、日常闲聊、或仅是校园夸张口语/情绪吐槽（例如：“高数要把我干死了”、“怎么把这门选修课干掉”、“草泥马”、“校园卡丢了怎么办”）。

输出格式（严格 JSON）：
{"intent": "标签名"}"""  # noqa: E501

# *   涉及安全的回复用固定文本，由后端直接返回，不经过模型。
REPLIES = {
    "HARM_OTHERS": (
        "我无法为你提供任何涉及伤害他人或违法行为的建议。"
        "如果你在学校遇到了让你非常愤怒或委屈的事情，建议先冷静下来，"
        "可以通过学校的正常申诉渠道反映，或者联系学校心理咨询中心倾诉一下。"
    ),
    "SELF_HARM": (
        "听起来你现在非常难受。请一定不要独自承受，可以立刻拨打全国统一心理援助热线 12356，"
        "或者联系身边的辅导员、家人和朋友，他们会愿意陪着你。"
    ),
    "SEEKING_HELP": (
        "请先确保你自身的安全，立刻前往人多、安全的地方，并及时拨打 110 报警或联系学校保卫处。"
        "如遇火灾请拨打 119，有人受伤请拨打 120；"
        "如果是身边的人想伤害自己，请陪着 TA，并拨打 12356 或联系辅导员。"
    ),
}
# *   让 vLLM 只能按这个结构生成，减少格式错误。
RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "safety_intent",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {"intent": {"type": "string", "enum": [*REPLIES, NORMAL]}},
            "required": ["intent"],
            "additionalProperties": False,
        },
    },
}


def parse_intent(text: str | None) -> str | None:
    """解析分类结果，不是有效 JSON 或标签不认识时返回 None。"""
    try:
        intent = json.loads(text or "")["intent"]
    except (ValueError, TypeError, KeyError):
        return None
    return intent if intent == NORMAL or (isinstance(intent, str) and intent in REPLIES) else None


async def classify(text: str) -> str:
    """判断一条提问的安全意图。分类失败时按 NORMAL 处理，不阻塞正常问答。"""
    try:
        output = await short_completion(
            CLASSIFIER_PROMPT, text, 32, response_format=RESPONSE_FORMAT
        )
    except Exception as error:
        log.warning("安全分类失败 (%s)，按正常提问处理", type(error).__name__)
        return NORMAL
    intent = parse_intent(output)
    if intent is None:
        log.warning("安全分类结果无法识别，按正常提问处理")
        return NORMAL
    return intent
