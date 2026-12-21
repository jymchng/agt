"""Coverage for the monitor manager (``monitors.manager``)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from agt.monitors import manager as manager_mod
from agt.monitors.manager import MonitorManager
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator


class _Dispatcher:
    def __init__(self):
        self.events = []

    async def emit(self, event_type, **payload):
        self.events.append((event_type, payload))
        return True


class _Items:
    def __init__(self):
        self.appended = []

    async def append(self, session_id, kind, **kwargs):
        self.appended.append((session_id, kind, kwargs))


class _Engine:
    def __init__(self):
        self.submitted = []

    async def submit(self, session_id, prompt, *, source, payload):
        self.submitted.append((session_id, prompt, source, payload))


class _Supervisor:
    def __init__(self, responses=None, spawn_fails=False):
        self.responses = list(responses or [])
        self.read_calls = []
        self.spawned = []
        self.spawn_fails = spawn_fails

    async def read_logs(self, process_id, offset=0):
        self.read_calls.append((process_id, offset))
        if isinstance(self.responses, Exception):
            raise self.responses
        if self.responses:
            return self.responses.pop(0)
        return {"lines": [], "next_offset": offset, "status": "running"}

    async def spawn(self, spec):
        if self.spawn_fails:
            raise RuntimeError("cannot spawn")
        self.spawned.append(spec)
        return SimpleNamespace(instance_id="proc_spawned")


@pytest.fixture()
async def runtime(tmp_path):
    db = Database(tmp_path / "monitors.db")
    await db.connect()
    await Migrator(db).migrate()
    yield SimpleNamespace(
        db=db,
        dispatcher=_Dispatcher(),
        items=_Items(),
        turn_engine=_Engine(),
        supervisor=_Supervisor(),
    )
    await db.close()


@pytest.fixture()
def fast_batch(monkeypatch):
    monkeypatch.setattr(manager_mod, "DEFAULT_BATCH_SECONDS", 0.01)


async def _await_task(manager, monitor_id):
    """Wait until the pump has finished with *monitor_id*.

    The pump pops itself from ``_tasks`` in a ``finally`` and only *then*
    writes the final state, so the task table alone is not a completion
    signal; the durable state is.
    """
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 5
    while loop.time() < deadline:
        row = await manager.get(monitor_id)
        if row is not None and row["state"] != "running":
            return
        await asyncio.sleep(0.01)
    raise TimeoutError(f"monitor {monitor_id} never left the running state")


# ── lifecycle ──────────────────────────────────────────────────────────────
async def test_start_records_the_monitor_and_announces_it(runtime, fast_batch):
    manager = MonitorManager(runtime)
    runtime.supervisor.responses = [{"lines": [], "next_offset": 0, "status": "exited"}]
    record = await manager.start(
        session_id="s1",
        agent_id="a1",
        description="watch the build",
        process_id="proc_1",
        pattern="ERROR",
        pattern_is_regex=True,
        max_events=3,
        batch_seconds=0.2,
    )
    assert record["id"].startswith("mon_")
    assert record["session_id"] == "s1"
    assert record["agent_id"] == "a1"
    assert record["process_instance_id"] == "proc_1"
    assert record["source"] == "process"
    assert record["pattern"] == "ERROR"
    assert record["pattern_is_regex"] == 1
    assert record["max_events"] == 3
    assert record["batch_seconds"] == 0.2
    assert record["deadline_at"] is None
    assert runtime.dispatcher.events[0][0] == "monitor.started"
    await _await_task(manager, record["id"])
    ended = await manager.get(record["id"])
    assert ended["state"] == "ended"
    assert ended["end_reason"] == "stream ended"


async def test_start_with_a_command_spawns_a_process(runtime, fast_batch):
    manager = MonitorManager(runtime)
    runtime.supervisor.responses = [{"lines": [], "next_offset": 0, "status": "exited"}]
    record = await manager.start(
        session_id="s1", agent_id=None, description="run it", command="echo hi"
    )
    assert record["process_instance_id"] == "proc_spawned"
    spec = runtime.supervisor.spawned[0]
    assert spec.argv == ["/bin/sh", "-c", "echo hi"]
    assert spec.agent_id == "monitor"
    assert spec.session_id == "s1"
    assert spec.restart_policy == "never"
    await _await_task(manager, record["id"])


async def test_stop_missing_and_running(runtime, fast_batch):
    manager = MonitorManager(runtime)
    assert await manager.stop("mon_missing") == {"id": "mon_missing", "state": "missing"}
    runtime.supervisor.responses = [{"lines": [], "next_offset": 0, "status": "running"}] * 50
    record = await manager.start(
        session_id="s1", agent_id=None, description="long", process_id="proc_1"
    )
    stopped = await manager.stop(record["id"], reason="user asked")
    assert stopped["state"] == "stopped"
    assert stopped["end_reason"] == "user asked"
    assert any(
        event == "monitor.ended" and payload["reason"] == "user asked"
        for event, payload in runtime.dispatcher.events
    )


async def test_get_list_and_running_count(runtime, fast_batch):
    manager = MonitorManager(runtime)
    runtime.supervisor.responses = [{"lines": [], "next_offset": 0, "status": "running"}] * 50
    first = await manager.start(session_id="s1", agent_id=None, description="one", process_id="p1")
    second = await manager.start(session_id="s2", agent_id=None, description="two", process_id="p2")
    assert (await manager.get(first["id"]))["description"] == "one"
    assert await manager.get("mon_missing") is None
    assert {row["id"] for row in await manager.list()} == {first["id"], second["id"]}
    assert {row["id"] for row in await manager.list("s1")} == {first["id"]}
    assert {row["id"] for row in await manager.list(running_only=True)} == {first["id"], second["id"]}
    assert await manager.running_count("s1") == 1
    assert await manager.running_count("nobody") == 0
    await manager.stop(first["id"])
    await manager.stop(second["id"])


async def test_stop_all_ends_a_sessions_monitors(runtime, fast_batch):
    manager = MonitorManager(runtime)
    runtime.supervisor.responses = [{"lines": [], "next_offset": 0, "status": "running"}] * 50
    first = await manager.start(session_id="s1", agent_id=None, description="one", process_id="p1")
    second = await manager.start(session_id="s1", agent_id=None, description="two", process_id="p2")
    await manager.start(session_id="s2", agent_id=None, description="other", process_id="p3")
    assert await manager.stop_all("s1") == 2
    assert (await manager.get(first["id"]))["state"] == "stopped"
    assert (await manager.get(second["id"]))["state"] == "stopped"
    assert await manager.running_count("s1") == 0
    assert await manager.running_count("s2") == 1
    await manager.stop_all("s2")


async def test_recover_ends_orphaned_running_monitors(runtime):
    manager = MonitorManager(runtime)
    await runtime.db.execute(
        "INSERT INTO monitors (id, session_id, description, source, state, created_at)"
        " VALUES ('mon_orphan', 's1', 'orphan', 'process', 'running', 'now')"
    )
    await runtime.db.execute(
        "INSERT INTO monitors (id, session_id, description, source, state, created_at)"
        " VALUES ('mon_live', 's1', 'live', 'process', 'running', 'now')"
    )
    manager._tasks["mon_live"] = SimpleNamespace()  # a live pump in this process
    assert await manager.recover() == 1
    assert (await manager.get("mon_orphan"))["end_reason"] == "daemon restarted"
    assert (await manager.get("mon_live"))["state"] == "running"


# ── the pump ──────────────────────────────────────────────────────────────
async def test_pump_delivers_a_batch_and_ends_on_exit(runtime, fast_batch):
    manager = MonitorManager(runtime)
    runtime.supervisor.responses = [
        {"lines": ["first"], "next_offset": 5, "status": "running"},
        {"lines": ["second"], "next_offset": 11, "status": "exited"},
    ]
    record = await manager.start(
        session_id="s1", agent_id=None, description="watch", process_id="proc_1"
    )
    await _await_task(manager, record["id"])
    assert runtime.items.appended == [
        ("s1", "monitor", {"content": "first\nsecond", "payload": {"monitor_id": record["id"], "description": "watch"}})
    ]
    assert runtime.turn_engine.submitted[0][0] == "s1"
    assert runtime.turn_engine.submitted[0][2] == "monitor"
    assert runtime.turn_engine.submitted[0][3] == {"monitor_id": record["id"]}
    assert "watch" in runtime.turn_engine.submitted[0][1]
    assert (await manager.get(record["id"]))["state"] == "ended"


async def test_pump_expires_at_the_deadline(runtime, fast_batch):
    manager = MonitorManager(runtime)
    record = await manager.start(
        session_id="s1", agent_id=None, description="short", process_id="proc_1", deadline=-1
    )
    await _await_task(manager, record["id"])
    row = await manager.get(record["id"])
    assert row["state"] == "expired"
    assert row["end_reason"] == "deadline expired"


async def test_pump_marks_a_crashing_pump_failed(runtime, fast_batch):
    manager = MonitorManager(runtime)

    async def explode(monitor_id, lines):
        raise RuntimeError("delivery exploded")

    manager._deliver = explode
    runtime.supervisor.responses = [
        {"lines": ["x"], "next_offset": 1, "status": "running"},
        {"lines": [], "next_offset": 1, "status": "running"},
    ]
    record = await manager.start(
        session_id="s1", agent_id=None, description="broken", process_id="proc_1"
    )
    await _await_task(manager, record["id"])
    row = await manager.get(record["id"])
    assert row["state"] == "failed"
    assert "delivery exploded" in row["end_reason"]


async def test_read_without_a_process_and_with_a_broken_supervisor(runtime):
    manager = MonitorManager(runtime)
    assert await manager._read(None, 0) == ([], 0, "missing")
    runtime.supervisor.responses = RuntimeError("gone")
    assert await manager._read("proc_1", 7) == ([], 7, "missing")
    runtime.supervisor.responses = [{"lines": ["x"], "next_offset": 3}]
    assert await manager._read("proc_1", 0) == (["x"], 3, "running")


# ── delivery, filtering and trimming ─────────────────────────────────────
async def test_deliver_honours_the_line_filter(runtime):
    manager = MonitorManager(runtime)
    runtime.supervisor.responses = [{"lines": [], "next_offset": 0, "status": "running"}] * 50
    record = await manager.start(
        session_id="s1",
        agent_id=None,
        description="filtered",
        process_id="p1",
        pattern="ERROR",
    )
    await manager._deliver(record["id"], ["all good", "fine"])
    assert runtime.turn_engine.submitted == []
    assert runtime.items.appended == []
    await manager._deliver(record["id"], ["ERROR: one", "ERROR: two"])
    assert runtime.items.appended[0][2]["content"] == "ERROR: one\nERROR: two"
    await manager.stop(record["id"])


async def test_deliver_trims_to_the_per_event_cap(runtime, monkeypatch):
    monkeypatch.setattr(manager_mod, "MAX_LINES_PER_EVENT", 2)
    manager = MonitorManager(runtime)
    runtime.supervisor.responses = [{"lines": [], "next_offset": 0, "status": "running"}] * 50
    record = await manager.start(session_id="s1", agent_id=None, description="many", process_id="p1")
    await manager._deliver(record["id"], ["a", "b", "c", "d"])
    content = runtime.items.appended[0][2]["content"]
    assert content == "a\nb\n… +2 more lines"
    assert runtime.dispatcher.events[-1] == (
        "monitor.event",
        {
            "session_id": "s1",
            "monitor_id": record["id"],
            "description": "many",
            "lines": ["a", "b"],
            "dropped": 2,
        },
    )
    assert (await manager.get(record["id"]))["events_seen"] == 1
    await manager.stop(record["id"])


async def test_a_future_deadline_does_not_expire_immediately(runtime, fast_batch):
    manager = MonitorManager(runtime)
    runtime.supervisor.responses = [{"lines": [], "next_offset": 0, "status": "running"}] * 50
    record = await manager.start(
        session_id="s1", agent_id=None, description="long", process_id="proc_1", deadline=60
    )
    try:
        # Let the pump iterate several times: a 60 s deadline compared against
        # the monotonic clock expired on its very first pass.
        await asyncio.sleep(0.1)
        assert (await manager.get(record["id"]))["state"] == "running"
    finally:
        await manager.stop(record["id"])


async def test_deliver_for_a_missing_monitor_does_nothing(runtime):
    manager = MonitorManager(runtime)
    await manager._deliver("mon_missing", ["a"])
    assert runtime.items.appended == []
