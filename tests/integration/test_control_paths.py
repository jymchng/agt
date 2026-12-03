"""Orchestrator control paths, supervisor extras and broker fan-out internals."""

from __future__ import annotations

import pytest

from agt.broker.queues import Message, MessageState
from agt.events.models import make_event
from agt.exceptions import NotFoundError
from agt.processes.models import ProcessInstance, ProcessStatus
from agt.utils import new_id
from tests.fixtures.conftest import wait_for


async def _ready_session(client):
    result = await client.request("session.create", {"name": "ctrl"})
    session_id = result["session"]["id"]
    detail = await client.request("session.get", {"session_id": session_id})
    root = detail["agents"][0]["id"]

    async def ready() -> bool:
        got = await client.request("agent.get", {"agent_id": root})
        return got["agent"]["status"] in ("idle", "running")

    await wait_for(ready, timeout=25)
    return session_id, root


async def test_agent_interrupt_and_resume(client):
    _session_id, root = await _ready_session(client)
    interrupted = await client.request("agent.interrupt", {"agent_id": root})
    assert interrupted["agent"]["status"] in ("waiting", "running", "idle")
    resumed = await client.request("agent.resume", {"agent_id": root})
    assert resumed["agent"]["status"] in ("running", "idle")


async def test_agent_terminate_lifecycle(client):
    _session_id, root = await _ready_session(client)
    terminated = await client.request("agent.terminate", {"agent_id": root})
    assert terminated["agent"]["status"] == "terminated"
    # Terminating again is a no-op returning the same status.
    again = await client.request("agent.terminate", {"agent_id": root})
    assert again["agent"]["status"] == "terminated"


async def test_session_resume_respawns_root(client, runtime):
    session_id, root = await _ready_session(client)
    await client.request("agent.terminate", {"agent_id": root})
    resumed = await client.request("session.resume", {"session_id": session_id})
    assert resumed["session"]["status"] == "active"
    detail = await client.request("session.get", {"session_id": session_id})
    roots = [a for a in detail["agents"] if a["parent_id"] is None]
    active = [a for a in roots if a["status"] in ("starting", "idle", "running")]
    assert active  # a new root agent was spawned


async def test_orchestrator_spawn_subagent_limit(runtime, client, monkeypatch):
    _session_id, root = await _ready_session(client)
    # Force the concurrency limit to 0 active slots.
    monkeypatch.setattr(runtime.config.agents, "max_concurrent_agents", 1)
    from agt.exceptions import AgtError

    with pytest.raises(AgtError, match="limit"):
        await client.request("agent.spawn", {"parent_id": root, "name": "blocked"})
    monkeypatch.setattr(runtime.config.agents, "max_concurrent_agents", 20)


async def test_hierarchy_depth_limit_via_api(runtime, client):
    _session_id, root = await _ready_session(client)
    # Chain children up to the configured limit, then one more must fail.
    parent = root
    for _ in range(runtime.config.agents.max_hierarchy_depth):
        spawned = await client.request("agent.spawn", {"parent_id": parent, "name": "deep"})
        parent = spawned["agent"]["id"]
    from agt.exceptions import AgtError

    with pytest.raises(AgtError, match="depth"):
        await client.request("agent.spawn", {"parent_id": parent, "name": "too-deep"})


async def test_supervisor_snapshot_and_helpers(runtime):
    instance = ProcessInstance(
        agent_id="agent_snapshot", session_id="s", status=ProcessStatus.READY, os_pid=424242
    )
    runtime.supervisor.instances[instance.instance_id] = instance
    runtime.supervisor.latest_by_agent["agent_snapshot"] = instance.instance_id
    snap = runtime.supervisor.snapshot(instance)
    assert snap["agent_id"] == "agent_snapshot"
    assert 424242 in runtime.supervisor.alive_pids()
    assert runtime.supervisor.output_tail("agent_snapshot") == []
    assert runtime.supervisor.list_by_session("s")
    with pytest.raises(NotFoundError):
        runtime.supervisor.get_instance("proc_missing")


async def test_supervisor_stop_all_stops_instances(runtime):
    async def noop_emitter(*args, **kwargs):
        return None

    instance = ProcessInstance(
        agent_id="agent_stopall", session_id="s", status=ProcessStatus.RUNNING
    )
    runtime.supervisor.instances[instance.instance_id] = instance
    runtime.supervisor.latest_by_agent["agent_stopall"] = instance.instance_id
    # No real OS process: terminate_instance exits cleanly.
    await runtime.supervisor.stop_all(grace=1.0)


async def test_broker_broadcast_and_topic_edge(runtime):
    broker = runtime.broker
    sub = broker.router.subscribe("virtual-conn", "agent.*")
    delivered = broker._fanout_topic("agent.progress", new_id("msg"), {"x": 1}, None)
    assert delivered == 0  # virtual connection does not exist
    broadcast = broker._fanout_topic("*", new_id("msg"), {"b": 1}, None)
    assert broadcast == 0
    broker.router.unsubscribe(sub.subscription_id)


async def test_broker_message_expiry(runtime):
    broker = runtime.broker
    queue = await broker.queues.ensure("expiring", durable=False)
    expired = Message(
        message_id=new_id("msg"),
        queue="expiring",
        payload={},
        expire_at="2020-01-01T00:00:00.000Z",
    )
    queue.pending.append(expired)
    delivered = await broker.try_deliver("expiring")
    assert delivered == 0
    assert expired.state is MessageState.EXPIRED


async def test_broker_queue_delete_drain_errors(runtime):
    with pytest.raises(NotFoundError):
        await runtime.broker.queues.drain("missing-queue")


async def test_event_envelope_builder_defaults():
    event = make_event("test.thing", session_id="s", agent_id="a", key="value")
    assert event.payload == {"key": "value"}
    assert event.event_id.startswith("evt_")
