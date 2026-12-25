"""Plugins changing the daemon: components, services, events, broker, processes."""

from __future__ import annotations

import asyncio
import logging
import sys
from types import SimpleNamespace

import pytest

from agt.broker.queues import dlq_name
from agt.exceptions import ProcessError, WorkspaceError
from agt.ipc.client import RuntimeClient
from agt.plugins import NONE, PluginVeto, host
from agt.processes import sandbox
from agt.processes.backend import backend_name, spawn
from agt.processes.models import ProcessExitKind, ProcessInstance, ProcessSpec, ProcessStatus
from agt.runtime import daemon
from agt.runtime.lifecycle import Runtime
from agt.tasks.scheduler import TaskScheduler
from agt.utils import setup_logging
from tests.conftest import wait_for


def _spec(code: str, **kwargs) -> ProcessSpec:
    return ProcessSpec(
        agent_id=kwargs.pop("agent_id", "a1"),
        session_id="s1",
        argv=[sys.executable, "-c", code],
        kind="background_shell",
        **kwargs,
    )


class _Connection:
    """A consumer's end: keeps what it was sent."""

    connection_id = "c1"
    closed = False

    def __init__(self, accepts: bool = True) -> None:
        self.frames: list = []
        self.accepts = accepts

    def send(self, frame) -> bool:
        self.frames.append(frame)
        return self.accepts

    send_event = send


@pytest.fixture
def consumer(runtime):
    connection = _Connection()
    runtime.broker._connection_provider = lambda _id: connection
    return connection


# ── components ───────────────────────────────────────────────────────────────
async def test_every_subsystem_is_built_through_a_component(runtime_config, plugin):
    built: dict[str, object] = {}

    def activate(api):
        @api.filter("component.built")
        def seen(value, *, name, **_):
            built[name] = value

    plugin(activate)
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    try:
        subsystems = {
            name: value
            for name, value in vars(runtime).items()
            if type(value).__module__.startswith("agt.") and name not in {"config", "endpoint"}
        }
        assert len(subsystems) > 30
        for name, value in subsystems.items():
            assert built[f"runtime.{name}"] is value
        for part in ("queues", "producer", "consumers", "router", "acks", "dead_letter"):
            assert built[f"broker.{part}"] is getattr(runtime.broker, part)
    finally:
        await runtime.shutdown(1.0)


async def test_a_subsystem_can_be_subclassed_and_comes_back(runtime_config, plugin):
    def louder(base):
        class Loud(base):
            def status(self):
                return {**super().status(), "loud": True}

        return Loud

    record = plugin(lambda api: api.wrap_component("runtime.broker", louder))
    for expected in (True, False):
        runtime = Runtime(runtime_config, monitor_enabled=False)
        await runtime.start()
        assert ("loud" in runtime.broker.status()) is expected
        await runtime.shutdown(1.0)
        host.unload(record.name)


async def test_a_broken_component_does_not_stop_the_daemon(runtime_config, plugin):
    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    record = plugin(lambda api: api.replace_component("runtime.broker", broken))
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    try:
        assert runtime.broker.status()["running"]
        assert record.errors == ["components[runtime.broker]: RuntimeError: boom"]
    finally:
        await runtime.shutdown(1.0)


# ── lifecycle ────────────────────────────────────────────────────────────────
async def test_lifecycle_points_fire_in_order(runtime_config, plugin):
    order: list[str] = []

    def activate(api):
        @api.around("runtime.start")
        async def start(call_next, runtime):
            order.append("start")
            await call_next(runtime)
            order.append("started")

        @api.on("runtime.assembled")
        async def assembled(runtime, **_):
            assert not runtime.broker.status()["running"]
            order.append("assembled")

        api.on("runtime.ready", lambda runtime, **_: order.append("ready"))
        api.on("runtime.stopping", lambda runtime, **_: order.append(f"stopping {runtime._running}"))

    plugin(activate)
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    await runtime.shutdown(1.0)
    assert order == ["start", "assembled", "ready", "started", "stopping True"]


async def test_a_plugin_cannot_prevent_a_shutdown(runtime_config, plugin):
    def activate(api):
        @api.around("runtime.shutdown")
        async def broken(call_next, runtime, grace):
            raise RuntimeError("no")

    plugin(activate)
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    await runtime.shutdown(1.0)
    assert not runtime._running and not runtime.broker.status()["running"]


async def test_a_second_shutdown_waits_for_the_first(runtime_config, plugin):
    finished: list[bool] = []

    def activate(api):
        @api.around("runtime.shutdown")
        async def slow(call_next, runtime, grace):
            await call_next(runtime, grace)
            await asyncio.sleep(0.05)
            finished.append(True)

    plugin(activate)
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    first = runtime.request_shutdown()
    await asyncio.sleep(0.01)
    await runtime.shutdown(1.0)
    assert finished == [True]
    await first


async def test_the_daemon_run_and_its_pid_file(runtime_config, plugin, tmp_path, monkeypatch):
    monkeypatch.setattr(daemon, "load_config", lambda _path: runtime_config)
    pid = tmp_path / "other.pid"
    seen: list[object] = []

    def activate(api):
        api.filter("daemon.pid_file", lambda path, **_: pid)

        @api.on("runtime.ready")
        def stop(runtime, **_):
            seen.append(pid.exists())
            runtime.request_shutdown()

        @api.around("daemon.run")
        async def run(call_next, config_path, **kwargs):
            return await call_next(config_path, **kwargs) + 40

    plugin(activate)
    assert await daemon.run_daemon(None, monitor_enabled=False) == 40
    assert seen == [True] and not pid.exists()


# ── services ─────────────────────────────────────────────────────────────────
async def test_services_follow_the_plugin_that_owns_them(runtime, plugin):
    log: list[str] = []

    async def beat(rt):
        assert rt is runtime
        log.append("up")
        try:
            await asyncio.Event().wait()
        finally:
            log.append("down")

    async def broken(rt):
        raise RuntimeError("boom")

    def activate(api):
        services = api.registry("runtime.services")
        services.add("beat", beat)
        services.add("broken", broken)

    record = plugin(activate)
    await wait_for(lambda: log == ["up"] and record.errors, interval=0.01)
    assert "boom" in record.errors[0]
    assert runtime.services.names() == ["beat"]
    host.unload(record.name)
    await wait_for(lambda: log == ["up", "down"], interval=0.01)
    assert runtime.services.names() == []


async def test_services_stop_while_the_database_is_open(runtime_config, plugin):
    stopped: list[object] = []

    async def service(runtime):
        try:
            await asyncio.Event().wait()
        finally:
            stopped.append(await runtime.db.fetch_one("SELECT 1 AS one"))

    plugin(lambda api: api.registry("runtime.services").add("svc", service))
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    await asyncio.sleep(0)
    await runtime.shutdown(1.0)
    assert len(stopped) == 1


# ── events ───────────────────────────────────────────────────────────────────
async def test_events_can_be_rewritten_dropped_and_observed(runtime, plugin):
    seen: list[str] = []

    def activate(api):
        @api.filter("event.emit")
        def policy(event, **_):
            if event.event_type == "x.secret":
                raise PluginVeto("private")
            if event.event_type == "x.loud":
                return event.model_copy(update={"payload": {"text": event.payload["text"].lower()}})
            return None

        api.on("event.dispatched", lambda event, **_: seen.append(event.event_type))

    record = plugin(activate)

    async def types() -> dict[str, dict]:
        page = await runtime.events_store.query(limit=1000)
        return {row["event_type"]: row["payload"] for row in page["items"]}

    await runtime.emit("x.secret")
    await runtime.emit("x.loud", text="HEY")
    assert (await types())["x.loud"] == {"text": "hey"}
    assert "x.secret" not in await types()
    assert seen == ["x.loud"]
    host.unload(record.name)
    await runtime.emit("x.secret")
    assert "x.secret" in await types()


async def test_a_plugins_own_event_type_reaches_clients(runtime, client: RuntimeClient):
    got: list = []
    client.on_push("event", got.append)
    await client.subscribe_events(["my-plugin.*"])
    await runtime.emit("my-plugin.tick", n=1)
    await wait_for(lambda: got, interval=0.02)
    assert got[0].payload["event_type"] == "my-plugin.tick" and got[0].payload["payload"] == {"n": 1}


# ── broker ───────────────────────────────────────────────────────────────────
async def test_broker_publish_deliver_and_settle(runtime, consumer, plugin):
    settled: list[tuple] = []
    delivered: list[str] = []

    def activate(api):
        @api.around("broker.publish")
        async def stamp(call_next, **message):
            return await call_next(**{**message, "payload": {**message["payload"], "stamped": True}})

        @api.around("broker.deliver")
        async def deliver(call_next, message, *rest):
            delivered.append(message.message_id)
            return await call_next(message, *rest)

        @api.around("broker.settle")
        async def settle(call_next, action, delivery_id, **options):
            settled.append((action, options))
            return await call_next("ack", delivery_id)

    record = plugin(activate)
    await runtime.broker.subscribe_queue(consumer, "jobs")
    sent = await runtime.broker.publish(queue="jobs", payload={"n": 1})
    push = consumer.frames[-1].payload
    assert push["message"]["payload"] == {"n": 1, "stamped": True}
    assert delivered == [sent["message_id"]]
    assert "acked" in await runtime.broker.nack(push["delivery_id"], requeue=False)
    assert settled == [("nack", {"requeue": False})]

    host.unload(record.name)
    await runtime.broker.publish(queue="jobs", payload={"n": 2})
    assert consumer.frames[-1].payload["message"]["payload"] == {"n": 2}


async def test_a_handler_that_fails_a_delivery_loses_no_message(runtime, consumer, plugin):
    def activate(api):
        @api.around("broker.deliver")
        async def broken(call_next, *args):
            await call_next(*args)
            raise RuntimeError("boom")

    record = plugin(activate)
    await runtime.broker.queues.ensure("jobs")
    runtime.broker.consumers.register("c1", "jobs")
    with pytest.raises(RuntimeError, match="boom"):
        await runtime.broker.publish(queue="jobs", payload={})
    assert runtime.broker.queues.get("jobs").depth() == 1
    assert runtime.broker.acks.inflight_count() == 0
    host.unload(record.name)
    assert await runtime.broker.try_deliver("jobs") == 1


async def test_retry_routing_and_dead_letter_policy(runtime, consumer, plugin):
    consumer.accepts = False

    def activate(api):
        api.filter("broker.exhausted", lambda exhausted, message, **_: True)
        api.filter("broker.dlq_name", lambda name, queue, **_: f"dead/{queue}")

        @api.around("broker.queue.create")
        async def small(call_next, name, **options):
            return await call_next(name, **{**options, "capacity": 7})

    record = plugin(activate)
    await runtime.broker.subscribe_queue(consumer, "jobs")
    await runtime.broker.publish(queue="jobs", payload={})
    assert runtime.broker.queues.get("jobs").capacity == 7
    assert runtime.broker.queues.get("dead/jobs").depth() == 1
    host.unload(record.name)
    assert dlq_name("jobs") == "jobs.dlq"


async def test_consumer_selection_and_fanout(runtime, consumer, plugin):
    def activate(api):
        api.around("broker.select_consumer", lambda call_next, queue: None)
        api.around("broker.fanout", lambda call_next, topic, *rest: call_next("renamed", *rest))

    plugin(activate)
    await runtime.broker.subscribe_queue(consumer, "jobs")
    await runtime.broker.publish(queue="jobs", payload={})
    assert consumer.frames == []
    runtime.broker.subscribe_topic(consumer, "renamed")
    await runtime.broker.publish(topic="original", payload={})
    assert consumer.frames[-1].payload["topic"] == "renamed"


# ── processes ────────────────────────────────────────────────────────────────
async def test_spawn_spec_environment_and_output(runtime, plugin):
    def activate(api):
        @api.filter("process.spec")
        def spec(value, **_):
            value.argv = [sys.executable, "-c", "import os, time; print(os.environ['EXTRA']); print('noise', flush=True); time.sleep(0.3)"]

        api.filter("process.environment", lambda env, **_: {**env, "EXTRA": "hello"})

        @api.filter("process.output")
        def output(line, **_):
            if line == "noise":
                raise PluginVeto
            return line.upper()

    plugin(activate)
    instance = await runtime.supervisor.spawn(_spec("print('original')"))
    await wait_for(lambda: instance.output_buffer, interval=0.02)
    await wait_for(lambda: instance.status is ProcessStatus.EXITED, interval=0.02)
    assert instance.output_buffer == ["[stdout] HELLO"]


async def test_a_veto_refuses_a_spawn_and_a_component_decides_restarts(runtime, plugin):
    def activate(api):
        @api.around("process.spawn")
        async def refuse(call_next, spec, **kwargs):
            if spec.agent_id == "forbidden":
                raise ProcessError("not here")
            return await call_next(spec, **kwargs)

    record = plugin(activate)
    with pytest.raises(ProcessError, match="not here"):
        await runtime.supervisor.spawn(_spec("", agent_id="forbidden"))
    host.unload(record.name)
    assert (await runtime.supervisor.spawn(_spec("", agent_id="forbidden"))).os_pid


async def test_restart_policy_can_revive_a_shell_and_stop_an_agent(runtime, plugin):
    supervisor = runtime.supervisor

    def activate(api):
        @api.filter("process.restart")
        def policy(delay, *, instance, attempt, **_):
            return 0.01 if instance.agent_id == "shell" and attempt == 1 else NONE

    record = plugin(activate)
    await supervisor.spawn(_spec("raise SystemExit(3)", agent_id="shell"))
    await wait_for(lambda: len(supervisor.restart_history) == 1, interval=0.02)
    await wait_for(lambda: supervisor.get_by_agent("shell").restart_count == 1, interval=0.02)
    assert supervisor.get_by_agent("shell").kind == "background_shell"

    agent = ProcessInstance(agent_id="agent", restart_policy="always", argv=["true"])
    await supervisor._maybe_restart(agent, ProcessExitKind.FAILURE)
    assert "agent" not in supervisor._restart_tasks
    host.unload(record.name)
    assert supervisor._restart_delay(agent, ProcessExitKind.FAILURE) is not None


async def test_backends_and_kinds_are_tables(plugin):
    used: list[list[str]] = []

    class Recording:
        name = "recording"
        has_process_groups = False

        async def spawn(self, argv, **_):
            used.append(argv)
            return SimpleNamespace(pid=1)

    def activate(api):
        api.registry("processes.backends").add("recording", Recording())
        api.filter("process.backend", lambda name, **_: "recording")
        api.registry("processes.kinds").add("worker", True)

        @api.around("process.exec")
        async def prefix(call_next, argv, **kwargs):
            return await call_next(["nice", *argv], **kwargs)

    record = plugin(activate)
    await spawn(["true"])
    assert used == [["nice", "true"]]
    assert ProcessInstance(kind="worker").heartbeats
    host.unload(record.name)
    assert backend_name() == "asyncio"
    assert not ProcessInstance(kind="worker").heartbeats


def test_an_unknown_default_backend_is_ignored(plugin):
    plugin(lambda api: api.filter("process.backend", lambda name, **_: "missing"))
    assert backend_name() == "asyncio"


def test_sandbox_launch(plugin):
    env = {"AGT_MODEL": "m", "TOKEN": "t"}

    def activate(api):
        api.registry("sandbox.guest_env").add("TOKEN", True)
        api.registry("sandbox.guest_env").remove("AGT_MODEL")
        api.filter("sandbox.command", lambda command, **_: ["sudo", *command])
        api.filter("sandbox.mounts", lambda mounts, **_: [*mounts, ("/a", "/b")])

    record = plugin(activate)
    assert sandbox.guest_environment(env) == {"TOKEN": "t"}
    assert sandbox.sandbox_mounts({}) == [("/a", "/b")]
    assert sandbox.sandbox_command(["x"], binary="wasmer")[:2] == ["sudo", "wasmer"]
    host.unload(record.name)
    assert sandbox.guest_environment(env) == {"AGT_MODEL": "m"}


# ── scheduler, paths, logging ────────────────────────────────────────────────
async def test_scheduler_order_and_choice(plugin):
    assigned: list[tuple[str, str]] = []

    async def list_all(status):
        return [{"id": "t1", "session_id": "s"}, {"id": "t2", "session_id": "s"}]

    async def agents(session_id):
        return [{"id": "a1", "status": "idle"}, {"id": "a2", "status": "idle"}]

    async def assign(task, agent):
        assigned.append((task, agent))

    scheduler = TaskScheduler(SimpleNamespace(list_all=list_all, assign=assign), SimpleNamespace(list=agents))

    def activate(api):
        api.filter("scheduler.tasks", lambda tasks, **_: tasks[::-1])
        api.around("scheduler.pick", lambda call_next, idle, task: idle[-1] if task["id"] == "t2" else None)

    record = plugin(activate)
    assert await scheduler.sweep() == 1
    host.unload(record.name)
    await scheduler.sweep()
    assert assigned == [("t2", "a2"), ("t1", "a1"), ("t2", "a2")]


def test_tool_paths_can_be_judged_differently(runtime_config, plugin, tmp_path):
    runtime = Runtime(runtime_config)
    with pytest.raises(WorkspaceError):
        runtime._validate_tool_path(str(tmp_path), "/etc/hosts")
    plugin(lambda api: api.around("runtime.validate_tool_path", lambda call_next, root, path: path))
    assert runtime._validate_tool_path(str(tmp_path), "/etc/hosts") == "/etc/hosts"


def test_logging_setup(plugin):
    extra = logging.NullHandler()

    def activate(api):
        @api.around("logging.setup")
        def setup(call_next, level, log_file):
            call_next("DEBUG", log_file)
            logging.getLogger("agt").addHandler(extra)

    record = plugin(activate)
    root = logging.getLogger("agt")
    try:
        setup_logging("INFO")
        assert root.level == logging.DEBUG and extra in root.handlers
        host.unload(record.name)
        setup_logging("INFO")
        assert root.level == logging.INFO and extra not in root.handlers
    finally:
        root.handlers.clear()
        root.setLevel(logging.NOTSET)
        root.propagate = True


def test_the_endpoint_moves_for_the_daemon_and_its_clients(runtime_config, plugin):
    from agt.ipc.transport import Endpoint, endpoint_from_config

    before = endpoint_from_config(runtime_config.runtime)
    record = plugin(lambda api: api.filter("ipc.endpoint", lambda end, **_: Endpoint("tcp", "127.0.0.1:7")))
    assert endpoint_from_config(runtime_config.runtime).port == 7
    host.unload(record.name)
    assert endpoint_from_config(runtime_config.runtime) == before
