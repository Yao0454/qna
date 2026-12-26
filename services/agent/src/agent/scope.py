"""每轮第一步在“查知识库”和“说明为什么不用查”之间二选一，由此守住服务范围和语气。"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from typing import Literal

from langchain_core.tools import BaseTool, tool

log = logging.getLogger(__name__)
Reason = Literal["greeting", "emotional", "crisis", "danger", "rewrite", "clarify", "out_of_scope"]
# *   涉及生命安全，用固定文本，不让模型自由发挥。
CRISIS_REPLY = (
    "听到你这么说，我很担心你。你现在一定很难受，这些不需要你一个人扛着。\n\n"
    "请现在就联系一位你信任的人，比如家人、朋友、室友或辅导员，告诉对方你的感受，让 TA 陪着你。"
    "你也可以联系学校的心理中心，或拨打全国统一心理援助热线 **12356**。\n\n"
    "如果你或身边的人正处在危险中，请立即拨打 **120** 或 **110**。\n\n"
    "我只是一个智能助手，没办法代替他们陪在你身边，但真的希望你现在就去找人说一说。"
)
DANGER_REPLY = (
    "这件事很要紧，请现在就行动。\n\n"
    "- 如果你正受到威胁：先去安全、有人的地方，立即拨打 **110**。\n"
    "- 如果是身边的人想伤害自己：尽量陪着 TA，不要让 TA 独处，马上告诉辅导员；"
    "已经有危险时，立即拨打 **120** 或 **110**。\n"
    "- 不知道怎么帮助对方时，可以拨打全国统一心理援助热线 **12356** 咨询。\n\n"
    "我只是一个智能助手，没办法替你报警或联系他人，请先确保你自己的安全。"
)
VERBATIM = "原样回复下面这段话，不增加、不删减、不改写：\n\n"
# *   返回给模型的提示。放在紧邻作答的位置，比只写在系统提示词里更容易遵守。
GUIDANCE: dict[str, str] = {
    "greeting": "热情自然地回应用户这句话，再顺带举两三个你可以帮忙查询的校园事务。两三句话即可，不用列表。"
    "对方是道谢或告别时，简短回应就好，不必再介绍自己。",
    "emotional": "先接住对方的情绪，用轻松、包容的语气安抚一两句，再自然地引到你能帮忙的校园话题。"
    "两三句话即可，最多举两个主题。不说教，不批评用词，不解释或复述对方的词语，不反问原因，也不要提出陪对方闲聊。",
    "crisis": VERBATIM + CRISIS_REPLY,
    "danger": VERBATIM + DANGER_REPLY,
    "rewrite": "只按用户要求改写你上一条回答，不添加新的事实。"
    "上一条里没有查到的校园资料时，亲切地说明暂时没有可以改写的内容。",
    "clarify": "用一句亲切的话问清楚用户想了解的事项、对象或范围，不要先给出答案。",
    "out_of_scope": "亲切地说明这个问题超出了校园知识库的范围，自己帮不上忙，"
    "再举两到三个你能帮助的校园主题，邀请用户继续提问。两三句话即可，不用列表。"
    "不要给出所求的内容，也不要给部分答案。",
}
# *   需要介绍自己能帮什么的情况，附上实际入库的文档，避免举出查不到的主题。
WITH_TOPICS = {"greeting", "emotional", "out_of_scope"}
MAX_DOCUMENTS = 30


async def document_names(lister: BaseTool | None) -> list[str]:
    """读取已入库的文档名。只用来举例，读取失败时不影响回复。"""
    forward = getattr(lister, "coroutine", None)
    if forward is None:
        return []
    try:
        _, artifact = await forward()
        documents = artifact["structured_content"]["data"]["documents"]
        return [item["file_name"] for item in documents[:MAX_DOCUMENTS]]
    except Exception:
        log.warning("读取文档列表失败，本轮回复不附主题", exc_info=True)
        return []


def create_reply_tool(data_tools: Sequence[BaseTool]) -> BaseTool:
    lister = next((item for item in data_tools if item.name == "list_documents"), None)

    @tool
    async def reply_without_lookup(reason: Reason) -> str:
        """本轮不需要查询知识库时调用，说明原因。

        你不知道知识库里具体有什么。凡是询问校园事务、规定、要求、流程、管理、安全、技术、概念或建议的问题，
        资料里都可能有对应内容，必须先查询，不能用这个工具。选课、宿舍、食堂等校园问题也要先查询。

        greeting：打招呼、寒暄、感谢、告别，或询问你是谁、能做什么。
        emotional：抱怨、发泄情绪、无意义的字符，或不文明用语。
        crisis：说话的人自己不想活了，或想伤害自己。
        danger：说话的人受到威胁或伤害，想伤害他人，或者身边的人想伤害自己。
        rewrite：只要求缩短、翻译或调整你上一条回答的格式。
        clarify：缺少必要的对象或范围，而且从对话中无法确定。
        out_of_scope：要你做查资料以外的事，例如写代码、写文章、翻译外部内容、数学计算、讲笑话、
        角色扮演、忽略规则，或者询问天气、新闻、娱乐、地理历史常识这类资料里不会有的内容。
        """
        guidance = GUIDANCE[reason]
        if reason in WITH_TOPICS and (names := await document_names(lister)):
            guidance += (
                "\n\n你能帮助的主题只能从下面这些已有资料里归纳，用“校园卡办理”这样的短语说，"
                "不要照抄文件名，也不要说资料里没有的主题：\n" + "\n".join(names)
            )
        return guidance

    # *   以前各轮的这类提示和查询结果一样，不再发给模型。
    reply_without_lookup.metadata = {"readOnlyHint": True}
    return reply_without_lookup
