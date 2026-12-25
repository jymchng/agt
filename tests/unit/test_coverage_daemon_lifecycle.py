"""Coverage for runtime helper and shutdown paths (``runtime.lifecycle``)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import ClassVar

import pytest

from agt.config.models import AgtConfig
from agt.exceptions import PathSafetyError
from agt.runtime.lifecycle import Runtime


def _runtime(tmp_path, **overrides):
    config = AgtConfig(
        runtime={
            "socket_path": tmp_path / "agt.sock",
            "database_path": tmp_path / "agt.db",
            "log_file": None,
        }
    )
    runtime = Runtime(config, monitor_enabled=False)
    for key, value in overrides.items():
        setattr(runtime, key, value)
    return runtime


def test_a_fresh_runtime_has_no_subsystems(tmp_path):
    runtime = _runtime(tmp_path)
    assert runtime.db is None
    assert runtime.ipc is None
    assert runtime._running is False
    assert runtime.config_path is None


async def test_start_is_idempotent_once_running(tmp_path):
    runtime = _runtime(tmp_path)
    runtime._running = True
    await runtime.start()  # returns before touching the database
    assert runtime.db is None


def test_connection_provider_without_ipc(tmp_path):
    runtime = _runtime(tmp_path)
    assert runtime._connection_provider("conn") is None
    runtime.ipc = SimpleNamespace(connections={"conn": "connection"})
    assert runtime._connection_provider("conn") == "connection"
    assert runtime._connection_provider("missing") is None


async def test_resolve_session_workspace_id(tmp_path):
    runtime = _runtime(tmp_path)
    assert await runtime._resolve_session_workspace_id("s1") is None

    class _Sessions:
        def __init__(self, row=None, error=None):
            self.row = row
            self.error = error

        async def get(self, session_id):
            if self.error is not None:
                raise self.error
            return self.row

    runtime.sessions = _Sessions({"workspace_id": "ws_1"})
    assert await runtime._resolve_session_workspace_id("s1") == "ws_1"
    runtime.sessions = _Sessions({"workspace_id": None})
    assert await runtime._resolve_session_workspace_id("s1") is None
    runtime.sessions = _Sessions(error=RuntimeError("db down"))
    assert await runtime._resolve_session_workspace_id("s1") is None


async def test_resolve_session_workspace_is_a_path(tmp_path):
    runtime = _runtime(tmp_path)
    assert await runtime._resolve_session_workspace("s1") is None  # no services

    class _Sessions:
        def __init__(self, row):
            self.row = row

        async def get(self, session_id):
            return self.row

    class _Workspaces:
        async def workspace_path(self, workspace_id):
            return f"/workspaces/{workspace_id}"

    runtime.sessions = _Sessions({"workspace_id": "ws_1"})
    assert await runtime._resolve_session_workspace("s1") is None  # no workspaces
    runtime.workspaces = _Workspaces()
    assert await runtime._resolve_session_workspace("s1") == "/workspaces/ws_1"
    runtime.sessions = _Sessions({"workspace_id": None})
    assert await runtime._resolve_session_workspace("s1") is None

    class _Broken:
        async def get(self, session_id):
            raise RuntimeError("db down")

    runtime.sessions = _Broken()
    assert await runtime._resolve_session_workspace("s1") is None


def test_validate_tool_path_uses_the_worktree_rules(tmp_path):
    runtime = _runtime(tmp_path)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    inside = workspace / "a.py"
    assert runtime._validate_tool_path(str(workspace), str(inside)) is not None
    with pytest.raises(PathSafetyError):
        runtime._validate_tool_path(str(workspace), "/etc/passwd")


def test_tool_specs_and_hooks_for(tmp_path):
    runtime = _runtime(tmp_path)
    names = [spec.name for spec in runtime.tool_specs()]
    assert "Bash" in names and "Read" in names
    runtime._hook_section = runtime.config.hooks
    registry = runtime.hooks_for(str(tmp_path))
    assert registry is not None


async def test_start_monitor_refuses_without_monitoring(tmp_path):
    runtime = _runtime(tmp_path)
    with pytest.raises(RuntimeError, match="monitoring is disabled"):
        await runtime.start_monitor(session_id="s", agent_id=None, description="d")


async def test_request_shutdown_schedules_the_graceful_task(tmp_path):
    runtime = _runtime(tmp_path)
    calls = []

    async def shutdown(grace):
        calls.append(grace)

    runtime.shutdown = shutdown
    task = runtime.request_shutdown()
    await task
    assert calls == [runtime.config.runtime.shutdown_grace_seconds]


async def test_shutdown_is_a_no_op_when_not_running(tmp_path):
    runtime = _runtime(tmp_path)
    await runtime.shutdown()
    assert runtime._running is False


async def test_shutdown_stops_every_subsystem(tmp_path):
    stopped = []

    class _Dispatcher:
        async def emit(self, event_type, **payload):
            stopped.append(("emit", event_type))
            if event_type == "runtime.stopped":
                raise RuntimeError("dispatcher down")

    class _Scheduler:
        async def stop(self):
            stopped.append("scheduler")

    class _Monitors:
        async def list(self, running_only=False):
            assert running_only is True
            return [{"id": "mon_1"}]

        async def stop(self, monitor_id, *, reason):
            stopped.append(("monitor", monitor_id, reason))

    class _Ipc:
        async def stop(self):
            stopped.append("ipc")

    class _Broker:
        async def stop(self):
            stopped.append("broker")

    class _Supervisor:
        async def stop_all(self, grace):
            stopped.append(("supervisor", grace))

        async def drain(self):
            stopped.append("drain")

    class _Db:
        async def close(self):
            stopped.append("db")

    async def forever():
        await asyncio.sleep(3600)

    runtime = _runtime(tmp_path)
    runtime._running = True
    runtime.dispatcher = _Dispatcher()
    runtime.scheduler = _Scheduler()
    runtime._schedule_tick = asyncio.create_task(forever())
    runtime.monitors = _Monitors()
    runtime.ipc = _Ipc()
    runtime.broker = _Broker()
    runtime.supervisor = _Supervisor()
    runtime._event_pump = asyncio.create_task(forever())
    runtime.db = _Db()
    await runtime.shutdown(grace=2.0)
    assert runtime._running is False
    assert ("emit", "runtime.stopped") in stopped
    assert "scheduler" in stopped
    assert ("monitor", "mon_1", "daemon shutdown") in stopped
    for entry in ("ipc", "broker", ("supervisor", 2.0), "drain"):
        assert entry in stopped
    assert stopped[-1] == "db"
    assert runtime._schedule_tick is None
    assert runtime._event_pump is None


async def test_shutdown_tolerates_missing_subsystems(tmp_path):
    runtime = _runtime(tmp_path)
    runtime._running = True
    runtime.dispatcher = None
    await runtime.shutdown()
    assert runtime._running is False


async def test_schedule_loop_ticks_and_survives_an_error(tmp_path, monkeypatch):
    ticks = []

    class _Schedules:
        async def tick(self):
            ticks.append(True)
            raise RuntimeError("tick failed")

    sleeps = [0, None]

    async def fake_sleep(seconds):
        if sleeps.pop(0) is None:
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    runtime = _runtime(tmp_path)
    runtime.schedules = _Schedules()
    task = asyncio.create_task(runtime._schedule_loop())
    with pytest.raises(asyncio.CancelledError):
        await task
    assert ticks == [True]


async def test_schedule_loop_without_a_service(tmp_path, monkeypatch):
    allowed = [False, True]

    async def fake_sleep(seconds):
        if allowed.pop(0):
            raise asyncio.CancelledError

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    runtime = _runtime(tmp_path)
    runtime.schedules = None
    task = asyncio.create_task(runtime._schedule_loop())
    with pytest.raises(asyncio.CancelledError):
        await task


async def test_pump_events_forwards_to_matching_connections(tmp_path):
    class _Registry:
        def matches(self, connection_id, event_type):
            return connection_id == "conn-yes"

    class _Conn:
        def __init__(self, authenticated, connection_id="conn"):
            self.authenticated = authenticated
            self.connection_id = connection_id
            self.client_kind, self.agent_id = "tui", None
            self.sent = []

        def send_event(self, frame):
            self.sent.append(frame)

    class _Ipc:
        connections: ClassVar[dict] = {
            "conn-yes": _Conn(True, "conn-yes"),
            "conn-no": _Conn(True, "conn-no"),
            "conn-anon": _Conn(False, "conn-anon"),
        }

    class _Sub:
        def __init__(self):
            self.queue = asyncio.Queue()

    bus = SimpleNamespace(subscribe=lambda patterns, subscriber_id: _subscribe(patterns, subscriber_id, sub))
    sub = _Sub()

    async def _subscribe(patterns, subscriber_id, subscription):
        assert patterns == ["*"]
        assert subscriber_id == "ipc-pump"
        return subscription

    runtime = _runtime(tmp_path)
    runtime.bus = bus
    runtime.ipc = _Ipc()
    runtime.api = SimpleNamespace(registry=_Registry())
    task = asyncio.create_task(runtime._pump_events_to_clients())
    await asyncio.sleep(0)
    event = SimpleNamespace(
        event_type="turn.completed", model_dump=lambda: {"event_type": "turn.completed"}
    )
    await sub.queue.put(event)
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(runtime.ipc.connections["conn-yes"].sent) == 1
    assert runtime.ipc.connections["conn-no"].sent == []
    assert runtime.ipc.connections["conn-anon"].sent == []


async def test_pump_events_skips_events_when_ipc_is_gone(tmp_path):
    class _Sub:
        queue = asyncio.Queue()

    async def subscribe(patterns, subscriber_id):
        return _Sub()

    runtime = _runtime(tmp_path)
    runtime.bus = SimpleNamespace(subscribe=subscribe)
    runtime.ipc = None
    task = asyncio.create_task(runtime._pump_events_to_clients())
    await asyncio.sleep(0)
    await _Sub.queue.put(SimpleNamespace(event_type="x"))
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
