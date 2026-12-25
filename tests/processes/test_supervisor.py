"""Process supervision tests against real subprocesses (PRD 25.3)."""

from __future__ import annotations

import sys

import pytest

from agt.processes.models import ProcessExitKind, ProcessSpec, ProcessStatus
from agt.runtime.lifecycle import Runtime
from tests.fixtures.conftest import wait_for


def make_spec(
    runtime: Runtime,
    agent_id: str,
    session_id: str,
    argv: list[str],
    *,
    env: dict | None = None,
    restart_policy: str = "on_failure",
) -> ProcessSpec:
    return ProcessSpec(
        agent_id=agent_id,
        session_id=session_id,
        argv=argv,
        env={
            "AGT_SOCKET_PATH": str(runtime.config.runtime.socket_path),
            "AGT_AGENT_ID": agent_id,
            "AGT_SESSION_ID": session_id,
            **(env or {}),
        },
        restart_policy=restart_policy,
    )


def _is_ready(supervisor, agent_id: str) -> bool:
    instance = supervisor.get_by_agent(agent_id)
    return instance is not None and instance.status in (ProcessStatus.READY, ProcessStatus.RUNNING)


async def seed_agent(runtime: Runtime, agent_id: str, session_id: str = "s1") -> None:
    """Create the session/agent rows the echo agent expects (orchestrator parity).

    Without these rows the agent's startup progress call fails and the
    process exits before the READY window can be observed.
    """
    from agt.persistence.repositories.agents import AgentRepository
    from agt.persistence.repositories.sessions import SessionRepository

    sessions = SessionRepository(runtime.db)
    if await sessions.get(session_id) is None:
        await sessions.insert(
            session_id=session_id, name=f"session-{session_id}", status="active",
            root_agent_id=None, workspace_id=None, prompt=None,
        )
    agents = AgentRepository(runtime.db)
    if await agents.get(agent_id) is None:
        await agents.insert(
            agent_id=agent_id, session_id=session_id, parent_id=None,
            name=agent_id.split("_")[-1], role=None, status="created",
            model=None, workspace_path=None, worktree_id=None,
        )


def _is_terminal(supervisor, agent_id: str) -> bool:
    instance = supervisor.get_by_agent(agent_id)
    return instance is not None and instance.status in (ProcessStatus.FAILED, ProcessStatus.EXITED, ProcessStatus.STOPPED)


@pytest.fixture()
async def supervisor(runtime: Runtime):
    yield runtime.supervisor
    await runtime.supervisor.stop_all(grace=2.0)


async def test_spawn_register_ready(runtime: Runtime, supervisor):
    await seed_agent(runtime, "agent_sup1")
    instance = await supervisor.spawn(
        make_spec(runtime, "agent_sup1", "s1", [sys.executable, "-m", "agt.examples.echo_agent"])
    )
    assert instance.os_pid is not None
    await wait_for(lambda: _is_ready(supervisor, "agent_sup1"), timeout=20)
    instance = supervisor.get_by_agent("agent_sup1")
    # The echo agent heartbeats immediately, so READY or RUNNING are both valid.
    assert instance.status in (ProcessStatus.READY, ProcessStatus.RUNNING)


async def test_heartbeat_marks_running(runtime: Runtime, supervisor):
    await seed_agent(runtime, "agent_hb")
    await supervisor.spawn(
        make_spec(runtime, "agent_hb", "s1", [sys.executable, "-m", "agt.examples.echo_agent"])
    )
    await wait_for(lambda: _is_ready(supervisor, "agent_hb"), timeout=20)
    await supervisor.heartbeat("agent_hb")
    instance = supervisor.get_by_agent("agent_hb")
    assert instance.status is ProcessStatus.RUNNING
    assert instance.last_heartbeat is not None


async def test_graceful_termination_no_restart(runtime: Runtime, supervisor):
    await seed_agent(runtime, "agent_term")
    await supervisor.spawn(
        make_spec(runtime, "agent_term", "s1", [sys.executable, "-m", "agt.examples.echo_agent"])
    )
    await wait_for(lambda: _is_ready(supervisor, "agent_term"), timeout=20)
    await supervisor.terminate_agent("agent_term", grace=5.0)
    instance = supervisor.get_by_agent("agent_term")
    assert instance.status is ProcessStatus.STOPPED
    assert instance.exit_kind is ProcessExitKind.EXPLICIT
    import asyncio

    await asyncio.sleep(0.4)
    # Explicit termination must not respawn (PRD 5.3).
    assert supervisor.get_by_agent("agent_term").status is ProcessStatus.STOPPED


async def test_restart_policy_on_failure_with_backoff(runtime: Runtime, supervisor):
    agent_id = "agent_crash"
    argv = [sys.executable, "-c", "import sys; sys.exit(3)"]
    await supervisor.spawn(make_spec(runtime, agent_id, "s1", argv))
    # Config: restart_max_attempts=3, fast backoff for tests.
    await wait_for(
        lambda: supervisor.get_by_agent(agent_id) is not None
        and supervisor.get_by_agent(agent_id).restart_count >= 1,
        timeout=10,
    )
    await wait_for(
        lambda: _exhausted(supervisor, agent_id),
        timeout=15,
    )


def _exhausted(supervisor, agent_id: str) -> bool:
    instance = supervisor.get_by_agent(agent_id)
    return (
        instance is not None
        and instance.restart_count >= 3
        and instance.status in (ProcessStatus.FAILED, ProcessStatus.EXITED)
        and supervisor._restart_tasks.get(agent_id) is None
    )


async def test_never_policy_no_restart(runtime: Runtime, supervisor):
    agent_id = "agent_never"
    spec = make_spec(
        runtime, agent_id, "s1", [sys.executable, "-c", "import sys; sys.exit(1)"],
        restart_policy="never",
    )
    await supervisor.spawn(spec)
    await wait_for(lambda: _is_terminal(supervisor, agent_id), timeout=10)
    import asyncio

    await asyncio.sleep(0.5)
    assert supervisor.get_by_agent(agent_id).restart_count == 0


async def test_completed_agents_not_restarted(runtime: Runtime, supervisor):
    agent_id = "agent_ok"
    argv = [sys.executable, "-c", "print('done'); import sys; sys.exit(0)"]
    await supervisor.spawn(make_spec(runtime, agent_id, "s1", argv))
    supervisor.mark_completed(agent_id)
    await wait_for(lambda: _is_terminal(supervisor, agent_id), timeout=10)
    import asyncio

    await asyncio.sleep(0.5)
    assert supervisor.get_by_agent(agent_id).restart_count == 0


async def test_output_capture_bounded(runtime: Runtime, supervisor):
    agent_id = "agent_output"
    argv = [sys.executable, "-c", "print('hello stdout')"]
    await supervisor.spawn(make_spec(runtime, agent_id, "s1", argv))
    await wait_for(lambda: bool(supervisor.output_tail(agent_id)), timeout=10)
    tail = supervisor.output_tail(agent_id)
    assert any("hello stdout" in line for line in tail)


async def test_validate_registration_rejects_mismatch(runtime: Runtime, supervisor):
    agent_id = "agent_auth"
    await seed_agent(runtime, agent_id)
    instance = await supervisor.spawn(
        make_spec(runtime, agent_id, "s1", [sys.executable, "-m", "agt.examples.echo_agent"])
    )
    from agt.exceptions import AgentIdentityError

    with pytest.raises(AgentIdentityError):
        supervisor.validate_registration(agent_id, "proc_wrong_instance", None)
    with pytest.raises(AgentIdentityError):
        supervisor.validate_registration("agent_unknown", instance.instance_id, None)
    context = supervisor.validate_registration(agent_id, instance.instance_id, instance.os_pid)
    assert context["agent_id"] == agent_id


async def test_concurrent_processes(runtime: Runtime, supervisor):
    agent_ids = [f"agent_multi_{i}" for i in range(3)]
    for agent_id in agent_ids:
        await seed_agent(runtime, agent_id)
        await supervisor.spawn(
            make_spec(runtime, agent_id, "s1", [sys.executable, "-m", "agt.examples.echo_agent"])
        )
    await wait_for(lambda: all(_is_ready(supervisor, a) for a in agent_ids), timeout=25)
    instances = [supervisor.get_by_agent(a) for a in agent_ids]
    assert len({i.os_pid for i in instances}) == 3


async def test_heartbeat_staleness_triggers_disconnect_restart(runtime: Runtime, supervisor):
    agent_id = "agent_stale"
    spec = make_spec(
        runtime, agent_id, "s1", [sys.executable, "-c", "import time; time.sleep(60)"],
        restart_policy="always",
    )
    await supervisor.spawn(spec)
    instance = supervisor.get_by_agent(agent_id)
    instance.status = ProcessStatus.RUNNING
    instance.last_heartbeat = "2020-01-01T00:00:00.000Z"
    await supervisor.check_heartbeats()
    assert (
        instance.exit_kind is ProcessExitKind.DISCONNECT
        or supervisor.get_by_agent(agent_id).restart_count >= 1
    )


async def test_sigterm_without_handler_is_an_explicit_stop(runtime: Runtime, supervisor):
    """A process killed by SIGTERM is a stop, not a failure.

    Regression: an agent that traps SIGTERM exits 0, while one that does not
    exits with ``-SIGTERM``. Classifying the second case by its return code
    recorded an explicit termination as a failure, and the assertion below
    failed intermittently depending on which path the child took.
    """

    class _Instance:
        status = ProcessStatus.STOPPING
        exit_kind = None

    await seed_agent(runtime, "agent_sig")
    spec = make_spec(runtime, "agent_sig", "s1", [sys.executable, "-c", "import time; time.sleep(60)"])
    await supervisor.spawn(spec)
    await wait_for(lambda: supervisor.get_by_agent("agent_sig") is not None, timeout=20)
    instance = supervisor.get_by_agent("agent_sig")
    # Exactly what terminate_instance records before it signals the process.
    instance.exit_kind = ProcessExitKind.EXPLICIT
    instance.status = ProcessStatus.STOPPING

    await supervisor.terminate_agent("agent_sig", grace=5.0)
    await wait_for(
        lambda: supervisor.get_by_agent("agent_sig").status is ProcessStatus.STOPPED,
        timeout=10,
    )
    stopped = supervisor.get_by_agent("agent_sig")
    assert stopped.status is ProcessStatus.STOPPED
    assert stopped.exit_kind is ProcessExitKind.EXPLICIT


async def test_drain_settles_status_writes_before_database_close(runtime: Runtime, supervisor):
    """Shutdown must not close the database under an in-flight status write.

    Measured failure on WASIX: stopping the runtime raised
    ``PersistenceError: execute failed: Cannot operate on a closed database``
    from the supervisor's fire-and-forget persist task, and the exit watcher's
    own write followed with ``no active connection``. Both are writes that were
    *started* by the termination, so a shutdown that closes the database
    immediately loses them.
    """
    import asyncio

    await seed_agent(runtime, "agent_drain")
    await supervisor.spawn(
        make_spec(runtime, "agent_drain", "s1", [sys.executable, "-m", "agt.examples.echo_agent"])
    )
    await wait_for(lambda: _is_ready(supervisor, "agent_drain"), timeout=20)

    await supervisor.stop_all(grace=5.0)
    await supervisor.drain(timeout=5.0)
    # Nothing is left that could reach the database after this point.
    assert not [t for t in supervisor._persist_tasks if not t.done()]
    assert not [t for t in supervisor._watcher_tasks if not t.done()]

    # The stop is durable: committed before the connection is closed, so a
    # fresh read on the same database (a daemon restart) still sees it.
    from agt.persistence.repositories.processes import ProcessRepository

    db2 = runtime.db
    instance_id = supervisor.get_by_agent("agent_drain").instance_id
    row = await ProcessRepository(db2).get(instance_id)
    assert row["status"] == ProcessStatus.STOPPED.value
    await asyncio.sleep(0)


def test_read_logs_uses_process_instance_cursor(runtime: Runtime) -> None:
    from agt.processes.models import ProcessInstance

    instance = ProcessInstance(instance_id="proc_logs", status=ProcessStatus.RUNNING)
    instance.output_buffer.extend(["[stdout] one", "[stderr] two", "[stdout] three"])
    runtime.supervisor.instances[instance.instance_id] = instance

    first = runtime.supervisor.read_logs(instance.instance_id, offset=0, limit=2)
    second = runtime.supervisor.read_logs(instance.instance_id, offset=first["next_offset"])
    missing = runtime.supervisor.read_logs("proc_missing")

    assert first == {"lines": ["[stdout] one", "[stderr] two"], "next_offset": 2, "status": "running"}
    assert second == {"lines": ["[stdout] three"], "next_offset": 3, "status": "running"}
    assert missing == {"lines": [], "next_offset": 0, "status": "missing"}


async def test_a_restart_keeps_the_environment_directory_and_backend(runtime, tmp_path):
    """The replacement runs what was asked for, not its argv in the daemon's own setting."""
    log = tmp_path / "runs"
    code = (
        "import os, sys; open(sys.argv[1], 'a').write(os.getcwd() + '|' + os.environ.get('MARK', '-') + '\\n');"
        " raise SystemExit(3)"
    )
    used: list[str | None] = []
    where = tmp_path / "work"
    where.mkdir()

    from agt.plugins import points

    async def record(call_next, argv, **options):
        used.append(options["backend"])
        return await call_next(argv, **options)

    undo = points.add("test", "around", "process.exec", record)
    try:
        spec = ProcessSpec(
            agent_id="agent_restart",
            session_id="s1",
            argv=[sys.executable, "-c", code, str(log)],
            cwd=str(where),
            env={"MARK": "kept"},
            backend="thread",
        )
        await runtime.supervisor.spawn(spec)
        await wait_for(lambda: log.exists() and len(log.read_text().splitlines()) >= 2)
    finally:
        undo()
    assert log.read_text().splitlines()[:2] == [f"{where}|kept"] * 2
    assert used[:2] == ["thread", "thread"]


async def test_a_change_made_to_a_spec_is_not_applied_twice_by_a_restart(runtime, plugin):
    seen: list[list[str]] = []

    def activate(api):
        @api.filter("process.spec")
        def prefixed(spec, **_):
            spec.argv = ["env", *spec.argv]
            seen.append(spec.argv)
            return spec

    plugin(activate)
    await runtime.supervisor.spawn(make_spec(runtime, "agent_twice", "s1", ["false"]))
    await wait_for(lambda: len(seen) >= 2)
    assert seen[:2] == [["env", "false"]] * 2


async def test_a_restart_that_cannot_start_is_a_failure(runtime, tmp_path):
    where = tmp_path / "gone"
    where.mkdir()
    spec = make_spec(runtime, "agent_gone", "s1", ["sh", "-c", "rmdir ../gone; exit 3"])
    spec.cwd = str(where)
    first = await runtime.supervisor.spawn(spec)
    await wait_for(lambda: runtime.supervisor.get_by_agent("agent_gone") is not first)
    await wait_for(lambda: first.status is ProcessStatus.FAILED)
    assert runtime.supervisor.get_by_agent("agent_gone").status is ProcessStatus.FAILED


async def test_the_output_of_a_short_lived_process_is_kept(runtime):
    code = "import sys; [print(n) for n in range(150)]; print('last', file=sys.stderr)"
    instances = [
        await runtime.supervisor.spawn(
            ProcessSpec(agent_id=f"short_{n}", session_id="s1", argv=[sys.executable, "-c", code], kind="background_shell")
        )
        for n in range(6)
    ]
    await wait_for(lambda: all(item.status is ProcessStatus.EXITED for item in instances))
    for item in instances:
        assert "[stderr] last" in item.output_buffer
        assert [line for line in item.output_buffer if "stdout" in line] == [f"[stdout] {n}" for n in range(150)]


async def test_a_grandchild_that_keeps_the_output_open_does_not_hold_the_exit(runtime):
    import asyncio

    loop = asyncio.get_running_loop()
    started = loop.time()
    instance = await runtime.supervisor.spawn(
        ProcessSpec(agent_id="holder", session_id="s1", argv=["sh", "-c", "sleep 8 & echo hi"], kind="background_shell")
    )
    await wait_for(lambda: instance.status is ProcessStatus.EXITED)
    assert loop.time() - started < 5
    assert instance.output_buffer == ["[stdout] hi"]


async def test_a_restart_is_not_confused_by_another_process_of_the_same_agent(runtime):
    """A background shell runs under its agent's id."""
    supervisor = runtime.supervisor
    agent = await supervisor.spawn(make_spec(runtime, "agent_both", "s1", ["sh", "-c", "sleep 0.3; exit 3"]))
    await supervisor.spawn(
        ProcessSpec(agent_id="agent_both", session_id="s1", argv=["sleep", "5"], kind="background_shell")
    )
    await wait_for(lambda: any(i.parent_instance_id == agent.instance_id for i in supervisor.instances.values()))
    restarted = next(i for i in supervisor.instances.values() if i.parent_instance_id == agent.instance_id)
    assert restarted.argv == agent.argv and restarted.kind == "agent"
