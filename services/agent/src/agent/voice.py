"""语音和文字对话各自的回答要求。只在调用模型时附在提问后面，不写进会话历史。"""

import re

from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain_core.messages import HumanMessage, ToolMessage

from .model import NO_THINKING

# *   学校的大部分服务集中在这里办理，资料没有写具体位置时都指向它。
SERVICE_CENTER = "行政楼一楼一站式师生服务中心"

# *   旧版网页会把同样的要求接在提问后面，用这个标记识别。
VOICE_MARK = "【语音对话要求】"
VOICE_INSTRUCTION = (
    "这是语音对话，你的回答会直接念给用户听。像熟悉情况的学姐当面回答同学那样说话，自然、亲切，不要像念通知。"
    f"大前提：学校的大部分服务都在{SERVICE_CENTER}办理。资料只写了部门或服务点、没写在哪栋楼时，要说出这个地点，例如“去{SERVICE_CENTER}找卡务部”；资料写了具体楼栋房间的，照资料说。"
    f"先看资料有没有直接写到用户问的事。没有写到时，整个回答只有这一句：“这个我暂时没查到，可以到{SERVICE_CENTER}问问。”"
    "这时不能说可以、不可以、能或者不能，因为没查到不等于不允许。"
    "名称相近或账号相同的系统不是同一个，例如用户问怎么登录信息门户，资料只写了用信息门户的账号登录校园网，就是没有写到。"
    "写到了就先说答案；还写了和这个问题直接有关的要求时，再补一句；没有就不补。一共两到三句，80 字以内。"
    "用日常口语和短句，前后句子自然接上，可以用“先”“然后”“另外”这类词。"
    "时间、金额写成说话的样子，例如“晚上十一点半”“早上六点”“二十块钱”；电话号码照写数字。"
    "不要用列表、编号、括号和引用标记，也不要念文件名。网址不念，只说网站或系统的名字。"
    "只说资料里明确写到的内容，不要自己加建议、提醒或原因，证件、设备等名称照资料的说法。没写到的细节直接略过，不要说“资料里没写”。"
    f"一件事的办法不能说成另一件事的办法。例如资料只写了去哪里补卡，就说先尽快挂失，再带证件去{SERVICE_CENTER}补卡，不能说去那里挂失。"
    "说完就停，不要用“需要的话可以告诉我”“需要我帮你查吗”这类话结尾。"
)

# *   语音不思考，容易把相近的系统当成同一个，查到资料后再提醒一次。
VOICE_CHECK = (
    "【回答前核对】以上资料有没有直接写到用户问的那件事？名称相近或账号相同的系统不是同一个："
    "资料只写了用甲系统的账号登录乙系统时，用户问怎么登录甲系统，就是没有写到。"
    f"没有写到时只回答：“这个我暂时没查到，可以到{SERVICE_CENTER}问问。”"
    f"写到了，但只说去某个部门或服务点、没写哪栋楼时，要告诉用户是在{SERVICE_CENTER}。"
)

# *   文字对话的要求附在检索结果后面。写在系统提示词里时，小模型常漏掉费用和地点；
# *   接在用户的话后面时，它会把要求当成用户说的话来回应。
TEXT_NOTE = f"""\
【回答要求】用用户提问的语言回答。前面较短的回答可能来自语音对话，不要沿用它们的长度和结论。
先核对名称：用户问的是哪个系统、业务或物品，资料里讲的是不是同一个。名称相近、账号相同或用途类似的，都不是同一个。\
例如资料写“用信息门户的账号密码登录校园网”，讲的是怎么登录校园网，不是怎么登录信息门户，不能拿来回答“怎么登录信息门户”。\
只有别的系统的资料时，按第五类回答。\
资料里有同名的业务时，用户问的就是它，直接回答，不要反问。\
例如问停机保号、资料里有校园网停机保号，就只讲校园网的。
再判断用户问的是哪一类，按对应的写法回答。

一、怎么办、怎么办理、怎么使用：写成完整的办事说明，让用户看完不用再去翻原文。
- 开头用两三句话概括怎么办，写明依据的文件名，有条款号时写出条款号。
- 接着用“## 办理步骤”按先后顺序写成 1. 2. 3. 的编号列表。每一步先用加粗的几个字概括动作，例如“**挂失**”“**补办新卡**”，\
再用一到三句话写清资料里这一步的做法、地点或渠道、条件，以及不这样做的后果。东西丢失时第一步是挂失。\
资料只要求做某一步、没有写怎么做时，只写要做这一步和相关要求，不要从别的内容里找一个渠道填上，也不要说明没有写。
- 其余内容按资料实际写到的分小标题，例如材料与费用、地点与联系方式、注意事项。\
有效期、密码、例外情况、责任由谁承担等和这件事直接有关的规定都要写。步骤里写过的内容不再重复。

二、有什么规定、讲了什么、怎么收费：开头概括并写明依据的文件，再按资料内容分小标题展开，每一点写成完整的句子。

三、只问时间、金额、地点、电话等一个事实：写成一小段，写明答案、适用对象、例外情况和依据的文件，不分小标题。

四、用户要求简短：按用户的要求写。

五、用户问的事完全没有查到：只回答一句“这个问题我暂时没查到，可以到{SERVICE_CENTER}咨询”，不要说知识库或资料里没有收录什么。不能因此说成允许或不允许，不要拿不相关的资料凑篇幅。

内容必须准确：
- 只写以上资料里明确写到的内容，篇幅由资料决定，不用常识补充，不推测。\
资料没有提到费用时，不能写成免费或无需缴费。\
“首张卡免工本费”只指第一次办卡，不能写成补卡免费。
- 一件事的办理方式不能套用到另一件事上。例如资料写“可通过圈存机、网站、电话等方式修改密码”，这些就只是修改密码的方式，不能写成挂失的方式。
- 不同文件或条款对同一类事情各有规定时，分别写清各自适用的情况，不能把一条里的时限、金额和另一条里的部门、对象拼成一句。\
例如一份文件规定甲类事件一小时内报 A 部门，另一份只规定乙类事件报 B 部门，就不能写成一小时内报 B 部门。
- 资料只针对某一类人或某一项业务时，要照实写明，不能写成所有人都适用。\
例如资料只写了教工办副卡的地点，就写“教工办理副卡在某处”，写明是教工。
- 金额、房间号、电话和网址照抄原文。
- 办事地点：学校的大部分服务都在{SERVICE_CENTER}办理。资料只写了部门或服务点名称、没有写哪栋楼哪个房间时，必须补上这个地点。\
例如资料写“到卡务部服务点办理”，就写“到{SERVICE_CENTER}的卡务部服务点办理”，第一次提到时就写全，后面仍抄资料的引用标记。\
资料写了楼栋房间，或写明网上、自助终端办理的，照资料写；只给教工的房间号不能告诉学生。\
不要编造服务中心的窗口号、电话和开放时间，也不要说明这个地点的出处。
- 只讲查到的内容。没查到的地点、电话、费用等细节直接略过，不要罗列缺了什么，不要写“资料没有写”“资料中未提及”“未收录”这类话，也不要为此单列一节或放在开头、结尾。\
查到了用户问的事就直接回答，不要另外提一种用户没问的情况再说它没有查到。\
用户专门问的那一项没查到时，才用一句话说这一项暂时没查到。
- 每个写到资料内容的句子和列表项，末尾都要抄上它所在片段的引用标记，只用一层方括号，步骤和注意事项也一样。
- 除了服务中心这个地点，写不出引用标记的句子就是资料里没有的内容，整条删掉。\
例如资料只说要报告、没有说报告里写什么，就不能写“报告时应提供时间、影响范围等信息”，也不要单列“上报内容”。
用专业、平实的书面语，不用语气词和表情符号，不要反问用户要不要帮忙查。
查到哪一种就直接写哪一种的办法，不要反问用户问的是哪一种，也不要提资料里没有的另一种。"""
# *   小模型常查一次就作答，第一次检索后单独提醒它补查。
SEARCH_AGAIN = """

【补充检索】这是本轮第一次检索。用户问怎么办或怎么办理时，先不要回答：\
找出以上资料还没有写清的一项，例如具体地点、联系电话、费用、办理方式或前置条件，\
针对它换一个问法再检索一次，然后把两次的资料合起来回答。其他问题资料足够时直接回答。"""


# *   英文名称，例如 WebVPN、eduroam。中文没有词的边界，靠上面的规则核对。
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{2,}")


def unseen_names(request: ModelRequest) -> str:
    """用户问到的英文名称在本轮资料里一次都没出现时，提醒模型不要拿相近的内容代替。"""
    found = ""
    for message in reversed(request.messages):
        if isinstance(message, HumanMessage):
            names = dict.fromkeys(NAME.findall(spoken_question(message.text)))
            break
        # *   结果开头会重复查询词，只看资料片段。
        if isinstance(message, ToolMessage) and message.name == "search_knowledge":
            found += message.text.partition('"passages"')[2].lower()
    else:
        return ""
    missing = [name for name in names if name.lower() not in found]
    if not found or not missing:
        return ""
    return (
        f"\n\n【名称核对】以上资料里没有出现“{'、'.join(missing)}”，讲的是别的系统或业务，"
        "不能当成它的使用方法、地址或账号来回答。"
    )


def spoken_question(content: str) -> str:
    """去掉网页端附加的要求，只留用户说的话。安全分类和会话历史都用它。"""
    return content.partition(VOICE_MARK)[0].strip() or content


def after_search(request: ModelRequest, note: str) -> ModelRequest:
    """最后一条消息是检索结果时，把提醒接在它后面，图状态保持不变。"""
    last = request.messages[-1]
    if not note or not isinstance(last, ToolMessage) or last.name != "search_knowledge":
        return request
    content = (
        f"{last.content}\n\n{note}"
        if isinstance(last.content, str)
        else [*last.content, {"type": "text", "text": note}]
    )
    return request.override(
        messages=[*request.messages[:-1], last.model_copy(update={"content": content})]
    )


class VoiceMiddleware(AgentMiddleware):
    """把语音要求临时接在本轮提问后面，并关掉思考让朗读尽早开始。

    图状态保持不变，不影响之后的文字对话。
    """

    def with_instruction(self, request: ModelRequest) -> ModelRequest:
        request = after_search(request, VOICE_CHECK + unseen_names(request))
        messages = list(request.messages)
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if isinstance(message, HumanMessage):
                if isinstance(message.content, str):
                    content = f"{message.content}\n\n{VOICE_MARK}{VOICE_INSTRUCTION}"
                    messages[index] = message.model_copy(update={"content": content})
                break
        settings = {**request.model_settings, "extra_body": NO_THINKING}
        return request.override(messages=messages, model_settings=settings)

    def wrap_model_call(self, request, handler):
        return handler(self.with_instruction(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.with_instruction(request))


class CompleteAnswerMiddleware(AgentMiddleware):
    """文字对话查到资料后，提醒模型把办事需要的信息写全。只改发给模型的内容。"""

    @staticmethod
    def searches(request: ModelRequest) -> int:
        """本轮已经检索了几次。"""
        count = 0
        for message in reversed(request.messages):
            if isinstance(message, HumanMessage):
                break
            count += isinstance(message, ToolMessage) and message.name == "search_knowledge"
        return count

    def with_note(self, request: ModelRequest) -> ModelRequest:
        # *   寒暄等不查资料的回复没有要核对的内容，不用思考。
        if getattr(request.messages[-1], "name", None) == "reply_without_lookup":
            settings = {**request.model_settings, "extra_body": NO_THINKING}
            return request.override(model_settings=settings)
        note = TEXT_NOTE if self.searches(request) > 1 else TEXT_NOTE + SEARCH_AGAIN
        return after_search(request, note + unseen_names(request))

    def wrap_model_call(self, request, handler):
        return handler(self.with_note(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.with_note(request))
