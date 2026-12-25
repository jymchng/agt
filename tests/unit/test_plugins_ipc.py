"""Plugins changing the IPC API: methods, authorization, frames, clients, reload."""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace

import pytest

import agt
from agt.config.models import RuntimeSection
from agt.exceptions import AgtError, AuthorizationError
from agt.ipc.client import RuntimeClient
from agt.ipc.messages import new_frame
from agt.ipc.protocol import KIND_AGENT
from agt.ipc.sockets import SocketDirectory, ensure_socket_directory
from agt.ipc.transport import (
    TRANSPORTS,
    Endpoint,
    Transport,
    TransportError,
    connect_stream,
    endpoint_from_config,
    start_server,
)
from agt.plugins import NO_PLUGINS_ENV, PluginVeto, bootstrap, host
from agt.plugins.reference import collect
from agt.runtime.lifecycle import Runtime
from agt.runtime.reload import reload_config, set_config_value
from agt.runtime.usage import estimate_tokens
from tests.conftest import wait_for

AGENT = SimpleNamespace(client_kind=KIND_AGENT, agent_id="a1", process_instance_id="p1", connection_id="c1")


@pytest.fixture
def user_plugin():
    """Write a plugin file where agt looks for the user's."""
    from agt.config.paths import config_file_path

    directory = config_file_path().parent / "plugins"
    directory.mkdir(parents=True)

    def write(name: str, body: str) -> None:
        (directory / f"{name}.py").write_text(textwrap.dedent(body), encoding="utf-8")

    return write


# ── methods ──────────────────────────────────────────────────────────────────
async def test_methods_are_added_wrapped_and_removed_while_serving(runtime, client, plugin):
    async def echo(api, conn, frame):
        return {"echo": frame.payload, "db": api.runtime.db is not None, "by": conn.client_kind}

    def louder(previous):
        async def handler(api, conn, frame):
            return {**await previous(api, conn, frame), "loud": True}

        return handler

    def activate(api):
        methods = api.registry("ipc.methods")
        methods.add("my.echo", echo)
        methods.wrap("runtime.stats", louder)
        methods.remove("broker.drain")

    record = plugin(activate)
    assert await client.request("my.echo", {"a": 1}) == {"echo": {"a": 1}, "db": True, "by": "cli"}
    assert (await client.request("runtime.stats"))["loud"]
    methods = (await client.request("runtime.capabilities"))["methods"]
    assert "my.echo" in methods and "broker.drain" not in methods
    host.unload(record.name)
    with pytest.raises(AgtError, match=r"unknown request type 'my\.echo'"):
        await client.request("my.echo")
    assert "loud" not in await client.request("runtime.stats")
    assert "broker.drain" in (await client.request("runtime.capabilities"))["methods"]


async def test_a_subclassed_router_still_serves_its_own_methods(runtime_config, plugin):
    def mine(base):
        class Router(base):
            async def _runtime_stats(self, conn, frame):
                return {"mine": True}

        return Router

    plugin(lambda api: api.wrap_component("runtime.api", mine))
    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    client = RuntimeClient(str(runtime_config.runtime.socket_path))
    try:
        await client.connect()
        assert await client.request("runtime.stats") == {"mine": True}
    finally:
        await client.close()
        await runtime.shutdown(1.0)


# ── authorization ────────────────────────────────────────────────────────────
async def test_authorization_rules_by_method_and_pattern(client, plugin):
    async def no_agents(api, conn, frame):
        raise AuthorizationError(f"{frame.type} is closed")

    def activate(api):
        rules = api.registry("ipc.authorization")
        rules.add("broker.*", no_agents)
        rules.add("runtime.stats", lambda api, conn, frame: 1 / 0)

    record = plugin(activate)
    with pytest.raises(AgtError, match=r"broker.status is closed") as refused:
        await client.request("broker.status")
    assert refused.value.code == "FORBIDDEN"
    # A rule that is itself broken refuses.
    with pytest.raises(AgtError, match="division by zero"):
        await client.request("runtime.stats")
    host.unload(record.name)
    assert (await client.request("broker.status"))["running"]


@pytest.mark.parametrize("method", ["plugins.reload", "session.plan.decide"])
async def test_agents_may_not_call_client_methods(runtime, method):
    with pytest.raises(AuthorizationError, match="reserved for client connections"):
        await runtime.api.handle_frame(AGENT, new_frame(method))


@pytest.mark.parametrize("method", ["agent.complete", "agent.fail", "agent.progress"])
async def test_agents_report_only_for_themselves(runtime, method):
    with pytest.raises(AgtError, match="only the agent's own connection"):
        await runtime.api.handle_frame(AGENT, new_frame(method, {"agent_id": "other"}))


async def test_a_rule_can_be_lifted(runtime, client, plugin):
    with pytest.raises(AgtError, match="reserved for agent connections"):
        await client.request("agent.heartbeat")
    plugin(lambda api: api.registry("ipc.authorization").remove("agent.heartbeat"))
    assert await client.request("agent.heartbeat") == {"ok": True}


async def test_client_kinds_and_the_handshake(runtime, plugin):
    socket = str(runtime.config.runtime.socket_path)

    def activate(api):
        api.registry("ipc.client_kinds").add("web", True)

        @api.around("ipc.authenticate")
        async def hello(call_next, conn, payload):
            return {**await call_next(conn, payload), "motd": "hi"}

    record = plugin(activate)
    client = RuntimeClient(socket)
    assert (await client.connect(client_kind="web"))["motd"] == "hi"
    await client.close()
    host.unload(record.name)
    client = RuntimeClient(socket)
    with pytest.raises(AgtError, match="client_kind must be one of"):
        await client.connect(client_kind="web")
    await client.close()


# ── frames, reports, events ──────────────────────────────────────────────────
async def test_every_frame_passes_one_point(client, plugin):
    seen: list[str] = []

    def activate(api):
        @api.around("ipc.request")
        async def gate(call_next, conn, frame):
            seen.append(frame.type)
            if frame.type == "runtime.stats":
                raise PluginVeto("not today")
            if frame.type == "made.up":
                return {"answered": True}
            return await call_next(conn, frame)

    record = plugin(activate)
    await client.ping()
    assert await client.request("made.up") == {"answered": True}
    with pytest.raises(AgtError, match="not today") as refused:
        await client.request("runtime.stats")
    assert refused.value.code == "FORBIDDEN"
    assert seen == ["ping", "made.up", "runtime.stats"]
    host.unload(record.name)
    assert "sessions" in await client.request("runtime.stats")


async def test_an_unauthenticated_client_is_still_refused(runtime):
    reader, writer = await asyncio.open_unix_connection(str(runtime.config.runtime.socket_path))
    writer.write(new_frame("runtime.status", correlation_id="x").model_dump_json().encode() + b"\n")
    assert b'"UNAUTHORIZED"' in await reader.readline()
    writer.close()


async def test_status_capabilities_and_usage_are_filtered(client, plugin):
    scopes: list[str] = []

    def activate(api):
        api.filter("runtime.status", lambda report, runtime, **_: {**report, "extra": runtime._running})
        api.filter("ipc.capabilities", lambda report, **_: {**report, "features": ["x"]})
        api.around("usage.estimate_tokens", lambda call_next, characters: call_next(characters) + 1000)

        @api.filter("usage.report")
        def usage(report, *, scope, **_):
            scopes.append(scope)
            return {**report, "cost_usd": 1.5}

    record = plugin(activate)
    assert (await client.request("runtime.status"))["extra"] is True
    assert (await client.request("runtime.capabilities"))["features"] == ["x"]
    assert (await client.request("runtime.usage"))["cost_usd"] == 1.5
    assert scopes == ["runtime", "usage"]
    assert estimate_tokens(4) == 1001
    host.unload(record.name)
    assert "extra" not in await client.request("runtime.status")
    assert estimate_tokens(4) == 1


async def test_events_are_filtered_per_client_and_on_the_client_side(runtime, client, plugin):
    got: list = []
    client.on_push("event", lambda frame: got.append(frame.payload))
    await client.subscribe_events(["x.*"])

    def activate(api):
        @api.filter("ipc.event")
        def outgoing(frame, *, event, connection, **_):
            if event.event_type == "x.hidden":
                raise PluginVeto
            return frame.model_copy(update={"payload": {**frame.payload, "to": connection.client_kind}})

        @api.filter("ipc.client.push")
        def incoming(frame, **_):
            if frame.payload.get("event_type") == "x.unwanted":
                raise PluginVeto

    record = plugin(activate)
    for name in ("x.hidden", "x.unwanted", "x.shown"):
        await runtime.emit(name)
    await wait_for(lambda: got, interval=0.02)
    assert [(item["event_type"], item["to"]) for item in got] == [("x.shown", "cli")]
    host.unload(record.name)
    await runtime.emit("x.hidden")
    await wait_for(lambda: len(got) == 2, interval=0.02)
    assert "to" not in got[1]


async def test_the_client_side_operations(runtime, plugin):
    def activate(api):
        @api.around("ipc.client.connect")
        async def connect(call_next, client, **hello):
            return await call_next(client, **{**hello, "client_kind": "tui"})

        @api.around("ipc.client.request")
        async def request(call_next, client, request_type, payload, timeout):
            if request_type == "cached":
                return {"cached": True}
            return await call_next(client, request_type, payload, timeout)

    plugin(activate)
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    assert (await client.connect())["client_kind"] == "tui"
    assert await client.request("cached") == {"cached": True}
    await client.close()


async def test_disconnects_are_observed(runtime, client, plugin):
    gone: list[str] = []
    plugin(lambda api: api.on("ipc.disconnected", lambda connection, **_: gone.append(connection.client_kind)))
    await client.close()
    await wait_for(lambda: gone == ["cli"], interval=0.02)


# ── transports ───────────────────────────────────────────────────────────────
async def test_a_transport_of_a_plugins_own(plugin, tmp_path):
    async def connect(endpoint, limit):
        return await asyncio.open_unix_connection(endpoint.address, limit=limit)

    async def serve(endpoint, handler, limit):
        return await asyncio.start_unix_server(handler, endpoint.address, limit=limit)

    mine = Transport(lambda section: Endpoint("mine", str(tmp_path / "x")), connect, serve, requires_token=False)
    record = plugin(lambda api: api.registry("ipc.transports").add("mine", mine))
    section = RuntimeSection(transport="mine")
    endpoint = endpoint_from_config(section)
    assert endpoint.kind == "mine" and not endpoint.requires_token
    server = await start_server(endpoint, lambda reader, writer: writer.close(), limit=100)
    _, writer = await connect_stream(endpoint, limit=100)
    writer.close()
    await writer.wait_closed()
    server.close()
    await server.wait_closed()
    host.unload(record.name)
    assert set(TRANSPORTS) == {"unix", "tcp"} and endpoint.requires_token
    with pytest.raises(ValueError, match="transport must be"):
        RuntimeSection(transport="mine")
    with pytest.raises(TransportError, match="unknown IPC transport"):
        await connect_stream(endpoint, limit=100)


def test_the_socket_directory_verdict(plugin, tmp_path):
    chosen = SocketDirectory(path=tmp_path)
    plugin(lambda api: api.around("ipc.socket_directory", lambda call_next, requested: chosen))
    assert ensure_socket_directory(tmp_path / "other") is chosen


# ── configuration under a live daemon ────────────────────────────────────────
async def test_config_reload_and_set(plugin):
    runtime = SimpleNamespace(config_path=None, config=None)

    def activate(api):
        api.registry("config.writable_tables").add("broker", True)

        @api.around("config.reload")
        async def reload(call_next, runtime):
            return {**await call_next(runtime), "seen": True}

        @api.around("config.set")
        async def set_value(call_next, runtime, key, value):
            return {"key": key} if key.startswith("broker.") else await call_next(runtime, key, value)

    record = plugin(activate)
    assert (await reload_config(runtime))["seen"]
    assert await set_config_value(runtime, "broker.x", 1) == {"key": "broker.x"}
    with pytest.raises(ValueError, match="writable: ui, notifications, model, broker"):
        await set_config_value(runtime, "nope.x", 1)
    host.unload(record.name)
    assert "seen" not in await reload_config(runtime)


# ── plugins.list, plugins.reload, plugins.points ─────────────────────────────
async def test_reload_takes_effect_in_the_running_daemon(runtime, client, user_plugin):
    bootstrap()
    assert (await client.request("plugins.list"))["plugins"] == []
    user_plugin(
        "greeter",
        """
        "Greets."
        import asyncio

        def activate(api):
            async def greet(router, conn, frame):
                return {"hello": 1}

            async def service(runtime):
                await asyncio.Event().wait()

            api.registry("ipc.methods").add("greet", greet)
            api.registry("runtime.services").add("greeter", service)
            api.wrap_component("runtime.broker", lambda base: base)
        """,
    )
    user_plugin("broken", "def activate(api): raise RuntimeError('nope')")
    report = await client.request("plugins.reload")
    assert report["reloaded"] and report["restart_required"] == ["runtime.broker"]
    assert report["message"] == "1 plugin(s) active, 1 failed: broken"
    states = {row["name"]: row["state"] for row in (await client.request("plugins.list"))["plugins"]}
    assert states == {"greeter": "active", "broken": "failed"}
    assert await client.request("greet") == {"hello": 1}
    await wait_for(lambda: runtime.services.names() == ["greeter"], interval=0.02)

    user_plugin("greeter", "def activate(api): pass")
    # The running broker was never built the old version's way, so it is right again.
    assert (await client.request("plugins.reload"))["restart_required"] == []
    with pytest.raises(AgtError, match="unknown request type"):
        await client.request("greet")
    await wait_for(lambda: runtime.services.names() == [], interval=0.02)


async def test_reload_of_a_daemon_without_plugins(client, user_plugin, monkeypatch):
    monkeypatch.setenv(NO_PLUGINS_ENV, "1")
    user_plugin("p", "def activate(api): pass")
    bootstrap()
    report = await client.request("plugins.reload")
    assert not report["reloaded"] and report["plugins"] == [] and "agt stop" in report["message"]


async def test_points_lists_every_seam_and_its_owners(client, plugin):
    def activate(api):
        api.filter("runtime.status", lambda report, **_: None)
        api.on("runtme.ready", lambda **_: None)
        api.registry("ipc.methods").remove("broker.drain")
        api.registry("ipc.methods").wrap("ping.me", lambda old: old)
        api.registry("ipc.methods").add("runtime.stats", None)
        api.patch("agt.runtime.usage:CHARS_PER_TOKEN", 5)
        api.wrap_component("workspace.git", lambda base: base)

    plugin(activate, name="mine")
    report = await client.request("plugins.points")
    found = {(row["kind"], row["name"]): row for row in report["points"]}
    assert found["filter", "runtime.status"]["handlers"] == ["mine"]
    assert found["filter", "runtime.status"]["declared"] and found["filter", "runtime.status"]["doc"]
    assert not found["event", "runtme.ready"]["declared"]
    tables = {row["name"]: {item["key"]: item for item in row["entries"]} for row in report["registries"]}
    methods = tables["ipc.methods"]
    assert methods["runtime.stats"] == {"key": "runtime.stats", "owners": ["agt", "mine"], "present": True}
    assert methods["broker.drain"] == {"key": "broker.drain", "owners": ["agt", "mine"], "present": False}
    assert {"target": "agt.runtime.usage:CHARS_PER_TOKEN", "owners": ["mine"], "applied": True} in report["patches"]
    parts = {row["name"]: row for row in report["components"]}
    assert parts["workspace.git"]["owners"] == ["agt", "mine"]
    # The same list as the command's: also what is never built in a daemon.
    assert parts["tui.app"]["owners"] == ["agt"] and report["components"] == collect()["components"]


def test_listing_the_seams_does_not_bring_the_tui_into_the_daemon():
    code = (
        "import asyncio, sys; import agt.runtime.daemon; from agt.runtime.plugin_admin import plugin_points;"
        "names = {row['name'] for row in asyncio.run(plugin_points())['components']};"
        "print('tui.app' in names, {'textual', 'rich', 'agt.tui'} & set(sys.modules))"
    )
    env = os.environ | {"PYTHONPATH": str(Path(agt.__file__).parents[1])}
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60, env=env)
    assert done.stdout == "True set()\n", done.stderr
