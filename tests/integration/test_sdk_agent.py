"""Agent SDK tests driven in-process against a live runtime (PRD 25.4)."""

from __future__ import annotations

import pytest

from agt.agents.sdk import AgentClient
from agt.processes.models import ProcessInstance, ProcessStatus
from tests.fixtures.conftest import wait_for


def register_virtual_process(runtime, agent_id: str, session_id: str, instance_id: str) -> None:
    """Book a supervisor slot so an in-process SDK agent can register.

    Mirrors what supervisor.spawn records for a real OS process without
    launching one; the SDK protocol path is what is under test.
    """
    instance = ProcessInstance(
        instance_id=instance_id, agent_id=agent_id, session_id=session_id,
        status=ProcessStatus.STARTING,
    )
    runtime.supervisor.instances[instance_id] = instance
    runtime.supervisor.latest_by_agent[agent_id] = instance_id


async def test_sdk_full_agent_lifecycle(runtime, tmp_path):
    """Register, receive context, exchange messages, run tools, complete."""
    # Seed the domain rows the orchestrator would create.
    from agt.persistence.repositories.agents import AgentRepository
    from agt.persistence.repositories.sessions import SessionRepository

    sessions = SessionRepository(runtime.db)
    await sessions.insert(
        session_id="s_sdk", name="sdk", status="active", root_agent_id=None,
        workspace_id=None, prompt="do the thing",
    )
    agents = AgentRepository(runtime.db)
    await agents.insert(
        agent_id="agent_sdk", session_id="s_sdk", parent_id=None, name="sdk-agent",
        role=None, status="idle", model=None, workspace_path=None, worktree_id=None,
    )
    await runtime.broker.queues.ensure("agent:agent_sdk", durable=True)
    register_virtual_process(runtime, "agent_sdk", "s_sdk", "proc_sdk")

    client = AgentClient(
        socket_path=str(runtime.config.runtime.socket_path),
        agent_id="agent_sdk",
        process_instance_id="proc_sdk",
    )
    context = await client.start()
    assert context.agent_id == "agent_sdk"
    assert context.session_id == "s_sdk"
    assert context.prompt == "do the thing"
    assert context.inbox_queue == "agent:agent_sdk"

    received: list[dict] = []
    client.on_message("user_message", lambda payload: _handle(payload, received, client))
    await client.progress("working on it")
    # Deliver a message into the agent inbox through the runtime.
    api = runtime.orchestrator
    await api.send_to_agent("agent_sdk", "please echo", kind="user_message")
    await wait_for(lambda: len(received) >= 1, timeout=10)
    assert received[0]["content"] == "please echo"

    # Tools and messaging helpers: without a bound workspace the runtime
    # rejects the call — the SDK surfaces it as an error.
    from agt.exceptions import AgtError

    with pytest.raises(AgtError):
        await client.run_tool("list_files", {"path": "."})
    await client.send_to_agent("agent_sdk", "self-note")

    await client.complete("all done")
    await wait_for(
        lambda: _status_is(agents, "agent_sdk", "completed"), timeout=10
    )
    await client.stop()


async def _handle(payload: dict, received: list, client: AgentClient) -> None:
    received.append(payload)
    await client.progress(f"got: {payload.get('content', '')[:20]}")


async def _status_is(repo, agent_id: str, status: str) -> bool:
    row = await repo.get(agent_id)
    return row is not None and row["status"] == status


async def test_sdk_requires_socket_path():
    import os

    old = os.environ.pop("AGT_SOCKET_PATH", None)
    try:
        client = AgentClient()
        with pytest.raises(RuntimeError, match="AGT_SOCKET_PATH"):
            await client.start()
    finally:
        if old is not None:
            os.environ["AGT_SOCKET_PATH"] = old


async def test_sdk_child_spawning(runtime):
    """An SDK agent spawns a subagent through the runtime (PRD 9.2)."""
    from agt.persistence.repositories.agents import AgentRepository
    from agt.persistence.repositories.sessions import SessionRepository

    sessions = SessionRepository(runtime.db)
    await sessions.insert(
        session_id="s_child", name="child", status="active", root_agent_id=None,
        workspace_id=None, prompt=None,
    )
    agents = AgentRepository(runtime.db)
    await agents.insert(
        agent_id="agent_parent", session_id="s_child", parent_id=None, name="parent",
        role=None, status="idle", model=None, workspace_path=None, worktree_id=None,
    )
    await runtime.broker.queues.ensure("agent:agent_parent", durable=True)
    register_virtual_process(runtime, "agent_parent", "s_child", "proc_parent")

    parent = AgentClient(
        socket_path=str(runtime.config.runtime.socket_path),
        agent_id="agent_parent",
        process_instance_id="proc_parent",
    )
    await parent.start()
    result = await parent.spawn_child("worker", role="worker")
    assert result["agent"]["parent_id"] == "agent_parent"
    assert result["agent"]["session_id"] == "s_child"

    # Parent can message itself and children can report back via the API.
    await parent.send_to_parent("hello parent") if parent.context.parent_id else None
    await parent.stop()


async def test_echo_agent_message_handler(runtime, tmp_path):
    """Drive the reference agent's handler directly (PRD: deterministic agent)."""
    from agt.examples.echo_agent import handle_message

    client = AgentClient(socket_path=str(runtime.config.runtime.socket_path))
    client.context.update({"worktree_path": None, "workspace_path": None})
    progresses: list[str] = []

    async def fake_progress(message, **kwargs):
        progresses.append(message)

    client.progress = fake_progress  # type: ignore[method-assign]
    await handle_message(client, {"kind": "user_message", "content": "hello there"})
    assert any("echo: hello there" in p for p in progresses)
    await handle_message(client, {"kind": "control", "command": "interrupt"})
    assert any("control" in p for p in progresses)


async def test_echo_agent_completion_flow(runtime):
    """The 'complete' content triggers completion through the real API."""
    from agt.examples.echo_agent import handle_message
    from agt.persistence.repositories.agents import AgentRepository
    from agt.persistence.repositories.sessions import SessionRepository

    sessions = SessionRepository(runtime.db)
    await sessions.insert(
        session_id="s_echo", name="echo", status="active", root_agent_id=None,
        workspace_id=None, prompt=None,
    )
    agents = AgentRepository(runtime.db)
    await agents.insert(
        agent_id="agent_echo", session_id="s_echo", parent_id=None, name="echo",
        role=None, status="idle", model=None, workspace_path=None, worktree_id=None,
    )
    await runtime.broker.queues.ensure("agent:agent_echo", durable=True)
    register_virtual_process(runtime, "agent_echo", "s_echo", "proc_echo")

    client = AgentClient(
        socket_path=str(runtime.config.runtime.socket_path),
        agent_id="agent_echo",
        process_instance_id="proc_echo",
    )
    await client.start()
    await handle_message(client, {"kind": "user_message", "content": "complete"})
    await wait_for(
        lambda: _status_is(agents, "agent_echo", "completed"), timeout=10
    )
    await client.stop()
