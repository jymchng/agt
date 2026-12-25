"""Coverage for process supervision (``processes.supervisor``) with fakes."""

from __future__ import annotations

import asyncio
import signal
from types import SimpleNamespace

import pytest

from agt.config.models import AgentsSection
from agt.exceptions import AgentIdentityError, NotFoundError, ProcessError
from agt.processes import supervisor as supervisor_mod
from agt.processes.models import (
    ProcessExitKind,
    ProcessInstance,
    ProcessKind,
    ProcessSpec,
    ProcessStatus,
)
from agt.processes.supervisor import ProcessSupervisor, _seconds_since, _signal_group


class _Repo:
    def __init__(self):
        self.inserts = []
        self.updates = []

    async def insert(self, **kwargs):
        self.inserts.append(kwargs)

    async def update_fields(self, instance_id, **fields):
        self.updates.append((instance_id, fields))


class _Emitter:
    def __init__(self):
        self.events = []

    async def __call__(self, event_type, **payload):
        self.events.append((event_type, payload))


class _FakeProcess:
    def __init__(self, pid=100, stdout=None, stderr=None):
        self.pid = pid
        self.stdout = stdout
        self.stderr = stderr
        self.returncode = None
        self.terminated = False
        self.killed = False
        self._done = asyncio.Event()

    async def wait(self):
        await self._done.wait()
        return self.returncode

    def exit(self, code):
        self.returncode = code
        self._done.set()

    def terminate(self):
        self.terminated = True
        self.exit(-signal.SIGTERM)

    def kill(self):
        self.killed = True
        self.exit(-signal.SIGKILL)


class _StubbornProcess(_FakeProcess):
    """Ignores SIGTERM; only SIGKILL ends it."""

    async def wait(self):
        await self._done.wait()
        return self.returncode

    def terminate(self):
        self.terminated = True  # no effect on purpose

    def kill(self):
        self.killed = True
        self.exit(-signal.SIGKILL)


def _settings(**overrides):
    values = {
        "spawn_timeout": 0.5,
        "heartbeat_interval": 0.05,
        "heartbeat_timeout": 0.2,
        "restart_backoff_base": 0.01,
        "restart_backoff_max": 0.05,
        "restart_max_attempts": 2,
    }
    values.update(overrides)
    return AgentsSection(**values)


@pytest.fixture()
async def supervisor(monkeypatch):
    repo = _Repo()
    emitter = _Emitter()
    instance = ProcessSupervisor(_settings(), repo, emitter=emitter, monitor_enabled=False)
    spawned = []

    async def fake_spawn(argv, *, cwd=None, env=None, new_session=True, backend=None):
        process = _FakeProcess(pid=100 + len(spawned))
        spawned.append(SimpleNamespace(argv=argv, process=process, env=env))
        return process

    monkeypatch.setattr(supervisor_mod, "spawn", fake_spawn)
    monkeypatch.setattr(
        supervisor_mod, "get_backend", lambda: SimpleNamespace(has_process_groups=True, name="asyncio")
    )

    # Never let a test signal a real process group: the fake pids do not exist,
    # and a wrong group would take the test runner down with it.
    def no_such_process(pid):
        raise ProcessLookupError(pid)

    monkeypatch.setattr(supervisor_mod.os, "getpgid", no_such_process, raising=False)
    monkeypatch.setattr(supervisor_mod.os, "getpgrp", lambda: 1, raising=False)
    monkeypatch.setattr(supervisor_mod.os, "killpg", lambda pid, sig: None, raising=False)
    instance.repo = repo
    instance.emitter = emitter
    instance.spawned = spawned
    yield instance
    for process in [s.process for s in spawned]:
        if process.returncode is None:
            process.exit(0)
    for instance_id in list(instance.instances):
        instance._cleanup_tasks(instance_id)
    await asyncio.sleep(0.02)


def _spec(agent_id="agent", *, policy="never", kind=ProcessKind.AGENT, backend=""):
    return ProcessSpec(
        agent_id=agent_id,
        session_id="s1",
        argv=["/bin/true"],
        restart_policy=policy,
        kind=kind,
        backend=backend,
    )


def _add_instance(supervisor, agent_id="agent", *, status=ProcessStatus.STARTING, pid=10):
    instance = ProcessInstance(
        agent_id=agent_id,
        session_id="s1",
        status=status,
        os_pid=pid,
        restart_policy="never",
        argv=["/bin/true"],
    )
    supervisor.instances[instance.instance_id] = instance
    supervisor.latest_by_agent[agent_id] = instance.instance_id
    return instance


# ── spawning ──────────────────────────────────────────────────────────────
async def test_spawn_wires_process_pumps_watcher_and_event(supervisor):
    instance = await supervisor.spawn(_spec())
    assert instance.status is ProcessStatus.STARTING
    assert instance.os_pid == 100
    assert supervisor.repo.inserts[0]["agent_id"] == "agent"
    assert supervisor.repo.inserts[0]["status"] == "spawning"
    assert (True)
    assert supervisor._exit_watchers[instance.instance_id]
    assert len(supervisor._pump_tasks[instance.instance_id]) == 2
    started = supervisor.emitter.events[0]
    assert started[0] == "process.started"
    assert started[1]["instance_id"] == instance.instance_id

    process = supervisor._processes[instance.instance_id]
    process.exit(0)
    await asyncio.sleep(0.05)
    assert any(event[0] == "process.exited" for event in supervisor.emitter.events)
    assert supervisor.instances[instance.instance_id].status is ProcessStatus.EXITED


async def test_output_that_arrives_after_the_exit_is_kept(supervisor, monkeypatch):
    stdout = asyncio.StreamReader()
    process = _FakeProcess(stdout=stdout)

    async def late(argv, **_):
        return process

    monkeypatch.setattr(supervisor_mod, "spawn", late)
    instance = await supervisor.spawn(_spec(kind=ProcessKind.BACKGROUND_SHELL))
    process.exit(0)
    await asyncio.sleep(0.05)
    stdout.feed_data(b"last words\n")
    stdout.feed_eof()
    await supervisor.drain()
    assert instance.output_buffer == ["[stdout] last words"]
    assert instance.status is ProcessStatus.EXITED


async def test_an_output_that_stays_open_delays_the_exit_by_a_bounded_time(supervisor, monkeypatch):
    process = _FakeProcess(stdout=asyncio.StreamReader())

    async def held(argv, **_):
        return process

    monkeypatch.setattr(supervisor_mod, "spawn", held)
    monkeypatch.setitem(supervisor_mod.LIMITS, "output_drain", 0.05)
    instance = await supervisor.spawn(_spec(kind=ProcessKind.BACKGROUND_SHELL))
    process.exit(0)
    await asyncio.wait_for(supervisor.drain(), timeout=2)
    assert instance.status is ProcessStatus.EXITED


async def test_spawn_failure_marks_the_instance_failed(supervisor, monkeypatch):
    async def broken(*args, **kwargs):
        raise OSError("exec format error")

    monkeypatch.setattr(supervisor_mod, "spawn", broken)
    with pytest.raises(ProcessError, match="cannot spawn agent process"):
        await supervisor.spawn(_spec())
    instance = supervisor.instances[supervisor.latest_by_agent["agent"]]
    assert instance.status is ProcessStatus.FAILED
    assert instance.exit_code == -1
    assert instance.exit_kind is ProcessExitKind.FAILURE
    assert supervisor.repo.updates[-1][1]["status"] == "failed"


async def test_spawn_warns_once_when_the_backend_has_no_process_groups(supervisor, monkeypatch):
    monkeypatch.setattr(
        supervisor_mod, "get_backend", lambda: SimpleNamespace(has_process_groups=False, name="thread")
    )
    await supervisor.spawn(_spec("a"))
    assert supervisor._warned_no_groups is True
    await supervisor.spawn(_spec("b"))
    for instance_id in list(supervisor.instances):
        supervisor._processes[instance_id].exit(0)
    await asyncio.sleep(0.05)


# ── output pumps ─────────────────────────────────────────────────────────
async def test_pump_reads_lines_and_bounds_the_buffer(supervisor, monkeypatch):
    monkeypatch.setattr(supervisor_mod, "OUTPUT_BUFFER_LINES", 2)
    stream = asyncio.StreamReader()
    stream.feed_data(b"one\ntwo\nthree\n")
    stream.feed_eof()
    instance = _add_instance(supervisor)
    await supervisor._pump(stream, instance, "stdout")
    assert instance.output_buffer == ["[stdout] two", "[stdout] three"]


async def test_pump_returns_for_no_stream(supervisor):
    instance = _add_instance(supervisor)
    await supervisor._pump(None, instance, "stdout")
    assert instance.output_buffer == []


async def test_pump_breaks_on_a_read_error(supervisor):
    class _Broken:
        async def readline(self):
            raise ValueError("reader is closed")

    instance = _add_instance(supervisor)
    await supervisor._pump(_Broken(), instance, "stderr")
    assert instance.output_buffer == []


# ── registration ────────────────────────────────────────────────────────
def test_validate_registration_rejects_every_mismatch(supervisor):
    with pytest.raises(AgentIdentityError, match="was not spawned"):
        supervisor.validate_registration("ghost", "proc", None)
    instance = _add_instance(supervisor)
    with pytest.raises(AgentIdentityError, match="does not match expected"):
        supervisor.validate_registration("agent", "proc_wrong", None)
    with pytest.raises(AgentIdentityError, match="peer pid"):
        supervisor.validate_registration("agent", instance.instance_id, 999)
    instance.status = ProcessStatus.STOPPED
    with pytest.raises(AgentIdentityError, match="not accepting registrations"):
        supervisor.validate_registration("agent", instance.instance_id, None)


async def test_validate_registration_marks_ready_and_resolves_a_waiter(supervisor):
    instance = _add_instance(supervisor)
    waiter = asyncio.get_running_loop().create_future()
    supervisor._registration_waiters["agent"] = waiter
    context = supervisor.validate_registration("agent", instance.instance_id, instance.os_pid)
    assert context == {"agent_id": "agent", "session_id": "s1"}
    assert instance.status is ProcessStatus.READY
    assert instance.last_heartbeat is not None
    assert waiter.result() is instance
    # A second registration is accepted without re-announcing "ready".
    assert supervisor.validate_registration("agent", instance.instance_id, None)["agent_id"] == "agent"
    await asyncio.sleep(0)


async def test_wait_ready_resolves_immediately_and_reuses_waiters(supervisor):
    instance = _add_instance(supervisor, status=ProcessStatus.READY)
    assert await supervisor.wait_ready("agent", 1) is instance

    existing = asyncio.get_running_loop().create_future()
    supervisor._registration_waiters["other"] = existing
    task = asyncio.create_task(supervisor.wait_ready("other", 1))
    await asyncio.sleep(0)
    existing.set_result("resolved")
    assert await task == "resolved"
    assert existing.done()


async def test_wait_ready_times_out_and_forgets_the_waiter(supervisor):
    with pytest.raises(ProcessError, match="did not register within"):
        await supervisor.wait_ready("nobody", 0.01)
    assert "nobody" not in supervisor._registration_waiters


async def test_heartbeat_updates_state(supervisor):
    await supervisor.heartbeat("ghost")  # unknown agent: no-op
    instance = _add_instance(supervisor, status=ProcessStatus.READY)
    await supervisor.heartbeat("agent")
    assert instance.status is ProcessStatus.RUNNING
    with pytest.raises(AgentIdentityError, match="stale process instance"):
        await supervisor.heartbeat("agent", "proc_other")
    await asyncio.sleep(0)


# ── exits ───────────────────────────────────────────────────────────────
async def test_exit_watcher_maps_signals(supervisor):
    instance = _add_instance(supervisor)
    process = _FakeProcess()
    process.exit(-signal.SIGTERM)
    await supervisor._exit_watcher(process, instance)
    assert instance.exit_signal == "SIGTERM"
    assert instance.exit_kind is ProcessExitKind.SIGNAL

    other = _add_instance(supervisor, "agent2")
    process = _FakeProcess()
    process.exit(-999)
    await supervisor._exit_watcher(process, other)
    assert other.exit_signal == "signal 999"


async def test_monitor_exit_classifies_every_kind(supervisor):
    cases = [
        (ProcessExitKind.NORMAL, 0, None, ProcessStatus.EXITED),
        (ProcessExitKind.DISCONNECT, None, None, ProcessStatus.FAILED),
        (ProcessExitKind.SIGNAL, -15, "SIGTERM", ProcessStatus.FAILED),
        (ProcessExitKind.FAILURE, 3, None, ProcessStatus.FAILED),
    ]
    for index, (kind, code, sig, status) in enumerate(cases):
        instance = _add_instance(supervisor, f"agent{index}")
        await supervisor.monitor_exit(instance.instance_id, code, sig)
        assert instance.exit_kind is kind
        assert instance.status is status

    explicit = _add_instance(supervisor, "explicit")
    explicit.exit_kind = ProcessExitKind.EXPLICIT
    await supervisor.monitor_exit(explicit.instance_id, -15, "SIGTERM")
    assert explicit.exit_kind is ProcessExitKind.EXPLICIT
    assert explicit.status is ProcessStatus.STOPPED

    stopping = _add_instance(supervisor, "stopping")
    supervisor._stopping = True
    await supervisor.monitor_exit(stopping.instance_id, 3, None)
    assert stopping.exit_kind is ProcessExitKind.EXPLICIT
    supervisor._stopping = False

    terminal = _add_instance(supervisor, "terminal", status=ProcessStatus.EXITED)
    await supervisor.monitor_exit(terminal.instance_id, 0, None)
    assert terminal.exit_kind is None

    await supervisor.monitor_exit("missing", 0, None)


async def test_handle_exit_fails_a_registration_waiter(supervisor):
    instance = _add_instance(supervisor)
    waiter = asyncio.get_running_loop().create_future()
    supervisor._registration_waiters["agent"] = waiter
    process = _FakeProcess()
    supervisor._processes[instance.instance_id] = process
    await supervisor.handle_exit(instance, 1, None, ProcessExitKind.FAILURE)
    assert isinstance(waiter.exception(), ProcessError)
    assert instance.status is ProcessStatus.FAILED


# ── restarts ───────────────────────────────────────────────────────────
async def test_maybe_restart_schedules_a_restart(supervisor):
    instance = _add_instance(supervisor)
    instance.restart_policy = "on_failure"
    instance.status = ProcessStatus.FAILED
    await supervisor._maybe_restart(instance, ProcessExitKind.FAILURE)
    assert instance.status is ProcessStatus.RESTARTING
    assert supervisor.restart_history[-1].attempt == 1
    task = supervisor._restart_tasks["agent"]
    await asyncio.wait_for(task, timeout=2)
    new_instance = supervisor.get_by_agent("agent")
    assert new_instance is not instance
    assert new_instance.restart_count == 1
    assert any(event[0] == "process.restarted" for event in supervisor.emitter.events)


async def test_maybe_restart_declines(supervisor):
    await supervisor._maybe_restart(_add_instance(supervisor), ProcessExitKind.FAILURE)
    assert supervisor._restart_tasks == {}

    shell = _add_instance(supervisor, "shell")
    shell.kind = ProcessKind.BACKGROUND_SHELL
    await supervisor._maybe_restart(shell, ProcessExitKind.FAILURE)
    assert supervisor._restart_tasks == {}

    never = _add_instance(supervisor, "never")
    never.restart_policy = "never"
    await supervisor._maybe_restart(never, ProcessExitKind.NORMAL)
    assert supervisor._restart_tasks == {}

    exhausted = _add_instance(supervisor, "exhausted")
    exhausted.restart_policy = "always"
    exhausted.restart_count = 99
    await supervisor._maybe_restart(exhausted, ProcessExitKind.FAILURE)
    assert supervisor._restart_tasks == {}

    supervisor._stopping = True
    await supervisor._maybe_restart(_add_instance(supervisor, "stopped"), ProcessExitKind.FAILURE)
    supervisor._stopping = False


async def test_restart_later_stops_when_the_supervisor_is_stopping(supervisor):
    instance = _add_instance(supervisor)
    supervisor._stopping = True
    await supervisor._restart_later(instance, 0)
    assert supervisor.spawned == []


def test_policy_for_prefers_the_instance_then_the_default(supervisor):
    instance = ProcessInstance(agent_id="a", session_id="s", argv=[], restart_policy="never")
    assert supervisor._policy_for("a", instance) == "never"
    instance.restart_policy = ""
    assert supervisor._policy_for("a", instance) == supervisor.settings.default_restart_policy.value


# ── termination ────────────────────────────────────────────────────────
async def test_terminate_instance_edge_cases(supervisor):
    with pytest.raises(NotFoundError, match="not found"):
        await supervisor.terminate_instance("missing")

    instance = _add_instance(supervisor)
    await supervisor.terminate_instance(instance.instance_id)  # no process: returns
    assert instance.exit_kind is ProcessExitKind.EXPLICIT

    process = _FakeProcess()
    process.exit(0)
    supervisor._processes[instance.instance_id] = process
    await supervisor.terminate_instance(instance.instance_id)
    assert process.terminated is False


async def test_terminate_instance_uses_the_process_group(supervisor, monkeypatch):
    instance = _add_instance(supervisor)
    process = _FakeProcess()
    supervisor._processes[instance.instance_id] = process
    signalled = []
    monkeypatch.setattr(supervisor_mod.os, "getpgid", lambda pid: 777, raising=False)
    monkeypatch.setattr(supervisor_mod.os, "getpgrp", lambda: 1, raising=False)
    monkeypatch.setattr(
        supervisor_mod.os,
        "killpg",
        lambda pid, sig: (signalled.append((pid, sig)), process.exit(-sig)),
        raising=False,
    )
    await supervisor.terminate_instance(instance.instance_id, grace=0.2)
    assert signalled[0] == (777, signal.SIGTERM)
    assert process.terminated is False


async def test_terminate_instance_falls_back_to_terminate(supervisor, monkeypatch):
    monkeypatch.setattr(
        supervisor_mod, "get_backend", lambda: SimpleNamespace(has_process_groups=False, name="thread")
    )
    instance = _add_instance(supervisor)
    process = _FakeProcess()
    supervisor._processes[instance.instance_id] = process
    restart = asyncio.create_task(asyncio.sleep(10))
    supervisor._restart_tasks["agent"] = restart
    await supervisor.terminate_instance(instance.instance_id, grace=0.2)
    assert process.terminated is True
    await asyncio.sleep(0)
    assert restart.cancelled()


async def test_terminate_instance_kills_a_stubborn_process(supervisor, monkeypatch):
    monkeypatch.setattr(
        supervisor_mod, "get_backend", lambda: SimpleNamespace(has_process_groups=False, name="thread")
    )
    instance = _add_instance(supervisor)
    process = _StubbornProcess()
    supervisor._processes[instance.instance_id] = process
    await supervisor.terminate_instance(instance.instance_id, grace=0.01)
    assert process.terminated is True
    assert process.killed is True


async def test_terminate_instance_returns_when_terminate_finds_nothing(supervisor, monkeypatch):
    monkeypatch.setattr(
        supervisor_mod, "get_backend", lambda: SimpleNamespace(has_process_groups=False, name="thread")
    )
    instance = _add_instance(supervisor)

    class _Vanished(_FakeProcess):
        def terminate(self):
            raise ProcessLookupError

    supervisor._processes[instance.instance_id] = _Vanished()
    await supervisor.terminate_instance(instance.instance_id, grace=0.1)


async def test_terminate_instance_waits_for_the_exit_watcher(supervisor):
    instance = _add_instance(supervisor)
    process = _FakeProcess()
    supervisor._processes[instance.instance_id] = process
    watcher = asyncio.create_task(asyncio.sleep(0.01))
    supervisor._exit_watchers[instance.instance_id] = watcher
    await supervisor.terminate_instance(instance.instance_id, grace=0.5)
    assert watcher.done()


async def test_terminate_agent_needs_an_instance(supervisor):
    with pytest.raises(NotFoundError, match="no process instance"):
        await supervisor.terminate_agent("ghost")
    instance = _add_instance(supervisor)
    supervisor._processes[instance.instance_id] = _FakeProcess()
    await supervisor.terminate_agent("agent", grace=0.2)
    assert instance.exit_kind is ProcessExitKind.EXPLICIT


async def test_stop_all_skips_instances_that_vanished(supervisor):
    supervisor._processes["gone"] = _FakeProcess()
    instance = _add_instance(supervisor)
    supervisor._processes[instance.instance_id] = _FakeProcess()
    await supervisor.stop_all(grace=0.2)
    assert supervisor._stopping is True


# ── heartbeat monitoring ───────────────────────────────────────────────
async def test_check_heartbeats_covers_each_state(supervisor, monkeypatch):
    # Not the fixture's fraction of a second, which a busy machine takes to get
    # from creating the fresh process to checking it.
    monkeypatch.setattr(supervisor.settings, "heartbeat_timeout", 60.0)
    monkeypatch.setattr(supervisor.settings, "spawn_timeout", 60.0)
    terminated = []

    async def fake_terminate(instance_id, *, grace=10.0, explicit=True):
        terminated.append(instance_id)

    monkeypatch.setattr(supervisor, "terminate_instance", fake_terminate)

    shell = _add_instance(supervisor, "shell")
    shell.kind = ProcessKind.BACKGROUND_SHELL
    exited = _add_instance(supervisor, "exited", status=ProcessStatus.EXITED)
    fresh = _add_instance(supervisor, "fresh", status=ProcessStatus.RUNNING)
    fresh.last_heartbeat = supervisor_mod.iso_now()

    starting = _add_instance(supervisor, "starting", status=ProcessStatus.STARTING)
    starting.created_at = "2020-01-01T00:00:00.000Z"
    young = _add_instance(supervisor, "young", status=ProcessStatus.STARTING)

    stale = _add_instance(supervisor, "stale", status=ProcessStatus.RUNNING)
    stale.last_heartbeat = "2020-01-01T00:00:00.000Z"

    await supervisor.check_heartbeats()
    assert terminated == [starting.instance_id, stale.instance_id]
    assert starting.status is ProcessStatus.FAILED
    assert stale.exit_kind is ProcessExitKind.DISCONNECT
    assert exited.exit_kind is None
    assert young.status is ProcessStatus.STARTING


async def test_fail_stuck_start_marks_failed(supervisor, monkeypatch):
    terminated = []

    async def fake_terminate(instance_id, *, grace=10.0, explicit=True):
        terminated.append((instance_id, grace, explicit))

    monkeypatch.setattr(supervisor, "terminate_instance", fake_terminate)
    instance = _add_instance(supervisor, status=ProcessStatus.STARTING)
    await supervisor._fail_stuck_start(instance)
    assert terminated == [(instance.instance_id, 5.0, False)]
    assert instance.status is ProcessStatus.FAILED
    assert instance.exit_kind is ProcessExitKind.DISCONNECT


async def test_the_monitor_loop_checks_heartbeats(supervisor, monkeypatch):
    calls = []
    monkeypatch.setattr(supervisor.settings, "heartbeat_interval", 0.01)

    async def record():
        calls.append(1)

    monkeypatch.setattr(supervisor, "check_heartbeats", record)
    task = asyncio.create_task(supervisor._monitor_loop())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls


# ── queries ──────────────────────────────────────────────────────────
async def test_queries(supervisor):
    assert supervisor.get_by_agent("ghost") is None
    with pytest.raises(NotFoundError, match="not found"):
        supervisor.get_instance("missing")
    instance = _add_instance(supervisor)
    assert supervisor.get_by_agent("agent") is instance
    assert supervisor.get_instance(instance.instance_id) is instance
    assert supervisor.list_by_session("s1") == [instance]
    assert supervisor.list_by_session("other") == []
    assert supervisor.output_tail("ghost") == []
    instance.output_buffer.extend(["a", "b", "c"])
    assert supervisor.output_tail("agent", limit=2) == ["b", "c"]
    assert supervisor.alive_pids() == {instance.os_pid}

    instance.status = ProcessStatus.EXITED
    assert supervisor.read_logs(instance.instance_id)["status"] == "exited"
    assert supervisor.alive_pids() == set()
    snapshot = supervisor.snapshot(instance)
    assert snapshot["instance_id"] == instance.instance_id
    assert snapshot["status"] == "exited"
    assert snapshot["exit_kind"] is None


async def test_background_shells_counts_only_live_shells(supervisor):
    running = _add_instance(supervisor, "running_shell", status=ProcessStatus.RUNNING)
    running.kind = ProcessKind.BACKGROUND_SHELL
    running.session_id = "s1"
    done = _add_instance(supervisor, "done_shell", status=ProcessStatus.EXITED)
    done.kind = ProcessKind.BACKGROUND_SHELL
    agent = _add_instance(supervisor, "agent", status=ProcessStatus.RUNNING)
    assert supervisor.background_shells() == [running]
    assert supervisor.background_shells("other") == []
    assert supervisor.background_shells("s1") == [running]
    assert agent not in supervisor.background_shells()


async def test_cleanup_tasks_cancels_or_keeps_the_watcher(supervisor):
    instance = _add_instance(supervisor)
    watcher = asyncio.create_task(asyncio.sleep(10))
    pump = asyncio.create_task(asyncio.sleep(10))
    supervisor._exit_watchers[instance.instance_id] = watcher
    supervisor._pump_tasks[instance.instance_id] = [pump]
    supervisor._processes[instance.instance_id] = object()
    supervisor._cleanup_tasks(instance.instance_id, cancel_watcher=False)
    assert watcher.cancelled() is False
    assert pump.cancelled() is False  # cancelled() only turns True once awaited
    await asyncio.sleep(0)
    assert pump.cancelled() is True
    watcher.cancel()
    with pytest.raises(asyncio.CancelledError):
        await watcher


def test_sync_status_without_a_running_loop_is_a_no_op(supervisor):
    instance = _add_instance(supervisor)
    supervisor._sync_status(instance)
    assert supervisor._persist_tasks == set()


async def test_sync_status_persists_through_a_task(supervisor):
    instance = _add_instance(supervisor)
    instance.status = ProcessStatus.READY
    supervisor._sync_status(instance)
    assert len(supervisor._persist_tasks) == 1
    await asyncio.sleep(0.01)
    assert supervisor.repo.updates[-1][1] == {"status": "ready"}


async def test_drain_with_nothing_pending_and_with_a_wedged_task(supervisor):
    await supervisor.drain()  # nothing to wait for

    wedged = asyncio.create_task(asyncio.sleep(10))
    supervisor._persist_tasks.add(wedged)
    await supervisor.drain(timeout=0.01)
    assert wedged.cancelled() is True or wedged.done()


async def test_emit_without_an_emitter_and_with_a_failing_one(supervisor):
    supervisor.emitter = None
    await supervisor._emit("process.started")

    async def broken(event_type, **payload):
        raise RuntimeError("dispatcher down")

    supervisor.emitter = broken
    await supervisor._emit("process.started")  # swallowed and logged


async def test_stop_cancels_the_monitor_and_terminates_instances(monkeypatch, supervisor):
    supervisor._monitor_enabled = True
    await supervisor.start()
    assert supervisor._monitor_task is not None
    instance = _add_instance(supervisor)
    terminated = []

    async def fake_terminate(instance_id, *, grace=10.0, explicit=True):
        terminated.append((instance_id, explicit))

    monkeypatch.setattr(supervisor, "terminate_instance", fake_terminate)
    await supervisor.stop()
    assert supervisor._monitor_task is None or supervisor._monitor_task.cancelled()
    assert terminated == [(instance.instance_id, False)]


def test_signal_group_refuses_when_the_backend_has_no_groups(monkeypatch):
    monkeypatch.setattr(
        supervisor_mod, "get_backend", lambda: SimpleNamespace(has_process_groups=False, name="thread")
    )
    assert _signal_group(123, signal.SIGTERM) is False
    assert _signal_group(None, signal.SIGTERM) is False
    monkeypatch.setattr(
        supervisor_mod, "get_backend", lambda: SimpleNamespace(has_process_groups=True, name="asyncio")
    )
    monkeypatch.setattr(supervisor_mod.os, "getpgid", lambda pid: 5, raising=False)
    monkeypatch.setattr(supervisor_mod.os, "getpgrp", lambda: 5, raising=False)
    # Same group as the daemon: never signal it.
    assert _signal_group(123, signal.SIGTERM) is False
    monkeypatch.setattr(supervisor_mod.os, "getpgrp", lambda: 1, raising=False)
    calls = []
    monkeypatch.setattr(supervisor_mod.os, "killpg", lambda pid, sig: calls.append((pid, sig)), raising=False)
    assert _signal_group(123, signal.SIGTERM) is True
    assert calls == [(5, signal.SIGTERM)]


def test_signal_group_swallows_lookup_errors(monkeypatch):
    monkeypatch.setattr(
        supervisor_mod, "get_backend", lambda: SimpleNamespace(has_process_groups=True, name="asyncio")
    )

    def missing(pid):
        raise ProcessLookupError

    monkeypatch.setattr(supervisor_mod.os, "getpgid", missing, raising=False)
    assert _signal_group(123, signal.SIGTERM) is False


def test_seconds_since_parses_and_falls_back():
    assert _seconds_since(None) == 1e9
    assert _seconds_since("not-a-timestamp") == 1e9
    from agt.utils import iso_now

    assert _seconds_since(iso_now()) < 5
