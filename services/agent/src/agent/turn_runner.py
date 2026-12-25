"""保存工作台每轮请求、路由决定和 SSE 事件，让订阅与后台执行各自独立。"""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import sqlite3
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any

from .interrupt import resolve_route, wait_for_route

Payload = dict[str, Any]
log = logging.getLogger(__name__)


class RunContext:
    def __init__(self, manager: TurnRunner, run_id: str, restored_offer: str | None):
        self.manager = manager
        self.run_id = run_id
        self.restored_offer = restored_offer

    def emit(self, name: str, payload: Payload) -> None:
        if self.restored_offer is None:
            self.manager._emit(self.run_id, name, payload)

    async def offer(self, mode: str) -> str:
        return await wait_for_route(self, mode)


Worker = Callable[[Payload, RunContext], Awaitable[None]]


class TurnRunner:
    def __init__(self, db_path: Path, *, timeout: float = 30):
        self.path = Path(db_path)
        self.timeout = timeout
        self._db: sqlite3.Connection | None = None
        self._lock = None
        self.tasks: dict[str, asyncio.Task] = {}
        self.signals: dict[str, asyncio.Event] = {}

    @property
    def db(self) -> sqlite3.Connection:
        if self._db is None:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            lock = self.path.with_suffix(self.path.suffix + ".lock").open("a")
            try:
                # 只有持有锁的后台进程可以恢复任务，避免双重执行。
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                db = sqlite3.connect(self.path)
                db.row_factory = sqlite3.Row
                db.executescript("""
                    PRAGMA journal_mode=WAL;
                    PRAGMA synchronous=NORMAL;
                    CREATE TABLE IF NOT EXISTS runs (
                        id TEXT PRIMARY KEY, request TEXT NOT NULL, phase TEXT NOT NULL,
                        offer TEXT, deadline REAL, choice TEXT
                    );
                    CREATE TABLE IF NOT EXISTS events (
                        seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL,
                        name TEXT NOT NULL, payload TEXT NOT NULL
                    );
                    CREATE INDEX IF NOT EXISTS run_events ON events(run_id,seq);
                """)
            except BaseException:
                lock.close()
                raise
            self._db = db
            self._lock = lock
        return self._db

    def exists(self, run_id: str) -> bool:
        return self.db.execute("SELECT 1 FROM runs WHERE id=?", (run_id,)).fetchone() is not None

    def _row(self, run_id: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return row

    def _append(self, run_id: str, name: str, payload: Payload) -> None:
        self.db.execute(
            "INSERT INTO events(run_id,name,payload) VALUES(?,?,?)",
            (run_id, name, json.dumps(payload, ensure_ascii=False, allow_nan=False)),
        )

    def _signal(self, run_id: str) -> asyncio.Event:
        return self.signals.setdefault(run_id, asyncio.Event())

    def _notify(self, run_id: str) -> None:
        event = self.signals.pop(run_id, None)
        if event:
            event.set()

    def _emit(self, run_id: str, name: str, payload: Payload) -> None:
        if self._row(run_id)["phase"] == "terminal":
            return
        with self.db:
            self._append(run_id, name, payload)
            if name in {"done", "error"}:
                self.db.execute("UPDATE runs SET phase='terminal' WHERE id=?", (run_id,))
        self._notify(run_id)

    async def decide(self, run_id: str, choice: str) -> Payload:
        if choice == "stop":
            row = self._row(run_id)
            if row["phase"] != "terminal":
                self._emit(run_id, "error", {"code": "STOPPED", "message": "本轮已停止。"})
                task = self.tasks.pop(run_id, None)
                if task:
                    task.cancel()
            return {"status": "terminal"}
        return resolve_route(self, run_id, choice)

    def _start(self, run_id: str, request: Payload, worker: Worker, offer: str | None) -> None:
        async def run():
            try:
                await worker(request, RunContext(self, run_id, offer))
                if self._row(run_id)["phase"] != "terminal":
                    raise RuntimeError("后台执行没有产生终止事件")
            except Exception:
                log.exception("Workspace run failed: %s", run_id)
                self._emit(
                    run_id, "error", {"code": "AGENT_UNAVAILABLE", "message": "执行失败，请重试。"}
                )
            finally:
                self.tasks.pop(run_id, None)

        self.tasks[run_id] = asyncio.create_task(run(), name=f"qna-run-{run_id}")

    async def create(self, run_id: str, request_dict: Payload, worker: Worker) -> None:
        encoded = json.dumps(request_dict, ensure_ascii=False, sort_keys=True)
        with self.db:
            inserted = self.db.execute(
                "INSERT OR IGNORE INTO runs(id,request,phase) VALUES(?,?,'running')",
                (run_id, encoded),
            ).rowcount
        if inserted:
            self._start(run_id, request_dict, worker, None)
        elif self._row(run_id)["request"] != encoded:
            raise ValueError("运行编号已用于另一请求")

    async def stream(self, run_id: str) -> AsyncIterator[tuple[str, Payload]]:
        self._row(run_id)
        cursor = 0
        while True:
            rows = self.db.execute(
                "SELECT seq,name,payload FROM events WHERE run_id=? AND seq>? ORDER BY seq LIMIT 128",
                (run_id, cursor),
            ).fetchall()
            if rows:
                for row in rows:
                    cursor = row["seq"]
                    yield row["name"], json.loads(row["payload"])
                continue
            if self._row(run_id)["phase"] == "terminal":
                return
            await self._signal(run_id).wait()

    async def recover(self, worker: Worker) -> None:
        rows = self.db.execute("SELECT * FROM runs WHERE phase!='terminal'").fetchall()
        for row in rows:
            run_id = row["id"]
            if run_id in self.tasks:
                continue
            if row["phase"] in {"waiting", "chosen"}:
                self._start(run_id, json.loads(row["request"]), worker, row["offer"])
            else:
                self._emit(
                    run_id, "error", {"code": "RUN_INTERRUPTED", "message": "服务已重启，请重试。"}
                )

    async def shutdown(self) -> None:
        tasks = list(self.tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.tasks.clear()
        if self._db is not None:
            self._db.close()
            self._db = None
        if self._lock is not None:
            self._lock.close()
            self._lock = None
        self.signals.clear()
