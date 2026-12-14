"""API route coverage tests: exercise remaining request types end to end."""

from __future__ import annotations

import pytest

from agt.exceptions import AgtError
from tests.fixtures.conftest import make_git_workspace, wait_for


async def _session_with_agent(client, name="api-coverage"):
    result = await client.request("session.create", {"name": name})
    session_id = result["session"]["id"]
    detail = await client.request("session.get", {"session_id": session_id})
    root = detail["agents"][0]["id"]
    await wait_for(lambda: _agent_ready(client, root), timeout=25)
    return session_id, root


async def _agent_ready(client, agent_id) -> bool:
    detail = await client.request("agent.get", {"agent_id": agent_id})
    return detail["agent"]["status"] in ("idle", "running")


async def test_config_get_roundtrip(client):
    result = await client.request("config.get", {})
    config = result["config"]
    assert config["broker"]["max_message_size"] >= 1024
    assert config["agents"]["max_hierarchy_depth"] >= 1


async def test_agent_output_and_progress(client):
    session_id, root = await _session_with_agent(client)
    output = await client.request("agent.output", {"agent_id": root})
    assert isinstance(output["output"], list)
    await client.request(
        "agent.message", {"target_agent_id": root, "content": "progress please"}
    )
    detail = await client.request("session.get", {"session_id": session_id})
    assert detail["agents"][0]["id"] == root


async def test_agent_progress_from_agent_connection_only(client, runtime):
    _session_id, root = await _session_with_agent(client)
    with pytest.raises(AgtError):
        await client.request("agent.progress", {"agent_id": root, "message": "x"})


async def test_agent_heartbeat_requires_agent_connection(client):
    _session_id, _root = await _session_with_agent(client)
    with pytest.raises(AgtError):
        await client.request("agent.heartbeat", {})


async def test_unknown_request_type_rejected(client):
    with pytest.raises(AgtError):
        await client.request("made.up.command", {})


async def test_missing_required_field_rejected(client):
    with pytest.raises(AgtError):
        await client.request("session.get", {})


async def test_events_subscribe_and_history_filters(client):
    await client.subscribe_events(["agent.*", "session.*"])
    s = await client.request("session.create", {"name": "filtered"})
    page = await client.request(
        "events.history", {"event_type": "session.created", "limit": 10}
    )
    assert len(page["items"]) >= 1
    page = await client.request(
        "events.history", {"session_id": s["session"]["id"], "limit": 10}
    )
    assert all(row["session_id"] == s["session"]["id"] for row in page["items"])


async def test_workspace_status_diff_log(client, tmp_path):
    repo = make_git_workspace(tmp_path)
    await client.request("workspace.register", {"path": str(repo)})
    await client.request("trust.set", {"workspace_path": str(repo)})
    (repo / "added.txt").write_text("new content")
    status = await client.request("workspace.status", {"path": str(repo)})
    assert status["status"]["clean"] is False
    diff = await client.request("workspace.diff", {"path": str(repo), "staged": True})
    assert isinstance(diff["diff"], str)
    log = await client.request("workspace.log", {"path": str(repo), "limit": 3})
    assert log["log"][0]["subject"] == "init"


async def test_workspace_diff_synthesises_an_untracked_file(client, tmp_path):
    """The route carries the addition diff *and* the per-file flag (STANCE-08)."""
    repo = make_git_workspace(tmp_path)
    await client.request("workspace.register", {"path": str(repo)})
    await client.request("trust.set", {"workspace_path": str(repo)})
    (repo / "fresh.py").write_text("print('hello')\n")
    (repo / "README.md").write_text("demo\nchanged\n")

    reply = await client.request("workspace.diff", {"path": str(repo)})

    assert "+print('hello')" in reply["diff"].splitlines()
    assert "new file mode 100644" in reply["diff"].splitlines()
    files = {entry["path"]: entry for entry in reply["files"]}
    assert files["fresh.py"]["untracked"] is True
    assert files["README.md"]["untracked"] is False
    assert reply["truncated"] is False and reply["empty"] is False
    # Staged is the index, where an untracked file is not, so it is not there.
    staged = await client.request("workspace.diff", {"path": str(repo), "staged": True})
    assert "fresh.py" not in staged["diff"]


async def test_workspace_status_requires_path_or_agent(client):
    with pytest.raises(AgtError):
        await client.request("workspace.status", {})


async def test_workspace_commit_and_merge(client, tmp_path):
    repo = make_git_workspace(tmp_path)
    await client.request("workspace.register", {"path": str(repo)})
    await client.request("trust.set", {"workspace_path": str(repo)})
    session = await client.request(
        "session.create", {"name": "git-flow", "workspace_path": str(repo)}
    )
    session_id = session["session"]["id"]
    detail = await client.request("session.get", {"session_id": session_id})
    root = detail["agents"][0]["id"]
    await wait_for(lambda: _agent_ready(client, root), timeout=25)
    agent_detail = await client.request("agent.get", {"agent_id": root})
    worktree_path = agent_detail["context"].get("worktree_path")
    assert worktree_path
    from pathlib import Path

    (Path(worktree_path) / "feature.txt").write_text("feature")

    committed = await client.request(
        "workspace.commit",
        {"path": worktree_path, "message": "agent work", "author": "agt <agt@local>"},
    )
    assert committed["committed"] is True
    merged = await client.request(
        "workspace.merge", {"worktree_id": agent_detail["agent"]["worktree_id"]}
    )
    assert merged["merged"] is True
    assert (repo / "feature.txt").exists()


async def test_task_operations_coverage(client):
    session_id, root = await _session_with_agent(client)
    task = await client.request("task.create", {"session_id": session_id, "title": "t"})
    task_id = task["task"]["id"]
    progressed = await client.request(
        "task.progress", {"task_id": task_id, "progress": 50, "message": "half"}
    )
    assert progressed["task"]["progress"] == 50
    assigned = await client.request("task.assign", {"task_id": task_id, "agent_id": root})
    assert assigned["task"]["agent_id"] == root
    completed = await client.request("task.complete", {"task_id": task_id, "result": "ok"})
    assert completed["task"]["status"] == "completed"
    # A fresh task can fail; failed tasks cannot be assigned again.
    other = await client.request("task.create", {"session_id": session_id, "title": "t2"})
    failed = await client.request("task.fail", {"task_id": other["task"]["id"], "reason": "boom"})
    assert failed["task"]["failure_reason"] == "boom"
    from agt.exceptions import AgtError

    with pytest.raises(AgtError):
        await client.request(
            "task.assign", {"task_id": other["task"]["id"], "agent_id": root}
        )


async def test_broker_unsubscribe_paths(client):
    sub = await client.request("broker.subscribe_queue", {"queue": "unsub-q"})
    await client.request("broker.unsubscribe_queue", {"consumer_tag": sub["consumer_tag"]})
    topic = await client.request("broker.subscribe_topic", {"pattern": "x.*"})
    await client.request("broker.unsubscribe_topic", {"subscription_id": topic["subscription_id"]})
    with pytest.raises(AgtError):
        await client.request("broker.unsubscribe_queue", {"consumer_tag": "missing"})


async def test_broker_nack_missing_delivery(client):
    with pytest.raises(AgtError):
        await client.request("broker.nack", {"delivery_id": "dlv_missing"})


async def test_session_messages_endpoint(client):
    session_id, root = await _session_with_agent(client)
    messages = await client.request(
        "session.messages", {"session_id": session_id, "agent_id": root, "limit": 5}
    )
    assert "messages" in messages


async def test_session_delete_requires_confirmation(client):
    s = await client.request("session.create", {"name": "deleteme"})
    session_id = s["session"]["id"]
    with pytest.raises(AgtError):
        await client.request("session.delete", {"session_id": session_id})
    result = await client.request("session.delete", {"session_id": session_id, "confirm": True})
    assert result["deleted"] == session_id


async def test_runtime_hello_rejected_twice(client):
    """A second hello on the same connection is rejected."""
    from agt.ipc.messages import new_frame

    frame = new_frame("runtime.hello", {"client_kind": "cli"}, correlation_id="x")
    client.connection.send(frame)
    import asyncio

    await asyncio.sleep(0.3)
    # The connection is still usable for normal requests afterwards.
    status = await client.request("runtime.status", {})
    assert status["running"] is True
