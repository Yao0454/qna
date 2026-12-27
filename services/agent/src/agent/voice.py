"""语音对话的回答要求。只在调用模型时附在提问后面，不写进会话历史。"""

from langchain.agents.middleware import AgentMiddleware, ModelRequest
from langchain_core.messages import HumanMessage

# *   网页端为兼容旧后端，也会把同样的要求接在提问后面，用这个标记识别。
VOICE_MARK = "【语音对话要求】"
VOICE_INSTRUCTION = (
    "当前为语音对话模式。请像和同学面对面说话一样，直接给出核心答案，"
    "严禁使用 Markdown 列表、编号、括号注释或长篇大论。"
    "每次回复严格控制在 2~3 句、60 字以内，只保留最关键的结论（如地点、时间、人数、费用）；"
    "其余次要细节（如电话、长流程）用一句简短的追问收尾，例如‘需要预约电话的话可以告诉我’。"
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
