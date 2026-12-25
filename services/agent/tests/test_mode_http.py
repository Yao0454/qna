"""通过工作台 HTTP 入口验证每轮选择、确认和断线重放。"""

import asyncio
import json
from uuid import uuid4

import httpx
import pytest
from agent import server
from agent.router import IntentDecision, RouteResult


@pytest.mark.parametrize(
    ("mode", "automatic", "retry", "choice", "expected", "classified"),
    [
        ("qa", False, None, None, "qa", False),
        ("default", True, None, None, "qa", True),
        ("default", False, "default", None, "default", False),
        ("default", False, None, "continue", "qa", True),
        ("default", False, None, "stay", "default", True),
    ],
)
def test_mode_request(tmp_path, monkeypatch, mode, automatic, retry, choice, expected, classified):
    calls = []

    async def classify(*args, **kwargs):
        calls.append("router")
        return RouteResult(decision=IntentDecision(intent="qa"))

    async def answer(request, trace, *, turn_mode, started):
        calls.append(turn_mode)
        yield "token", {"text": "测试回复"}
        yield "done", {"message_id": trace}

    monkeypatch.setattr(server, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server, "route_turn", classify)
    monkeypatch.setattr(server, "answer_events", answer)

    async def run():
        rid = uuid4().hex
        url = f"/api/assistant/runs/{rid}"
        async with (
            server.lifespan(server.app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=server.app), base_url="http://test"
            ) as client,
            asyncio.timeout(4),
        ):
            response = asyncio.create_task(
                client.post(
                    "/api/assistant",
                    json={
                        "messages": [{"role": "user", "content": "查询资料"}],
                        "run_id": rid,
                        "mode": mode,
                        "auto_route": automatic,
                        "retry_mode": retry,
                    },
                )
            )
            if choice:
                while not server.app.state.runs.exists(rid):
                    await asyncio.sleep(0)
                async for name, _ in server.app.state.runs.stream(rid):
                    if name == "route_offer":
                        break
                assert (
                    await client.post(url + "/decision", json={"choice": choice})
                ).status_code == 200
            result = await response
            assert result.status_code == 200
            frames = [frame.splitlines() for frame in result.text.strip().split("\n\n")]
            selected = [
                json.loads(data[6:])["mode"]
                for name, data in frames
                if name == "event: mode_selected"
            ]
            assert selected == [expected]
            assert (await client.get(url + "/events")).text == result.text
            assert calls == (["router"] if classified else []) + [expected]

    asyncio.run(run())
