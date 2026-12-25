import asyncio
import time

import pytest
from agent.turn_runner import TurnRunner


async def offered(manager, worker, run_id="r"):
    await manager.create(run_id, {"question": "q1"}, worker)
    async with asyncio.timeout(2):
        async for name, payload in manager.stream(run_id):
            if name == "route_offer":
                return payload
    raise AssertionError("Missing route_offer")


async def worker(request, ctx):
    ctx.emit("message_start", {})
    mode = await ctx.offer(ctx.restored_offer or "qa")
    ctx.emit("mode_selected", {"mode": mode})
    ctx.emit("done", {"result": request["question"]})


async def collect(manager, run_id="r"):
    async with asyncio.timeout(2):
        return [event async for event in manager.stream(run_id)]


def test_decision_is_single_use_and_replay_is_idempotent(tmp_path):
    async def scenario():
        manager = TurnRunner(tmp_path / "runs.sqlite")
        offer = await offered(manager, worker)
        assert offer["deadline"] > time.time()
        await manager.create("r", {"question": "q1"}, worker)
        with pytest.raises(ValueError):
            await manager.create("r", {"question": "q2"}, worker)
        await manager.decide("r", "continue")
        with pytest.raises(ValueError):
            await manager.decide("r", "stay")
        events = await collect(manager)
        assert [name for name, _ in events] == [
            "message_start",
            "route_offer",
            "mode_selected",
            "done",
        ]
        assert events[2][1]["mode"] == "qa"
        await manager.decide("r", "continue")
        assert await collect(manager) == events
        await manager.shutdown()

    asyncio.run(scenario())


def test_refresh_then_service_restart_preserves_deadline_and_timeout_result(tmp_path):
    async def scenario():
        path = tmp_path / "runs.sqlite"
        first = TurnRunner(path, timeout=0.05)
        offer = await offered(first, worker)
        await first.shutdown()
        await asyncio.sleep(0.06)
        resumed = TurnRunner(path)
        await resumed.recover(worker)
        events = await collect(resumed)
        assert events == [
            ("message_start", {}),
            ("route_offer", offer),
            ("mode_selected", {"mode": "default"}),
            ("done", {"result": "q1"}),
        ]
        with pytest.raises(ValueError):
            await resumed.decide("r", "continue")
        await resumed.shutdown()

    asyncio.run(scenario())


def test_stop_pending_run_and_replay_terminal(tmp_path):
    async def scenario():
        manager = TurnRunner(tmp_path / "runs.sqlite")
        await offered(manager, worker)
        await manager.decide("r", "stop")
        await manager.decide("r", "stop")
        with pytest.raises(ValueError):
            await manager.decide("r", "continue")
        events = await collect(manager)
        assert events[-1][0] == "error"
        assert events[-1][1]["code"] == "STOPPED"
        assert not any(name == "mode_selected" for name, _ in events)
        await manager.shutdown()

    asyncio.run(scenario())


def test_service_restart_marks_interrupted_execution_retryable(tmp_path):
    async def scenario():
        path = tmp_path / "runs.sqlite"
        first = TurnRunner(path)
        entered = asyncio.Event()

        async def running(_, ctx):
            ctx.emit("mode_selected", {"mode": "qa"})
            entered.set()
            await asyncio.Event().wait()

        await first.create("r", {}, running)
        await entered.wait()
        await first.shutdown()
        second = TurnRunner(path)
        await second.recover(running)
        events = await collect(second)
        assert events[0] == ("mode_selected", {"mode": "qa"})
        assert events[-1][1]["code"] == "RUN_INTERRUPTED"
        assert not second.tasks
        await second.shutdown()

    asyncio.run(scenario())


def test_decision_committed_before_restart_resumes_without_second_offer(tmp_path):
    async def scenario():
        path = tmp_path / "runs.sqlite"
        manager = TurnRunner(path)
        await offered(manager, worker)
        await manager.decide("r", "continue")
        # 在原协程取走决定之前关闭进程，恢复后仍须执行已经确认的模式。
        await manager.shutdown()
        resumed = TurnRunner(path)
        await resumed.recover(worker)
        events = await collect(resumed)
        assert [name for name, _ in events].count("route_offer") == 1
        assert events[-2:] == [("mode_selected", {"mode": "qa"}), ("done", {"result": "q1"})]
        await resumed.shutdown()

    asyncio.run(scenario())
