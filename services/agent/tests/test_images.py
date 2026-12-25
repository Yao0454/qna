import base64
from contextlib import asynccontextmanager
from io import BytesIO

import pytest
from agent import server
from agent.images import IMAGE_PROMPT
from fastapi.testclient import TestClient
from PIL import Image


def image_request(text):
    buf = BytesIO()
    Image.new("RGB", (2, 2), "blue").save(buf, format="PNG")
    encoded = base64.b64encode(buf.getvalue()).decode("ascii")
    return {
        "messages": [{"role": "user", "content": text}],
        "image": {"name": "sample.png", "data_url": "data:image/png;base64," + encoded},
    }


def test_image_only_on_text_model_does_not_request_visual_analysis(monkeypatch):
    monkeypatch.delenv("QNA_MODEL_SUPPORTS_IMAGES", raising=False)
    result = TestClient(server.app).post("/api/assistant", json=image_request(IMAGE_PROMPT))
    assert result.status_code == 200
    assert '"image_input": "text_only"' in result.text and "图片已收到" in result.text
    assert "event: done" in result.text and "event: error" not in result.text


def test_image_only_receipt_replays_in_a_routed_thread(monkeypatch, tmp_path):
    monkeypatch.delenv("QNA_MODEL_SUPPORTS_IMAGES", raising=False)
    monkeypatch.setattr(server, "DATA_DIR", tmp_path)
    body = {**image_request(IMAGE_PROMPT), "run_id": "a" * 32, "thread_id": "b" * 32}
    with TestClient(server.app) as client:
        result = client.post("/api/assistant", json=body)
        assert result.status_code == 200
        assert '"image_receipt": true' in result.text and "event: error" not in result.text
        assert client.get(f"/api/assistant/runs/{body['run_id']}/events").text == result.text


@pytest.mark.parametrize("vision", [True, False])
def test_image_delivery_uses_configured_model_capability(monkeypatch, vision):
    monkeypatch.setenv("QNA_MODEL_SUPPORTS_IMAGES", str(vision))
    body = image_request("请查资料")
    seen = []

    @asynccontextmanager
    async def connect(**kwargs):
        yield object()

    async def events(graph, messages, *, parent_checkpoint_id=None):
        seen.append(messages[-1]["content"])
        yield "token", {"text": "回答"}

    monkeypatch.setattr(server, "open_agent_for_user", connect)
    monkeypatch.setattr(server, "graph_events", events)
    result = TestClient(server.app).post("/api/assistant", json=body)
    assert "event: done" in result.text
    if vision:
        assert seen[0] == [
            {"type": "text", "text": "请查资料"},
            {"type": "image_url", "image_url": {"url": body["image"]["data_url"]}},
        ]
    else:
        assert "请查资料" in seen[0] and "data:image" not in seen[0]


def test_image_content_must_match_declared_format():
    body = image_request(IMAGE_PROMPT)
    body["image"]["data_url"] = body["image"]["data_url"].replace("image/png", "image/jpeg")
    response = TestClient(server.app).post("/api/assistant", json=body)
    assert response.status_code == 422 and "图片" in response.json()["error"]
    assert body["image"]["data_url"] not in response.text
