"""边栏标题由模型概括，结果不合格或模型不可用时不返回标题。"""

import pytest
from agent import server, titles
from fastapi.testclient import TestClient


@pytest.mark.parametrize(
    ("output", "title"),
    [
        ("校园卡补办流程", "校园卡补办流程"),
        ("标题：“无线网名称”。", "无线网名称"),
        ("—", None),
        ("", None),
        (None, None),
        ("第一行\n第二行", None),
        ("这是一个写得实在太长太长根本不像标题的完整句子", None),
        (ConnectionError(), None),
    ],
)
def test_title_is_cleaned_or_omitted(monkeypatch, output, title):
    seen = []

    async def completion(system, content, max_tokens):
        seen.append(content)
        if isinstance(output, Exception):
            raise output
        return output

    monkeypatch.setattr(titles, "short_completion", completion)
    messages = [
        {"role": "user", "content": "补卡多少钱？"},
        {"role": "assistant", "content": "20 元 [f7d40a48]。" + "长" * 999},
    ]
    response = TestClient(server.app).post("/api/assistant/title", json={"messages": messages})
    assert response.status_code == 200 and response.json() == {"title": title}
    assert seen[0].startswith("用户：补卡多少钱？\n助手：20 元。") and len(seen[0]) < 330


def test_empty_title_request_is_rejected():
    response = TestClient(server.app).post("/api/assistant/title", json={"messages": []})
    assert response.status_code == 422
