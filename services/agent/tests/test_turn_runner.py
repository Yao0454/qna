import asyncio
import sqlite3
from uuid import uuid4

import httpx
import pytest
from agent import server
from agent.turn_runner import TurnRunner


async def collect(manager, run_id="r"):
    async with asyncio.timeout(2):
        return [event async for event in manager.stream(run_id)]


async def endless(_, ctx):
    ctx.emit("message_start", {})
    await asyncio.Event().wait()


async def started(manager):
    await manager.create("r", {}, endless)
    async for _ in manager.stream("r"):
        return


def test_replay_is_idempotent_and_run_ids_are_single_use(tmp_path):
    async def worker(request, ctx):
        ctx.emit("message_start", {})
        ctx.emit("done", {"result": request["question"]})

    async def scenario():
        manager = TurnRunner(tmp_path / "runs.sqlite")
        await manager.create("r", {"question": "q1"}, worker)
        events = await collect(manager)
        assert events == [("message_start", {}), ("done", {"result": "q1"})]
        await manager.create("r", {"question": "q1"}, worker)
        assert await collect(manager) == events
        with pytest.raises(ValueError):
            await manager.create("r", {"question": "q2"}, worker)
        await manager.shutdown()

    asyncio.run(scenario())


def test_stop_running_request_and_replay_terminal(tmp_path):
    async def scenario():
        manager = TurnRunner(tmp_path / "runs.sqlite")
        await started(manager)
        manager.stop("r")
        manager.stop("r")
        events = await collect(manager)
        assert [name for name, _ in events] == ["message_start", "error"]
        assert events[-1][1]["code"] == "STOPPED" and not manager.tasks
        with pytest.raises(KeyError):
            manager.stop("unknown")
        await manager.shutdown()

    asyncio.run(scenario())


def test_service_restart_marks_interrupted_execution_retryable(tmp_path):
    async def scenario():
        path = tmp_path / "runs.sqlite"
        first = TurnRunner(path)
        await started(first)
        await first.shutdown()
        second = TurnRunner(path)
        second.recover()
        events = await collect(second)
        assert events[0] == ("message_start", {})
        assert events[-1][1]["code"] == "RUN_INTERRUPTED"
        await second.shutdown()

    asyncio.run(scenario())


def test_database_from_before_modes_were_removed_still_works(tmp_path):
    path = tmp_path / "runs.sqlite"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE runs (id TEXT PRIMARY KEY, request TEXT NOT NULL, phase TEXT NOT NULL,"
            " offer TEXT, deadline REAL, choice TEXT)"
        )
        db.execute("INSERT INTO runs VALUES ('old', '{}', 'waiting', 'qa', 1, NULL)")

    async def scenario():
        manager = TurnRunner(path)
        manager.recover()
        assert (await collect(manager, "old"))[-1][1]["code"] == "RUN_INTERRUPTED"
        await started(manager)
        await manager.shutdown()

    asyncio.run(scenario())


def test_http_run_replays_and_stops(tmp_path, monkeypatch):
    async def answer(request, trace, *, started):
        yield "token", {"text": "测试回复"}
        if request.messages[-1].content == "一直运行":
            await asyncio.Event().wait()
        yield "done", {"message_id": trace}

    monkeypatch.setattr(server, "DATA_DIR", tmp_path)
    monkeypatch.setattr(server, "answer_events", answer)

    async def scenario():
        transport = httpx.ASGITransport(app=server.app)
        async with (
            server.lifespan(server.app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
            asyncio.timeout(4),
        ):

            def post(run_id, text):
                message = {"role": "user", "content": text}
                return client.post("/api/assistant", json={"run_id": run_id, "messages": [message]})

            first, second = uuid4().hex, uuid4().hex
            result = await post(first, "查询")
            assert "event: done" in result.text
            assert (await client.get(f"/api/assistant/runs/{first}/events")).text == result.text

            running = asyncio.create_task(post(second, "一直运行"))
            while not server.app.state.runs.exists(second):
                await asyncio.sleep(0)
            assert (await client.post(f"/api/assistant/runs/{second}/stop")).status_code == 200
            assert "STOPPED" in (await running).text
            assert (await client.post(f"/api/assistant/runs/{'0' * 32}/stop")).status_code == 404

    asyncio.run(scenario())
