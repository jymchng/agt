"""What an agent's own connection may ask of the daemon (docs/ipc-protocol.md, "Who may call what").

Over the real socket, with the identity of an agent the daemon itself started.
The user's side is a second connection, because what must hold is the difference
between the two.
"""

from __future__ import annotations

import asyncio
import json
import os
import socket
import subprocess
import sys

import pytest

from agt.exceptions import AgtError
from agt.ipc.client import RuntimeClient
from agt.ipc.protocol import KIND_AGENT
from agt.plugins import host
from agt.runtime.api import METHODS
from agt.runtime.authorization import AGENT_ACCESS
from agt.utils import peer_credentials
from tests.conftest import wait_for


async def _start(runtime, client, name: str) -> tuple[str, str]:
    session = (await client.request("session.create", {"name": name}))["session"]
    agent_id = (await runtime.sessions.summary(session["id"]))["root_agent_id"]
    await wait_for(lambda: runtime.supervisor.get_by_agent(agent_id) is not None)
    return session["id"], agent_id


async def _connect_as(runtime, agent_id: str, *, pid: int | None = None) -> RuntimeClient:
    """Say hello as *agent_id*; *pid* stands in for the process the daemon started."""
    instance = runtime.supervisor.get_by_agent(agent_id)
    started, instance.os_pid = instance.os_pid, pid or instance.os_pid
    connection = RuntimeClient(str(runtime.config.runtime.socket_path))
    try:
        await connection.connect(
            client_kind=KIND_AGENT, agent_id=agent_id, process_instance_id=instance.instance_id
        )
    except AgtError:
        await connection.close()
        raise
    finally:
        instance.os_pid = started
    return connection


@pytest.fixture
async def agent(runtime, client):
    """An agent's connection, with ``agent_id`` and ``session_id`` of its own."""
    session_id, agent_id = await _start(runtime, client, "mine")
    connection = await _connect_as(runtime, agent_id, pid=os.getpid())
    connection.session_id, connection.agent_id = session_id, agent_id
    yield connection
    await connection.close()


@pytest.fixture
async def other(runtime, client) -> tuple[str, str]:
    """``(session_id, agent_id)`` of an agent in another session."""
    return await _start(runtime, client, "other")


async def _refused(connection, method: str, payload: dict | None = None, match: str | None = None) -> None:
    with pytest.raises(AgtError, match=match) as refused:
        await connection.request(method, payload or {})
    assert refused.value.code == "FORBIDDEN", f"{method}: {refused.value.code} {refused.value}"


# ── the human's decisions ────────────────────────────────────────────────────
async def test_an_agent_may_not_approve_its_own_tool_call(runtime, client, agent, tmp_path):
    await runtime.db.execute("UPDATE agents SET workspace_path = ? WHERE id = ?", (str(tmp_path), agent.agent_id))
    call = asyncio.create_task(agent.request("tool.execute", {"tool": "exec", "args": {"argv": ["touch", "ran"]}}))
    pending: list = []

    async def asked() -> bool:
        pending[:] = (await client.request("permission.pending"))["requests"]
        return bool(pending)

    await wait_for(asked, interval=0.02)
    answer = {"request_id": pending[0]["id"], "approve": True}
    await _refused(agent, "permission.respond", answer, "reserved for client connections")
    assert not (tmp_path / "ran").exists() and not call.done()
    await client.request("permission.respond", answer)
    assert (await call)["exit_code"] == 0
    assert (tmp_path / "ran").exists()


async def test_an_agent_may_not_loosen_what_it_is_allowed(runtime, client, agent, tmp_path):
    before = (await client.request("session.mode", {"session_id": agent.session_id}))["mode"]
    await _refused(agent, "session.mode.set", {"session_id": agent.session_id, "mode": "bypassPermissions"})
    await _refused(agent, "session.mode.cycle", {"session_id": agent.session_id})
    assert (await client.request("session.mode", {"session_id": agent.session_id}))["mode"] == before
    await _refused(agent, "grant.add", {"session_id": agent.session_id, "kind": "shell", "pattern": "*"})
    assert (await client.request("grant.list", {"session_id": agent.session_id}))["grants"] == []
    await _refused(agent, "trust.set", {"workspace_path": str(tmp_path)})
    assert not (await client.request("trust.status", {"workspace_path": str(tmp_path)}))["trusted"]


# ── every method has a class ─────────────────────────────────────────────────
def test_every_method_says_whether_an_agent_may_call_it():
    """A new method: add it to ``_AGENTS_MAY`` or ``_CLIENTS_ONLY`` in ``agt.runtime.authorization``."""
    assert set(METHODS) == set(AGENT_ACCESS)
    assert all(isinstance(allowed, bool) for allowed in AGENT_ACCESS.values())


async def test_the_users_methods_are_closed_to_agents(agent):
    for method in (name for name, allowed in AGENT_ACCESS.items() if not allowed):
        await _refused(agent, method, match="reserved for client connections")


async def test_a_plugins_method_is_closed_until_it_says_otherwise(client, agent, plugin):
    async def hello(api, conn, frame):
        return {"hello": conn.client_kind}

    record = plugin(lambda api: api.registry("ipc.methods").add("my.hello", hello))
    assert await client.request("my.hello") == {"hello": "cli"}
    await _refused(agent, "my.hello")
    # A rule is one more condition. It does not open anything.
    rule = plugin(lambda api: api.registry("ipc.authorization").add("my.*", lambda *_: None), name="rule")
    await _refused(agent, "my.hello")
    unclear = plugin(lambda api: api.registry("ipc.agent_access").add("my.hello", "agents"), name="unclear")
    await _refused(agent, "my.hello")
    for loaded in (rule, unclear):
        host.unload(loaded.name)
    plugin(lambda api: api.registry("ipc.agent_access").add("my.hello", True), name="open")
    assert await agent.request("my.hello") == {"hello": "agent"}
    host.unload(record.name)


# ── its own agent, session, task and messages ────────────────────────────────
async def test_what_an_agent_does_for_itself_still_works(runtime, client, agent):
    mine = {"session_id": agent.session_id}
    await agent.request("agent.heartbeat")
    await agent.request("agent.progress", {"agent_id": agent.agent_id, "message": "x"})
    child = (await agent.request("agent.spawn", {"parent_id": agent.agent_id, "name": "kid"}))["agent"]
    await agent.request("agent.message", {"target_agent_id": child["id"], "content": "hi"})
    assert (await agent.request("agent.get", {"agent_id": child["id"]}))["agent"]["name"] == "kid"
    assert {row["id"] for row in (await agent.request("agent.list", mine))["agents"]} == {agent.agent_id, child["id"]}
    assert (await agent.request("session.peers", mine))["peers"]
    assert (await agent.request("events.history", mine))["items"]
    task = (await client.request("task.create", {**mine, "title": "t", "agent_id": agent.agent_id}))["task"]
    assert (await agent.request("task.get", {"task_id": task["id"]}))["task"]["title"] == "t"
    assert len((await agent.request("task.list", mine))["tasks"]) == 1
    await agent.request("task.progress", {"task_id": task["id"], "progress": 10})


async def test_an_agent_stays_in_its_session(client, agent, other):
    session_id, agent_id = other
    for method in ("events.history", "session.peers", "agent.list", "task.list"):
        await _refused(agent, method, {"session_id": session_id}, "own session")
        await _refused(agent, method, match="own session")
    await _refused(agent, "agent.get", {"agent_id": agent_id}, "another session")
    await _refused(agent, "agent.message", {"target_agent_id": agent_id, "content": "x"}, "cross-session")
    await _refused(agent, "agent.spawn", {"parent_id": agent_id, "name": "x"}, "own children")
    await _refused(agent, "agent.spawn", {"session_id": agent.session_id, "name": "x"}, "own children")
    theirs = (await client.request("task.create", {"session_id": session_id, "title": "t"}))["task"]["id"]
    await _refused(agent, "task.get", {"task_id": theirs}, "another session")
    nobodys = (await client.request("task.create", {"session_id": agent.session_id, "title": "t"}))["task"]["id"]
    await _refused(agent, "task.complete", {"task_id": nobodys}, "assigned to it")


async def test_an_agent_does_not_speak_for_the_user(agent):
    me = {"target_agent_id": agent.agent_id, "content": "x"}
    for kind in ("user_message", "control", "child_result"):
        await _refused(agent, "agent.message", {**me, "kind": kind}, "only an agent_message")


async def test_another_agents_inbox_is_closed(runtime, client, agent, other):
    _session_id, agent_id = other
    inbox = f"agent:{agent_id}"
    for queue in (inbox, f"{inbox}.dlq", f"agent:{agent.agent_id}.dlq"):
        await _refused(agent, "broker.subscribe_queue", {"queue": queue}, "inbox")
        await _refused(agent, "broker.publish", {"queue": queue, "payload": {"kind": "user_message"}}, "inbox")
    await agent.request("broker.subscribe_queue", {"queue": f"agent:{agent.agent_id}"})
    theirs = await client.request("broker.subscribe_queue", {"queue": "jobs"})
    await _refused(agent, "broker.unsubscribe_queue", {"consumer_tag": theirs["consumer_tag"]}, "not of this")
    topic = await client.request("broker.subscribe_topic", {"pattern": "x"})
    tag = (await agent.request("broker.subscribe_queue", {"queue": "mine"}))["consumer_tag"]
    for extra in ({}, {"consumer_tag": tag}):
        payload = {"subscription_id": topic["subscription_id"], **extra}
        await _refused(agent, "broker.unsubscribe_topic", payload, "not of this")
    got: list = []
    client.on_push("broker.deliver", lambda frame: got.append(frame.payload))
    await agent.request("broker.publish", {"queue": "jobs", "payload": {"n": 1}})
    await wait_for(lambda: got, interval=0.02)
    for method in ("broker.ack", "broker.nack", "broker.reject"):
        await _refused(agent, method, {"delivery_id": got[0]["delivery_id"]}, "another connection")
    await client.request("broker.ack", {"delivery_id": got[-1]["delivery_id"]})


async def test_shared_queues_and_topics_stay_open_to_agents(agent):
    got: list = []
    agent.on_push("broker.deliver", lambda frame: got.append(frame.payload))
    await agent.request("broker.create_queue", {"queue": "work"})
    tag = (await agent.request("broker.subscribe_queue", {"queue": "work"}))["consumer_tag"]
    await agent.request("broker.publish", {"queue": "work", "payload": {"n": 1}})
    await wait_for(lambda: any(item["queue"] == "work" for item in got), interval=0.02)
    delivery = next(item for item in got if item["queue"] == "work")
    await agent.request("broker.ack", {"delivery_id": delivery["delivery_id"]})
    await agent.request("broker.unsubscribe_queue", {"consumer_tag": tag})
    topic = await agent.request("broker.subscribe_topic", {"pattern": "news.*"})
    await agent.request("broker.unsubscribe_topic", {"subscription_id": topic["subscription_id"]})


async def test_an_agent_is_told_only_what_happens_in_its_session(runtime, client, agent, other):
    seen: dict[str, list] = {"agent": [], "client": []}
    for name, connection in (("agent", agent), ("client", client)):
        connection.on_push("event", lambda frame, name=name: seen[name].append(frame.payload))
        await connection.subscribe_events(["*"])
    await runtime.emit("test.theirs", session_id=other[0], request_id="secret")
    await runtime.emit("test.everyone")
    await runtime.emit("test.mine", session_id=agent.session_id)
    names = {name: lambda name=name: {row["event_type"] for row in seen[name]} for name in seen}
    await wait_for(lambda: "test.mine" in names["agent"]() and "test.mine" in names["client"](), interval=0.02)
    assert {"test.theirs", "test.everyone"} <= names["client"]()
    assert not {"test.theirs", "test.everyone"} & names["agent"]()


async def test_an_agent_does_not_choose_a_wider_directory(runtime, agent, tmp_path):
    root = tmp_path / "work"
    (root / "sub").mkdir(parents=True)
    (root / "up").symlink_to(tmp_path)
    await runtime.db.execute("UPDATE agents SET workspace_path = ? WHERE id = ?", (str(root), agent.agent_id))
    listing = {"tool": "list_files", "args": {"path": "."}}
    assert (await agent.request("tool.execute", listing))["entries"]
    assert (await agent.request("tool.execute", {**listing, "sandbox_root": str(root / "sub")}))["entries"] == []
    for wider in ("/", str(tmp_path), str(root / ".."), str(root / "up")):
        await _refused(agent, "tool.execute", {**listing, "sandbox_root": wider}, "outside")


# ── who is connecting ────────────────────────────────────────────────────────
def test_the_kernel_says_who_is_on_the_other_end():
    """It never did: the option was asked for at the wrong level, and the failure read as "unknown"."""
    left, right = socket.socketpair(socket.AF_UNIX)
    with left, right:
        assert peer_credentials(left) == (os.getuid(), os.getpid(), os.getgid())
    with socket.socket(socket.AF_INET) as tcp:
        assert peer_credentials(tcp) is None


async def test_nobody_else_can_register_as_an_agent(runtime, other):
    """This test is a process of the same user which knows the ids, but not one the agent started."""
    with pytest.raises(AgtError, match="is not spawned pid") as refused:
        await _connect_as(runtime, other[1])
    assert refused.value.code == "AGENT_ID_MISMATCH"


async def test_an_agent_may_be_started_through_a_wrapper(runtime, other):
    """``default_agent_command = ["uv", "run", ...]``: what registers is a child of what was started."""
    hello = (
        "import asyncio, sys\n"
        "from agt.ipc.client import RuntimeClient\n"
        "async def main():\n"
        "    client = RuntimeClient(sys.argv[1])\n"
        "    await client.connect(client_kind='agent', agent_id=sys.argv[2], process_instance_id=sys.argv[3])\n"
        "    await client.close()\n"
        "asyncio.run(main())\n"
    )
    instance = runtime.supervisor.get_by_agent(other[1])
    started, instance.os_pid = instance.os_pid, os.getpid()
    argv = [sys.executable, "-c", hello, str(runtime.config.runtime.socket_path), other[1], instance.instance_id]
    try:
        done = await asyncio.to_thread(subprocess.run, argv, capture_output=True, text=True, timeout=60)
    finally:
        instance.os_pid = started
    assert done.returncode == 0, done.stderr


# ── input that reaches others, and an identity that ends ─────────────────────
async def _events_of(client) -> list[str]:
    seen: list[str] = []
    client.on_push("event", lambda frame: seen.append(frame.payload["event_type"]))
    await client.subscribe_events(["*"])
    return seen


@pytest.mark.parametrize("patterns", [[1], 5, [None], {"a": 1}, "agent.*"])
async def test_odd_patterns_do_not_stop_the_events_of_others(runtime, client, agent, patterns):
    """The one task that forwards events to every client ended with the first pattern it could not match."""
    seen = await _events_of(client)
    with pytest.raises(AgtError, match="list of strings"):
        await agent.request("events.subscribe", {"patterns": patterns})
    await runtime.emit("test.after", session_id=agent.session_id)
    await wait_for(lambda: "test.after" in seen, interval=0.02)


async def test_half_a_character_does_not_silence_the_user(runtime, client, agent):
    r"""``"\ud800"`` is valid JSON and has no UTF-8: the user's connection stopped sending on that event."""
    seen = await _events_of(client)
    message = {"agent_id": agent.agent_id, "message": "\ud800"}
    frame = {"message_id": "m", "correlation_id": "c", "type": "agent.progress", "payload": message}
    agent.connection.writer.write(json.dumps(frame).encode() + b"\n")
    await wait_for(lambda: "agent.progress" in seen, interval=0.02)
    assert await client.request("runtime.status", timeout=5)


async def test_a_number_does_not_stand_for_another_clients_tag(client, agent):
    await client.request("broker.subscribe_queue", {"queue": "jobs", "consumer_tag": "5"})
    with pytest.raises(AgtError, match="already registered"):
        await agent.request("broker.subscribe_queue", {"queue": "mine", "consumer_tag": 5})
    await _refused(agent, "broker.unsubscribe_queue", {"consumer_tag": 5}, "not of this")
    assert (await agent.request("broker.subscribe_queue", {"queue": "mine", "consumer_tag": 6}))["consumer_tag"] == "6"
    await agent.request("broker.unsubscribe_queue", {"consumer_tag": 6})


async def test_a_connection_ends_with_the_agents_process(runtime, client, agent, other):
    """Here the test holds the connection, as a child that outlives the agent would."""
    theirs = await _connect_as(runtime, other[1], pid=os.getpid())
    try:
        await client.request("agent.terminate", {"agent_id": agent.agent_id})
        await wait_for(lambda: not agent.connected, interval=0.02)
        with pytest.raises(ConnectionError):
            await agent.request("agent.spawn", {"parent_id": agent.agent_id, "name": "after"})
        assert runtime.broker.consumers.consumer_count(f"agent:{agent.agent_id}") == 0
        await theirs.request("agent.heartbeat")
    finally:
        await theirs.close()


async def _asked(client, call: asyncio.Task) -> dict:
    """The permission request that *call* waits for."""
    pending: list = []

    async def asked() -> bool:
        pending[:] = (await client.request("permission.pending"))["requests"]
        return bool(pending) or call.done()

    await wait_for(asked, interval=0.02)
    return pending[0]


async def test_a_directory_is_the_one_the_user_was_asked_about(runtime, client, agent, tmp_path):
    root, outside = tmp_path / "work", tmp_path / "outside"
    (root / "sub").mkdir(parents=True)
    outside.mkdir()
    await runtime.db.execute("UPDATE agents SET workspace_path = ? WHERE id = ?", (str(root), agent.agent_id))
    payload = {"tool": "write_file", "args": {"path": "x", "content": "y"}, "sandbox_root": str(root / "sub")}
    call = asyncio.create_task(agent.request("tool.execute", payload))
    request = await _asked(client, call)
    assert request["reason"].endswith(f" in {root / 'sub'}")
    (root / "sub").rmdir()
    (root / "sub").symlink_to(outside)
    await client.request("permission.respond", {"request_id": request["id"], "approve": True})
    with pytest.raises(AgtError, match="no longer leads"):
        await call
    assert not (outside / "x").exists()


async def test_a_call_does_not_run_for_an_agent_that_has_gone(runtime, client, agent, tmp_path):
    await runtime.db.execute("UPDATE agents SET workspace_path = ? WHERE id = ?", (str(tmp_path), agent.agent_id))
    payload = {"tool": "write_file", "args": {"path": "x", "content": "y"}}
    call = asyncio.create_task(agent.request("tool.execute", payload))
    request = await _asked(client, call)
    failed: list = []
    client.on_push("event", lambda frame: failed.append(frame.payload["payload"]))
    await client.subscribe_events(["tool.execution.failed"])
    await client.request("agent.terminate", {"agent_id": agent.agent_id})
    with pytest.raises(ConnectionError):
        await call
    await wait_for(lambda: failed, interval=0.02)
    # The daemon took the question back, so an answer comes too late.
    with pytest.raises(AgtError, match="already rejected"):
        await client.request("permission.respond", {"request_id": request["id"], "approve": True})
    assert "has gone" in failed[0]["error"] and not (tmp_path / "x").exists()


async def test_a_long_message_does_not_disconnect_the_user(runtime, client, agent):
    """The daemon reads up to a limit, and the event around the same text is longer than the request was."""
    seen: list[dict] = []
    client.on_push("event", lambda frame: seen.append(frame.payload))
    await client.subscribe_events(["agent.progress"])  # the reference agent reports some of its own
    message = {"agent_id": agent.agent_id, "message": ""}
    frame = {"message_id": "m", "correlation_id": "c", "type": "agent.progress", "payload": message}
    message["message"] = "x" * (runtime.config.broker.max_message_size + 4000 - len(json.dumps(frame)))
    agent.connection.writer.write(json.dumps(frame).encode() + b"\n")
    await wait_for(lambda: any(list(event["payload"]) == ["too_large"] for event in seen), interval=0.02)
    assert client.connected
    # The same text comes back when the history is read, for as long as the session exists.
    with pytest.raises(AgtError, match="ask for less") as refused:
        await client.request("events.history", {"session_id": agent.session_id, "event_type": "agent.progress"})
    assert refused.value.code == "LIMIT_EXCEEDED"
    assert await client.request("runtime.status")
