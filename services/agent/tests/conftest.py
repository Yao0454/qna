import pytest
from agent import server
from agent.safety import NORMAL


@pytest.fixture(autouse=True)
def normal_intent(monkeypatch):
    """测试里没有模型服务，安全分类默认放行。需要其他结果的测试自行替换。"""

    async def classify(text):
        return NORMAL

    monkeypatch.setattr(server, "classify", classify)
