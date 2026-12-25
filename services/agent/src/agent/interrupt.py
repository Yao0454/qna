"""工作台进入回答图之前的路由确认。决定与 SSE 建议共用每轮运行的持久化记录。"""

from __future__ import annotations

import asyncio
import time
from contextlib import suppress
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .turn_runner import Payload, RunContext, TurnRunner


async def wait_for_route(ctx: RunContext, mode: str) -> str:
    """发出模式建议，或沿用已保存的决定和截止时间恢复等待。"""
    manager = ctx.manager
    run_id = ctx.run_id
    db = manager.db
    if mode != "qa":
        raise ValueError("未知的推荐模式")
    row = manager._row(run_id)
    if row["phase"] == "running" and row["offer"] is None:
        deadline = time.time() + manager.timeout
        with db:
            db.execute(
                "UPDATE runs SET phase='waiting',offer=?,deadline=? WHERE id=?",
                (mode, deadline, run_id),
            )
            manager._append(run_id, "route_offer", {"mode": mode, "deadline": deadline})
        manager._notify(run_id)
    ctx.restored_offer = None
    while True:
        row = manager._row(run_id)
        if row["phase"] == "terminal":
            raise asyncio.CancelledError
        if row["phase"] == "chosen":
            with db:
                db.execute("UPDATE runs SET phase='running' WHERE id=?", (run_id,))
            return row["offer"] if row["choice"] == "continue" else "default"
        if row["phase"] != "waiting":
            raise RuntimeError("同一轮仅能发起一次路由确认")
        remaining = row["deadline"] - time.time()
        if remaining <= 0:
            _choose(manager, run_id, "stay")
        else:
            with suppress(TimeoutError):
                await asyncio.wait_for(manager._signal(run_id).wait(), remaining)


def _choose(manager: TurnRunner, run_id: str, choice: str) -> None:
    with manager.db:
        manager.db.execute(
            "UPDATE runs SET phase='chosen',choice=? WHERE id=? AND phase='waiting'",
            (choice, run_id),
        )
    manager._notify(run_id)


def resolve_route(manager: TurnRunner, run_id: str, choice: str) -> Payload:
    """记录首次有效选择。截止后即使收到继续请求也按留在默认模式处理。"""
    row = manager._row(run_id)
    if choice not in {"stay", "continue"}:
        raise ValueError("未知的路由决定")
    if row["phase"] == "waiting":
        _choose(manager, run_id, "stay" if time.time() >= row["deadline"] else choice)
        row = manager._row(run_id)
    if row["choice"] != choice:
        raise ValueError("当前请求已处理或没有等待确认")
    return {"status": row["phase"], "choice": choice}
