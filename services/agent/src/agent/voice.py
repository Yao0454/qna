"""语音和文字对话各自的回答要求。只在调用模型时附在提问后面，不写进会话历史。"""

from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain_core.messages import HumanMessage, ToolMessage

# *   旧版网页会把同样的要求接在提问后面，用这个标记识别。
VOICE_MARK = "【语音对话要求】"
VOICE_INSTRUCTION = (
    "当前为语音对话模式。请像和同学面对面说话一样，直接给出核心答案，"
    "严禁使用 Markdown 列表、编号、括号注释或长篇大论。"
    "每次回复严格控制在 2~3 句、60 字以内，只保留最关键的结论（如地点、时间、人数、费用）；"
    "其余次要细节（如电话、长流程）用一句简短的追问收尾，例如‘需要预约电话的话可以告诉我’。"
)

# *   文字对话的要求附在检索结果后面。写在系统提示词里时，小模型常漏掉费用和地点；
# *   接在用户的话后面时，它会把要求当成用户说的话来回应。
TEXT_NOTE = (
    "【回答要求】用用户提问的语言回答。前面较短的回答可能来自语音对话，不要沿用它们的长度和结论。"
    "用户问怎么办、怎么办理时，按顺序写清先做什么、去哪里、带什么、多少钱、联系谁，"
    "金额、房间号和电话写具体数字。以上资料缺哪一项，就先单独查那一项再回答；"
    "查过仍然没有的，最后用一句话说明资料里没有写。不要反问用户要不要帮忙查。"
    "用户只问一个事实，或要求简短时，直接简短回答。"
)


def spoken_question(content: str) -> str:
    """去掉网页端附加的要求，只留用户说的话。安全分类和会话历史都用它。"""
    return content.partition(VOICE_MARK)[0].strip() or content


class VoiceMiddleware(AgentMiddleware):
    """把语音要求临时接在本轮提问后面，图状态保持不变，不影响之后的文字对话。"""

    def with_instruction(self, request: ModelRequest) -> ModelRequest:
        messages = list(request.messages)
        for index in range(len(messages) - 1, -1, -1):
            message = messages[index]
            if isinstance(message, HumanMessage):
                if isinstance(message.content, str):
                    content = f"{message.content}\n\n{VOICE_MARK}{VOICE_INSTRUCTION}"
                    messages[index] = message.model_copy(update={"content": content})
                break
        return request.override(messages=messages)

    def wrap_model_call(self, request, handler):
        return handler(self.with_instruction(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.with_instruction(request))


class CompleteAnswerMiddleware(AgentMiddleware):
    """文字对话查到资料后，提醒模型把办事需要的信息写全。只改发给模型的内容。"""

    def with_note(self, request: ModelRequest) -> ModelRequest:
        last = request.messages[-1]
        if not isinstance(last, ToolMessage) or last.name != "search_knowledge":
            return request
        content = (
            f"{last.content}\n\n{TEXT_NOTE}"
            if isinstance(last.content, str)
            else [*last.content, {"type": "text", "text": TEXT_NOTE}]
        )
        return request.override(
            messages=[*request.messages[:-1], last.model_copy(update={"content": content})]
        )

    def wrap_model_call(self, request, handler):
        return handler(self.with_note(request))

    async def awrap_model_call(self, request, handler):
        return await handler(self.with_note(request))
