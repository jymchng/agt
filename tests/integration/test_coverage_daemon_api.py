"""Coverage for runtime API edge routes (``runtime.api``) over real IPC."""

from __future__ import annotations

import pytest

from agt.exceptions import AgtError


async def _bare_session(runtime, session_id="sess_bare"):
    await runtime.db.execute(
        "INSERT INTO sessions (id, name, status, created_at, updated_at)"
        " VALUES (?, ?, 'active', 'now', 'now')",
        (session_id, session_id),
    )
    return session_id


async def _refused(client, request_type, payload, code, match=None):
    """Assert the daemon refused a request with *code* (the error frame is typed)."""
    with pytest.raises(AgtError) as raised:
        await client.request(request_type, payload)
    assert raised.value.code == code, raised.value
    if match is not None:
        assert match in str(raised.value)


async def test_api_edges_without_spawning_an_agent(runtime, client, tmp_path):
    await _refused(client, "session.plan", {"session_id": "sess_missing"}, "NOT_FOUND")
    await _refused(client, "config.set", {"key": "ui.theme"}, "INVALID_MESSAGE", "needs a value")
    await _refused(
        client, "config.set", {"key": "runtime.socket_path", "value": "/tmp/x"}, "INVALID_MESSAGE"
    )
    await _refused(
        client, "config.set", {"key": "ui.scroll_speed", "value": -1}, "INVALID_MESSAGE"
    )

    changed = await client.request("config.set", {"key": "ui.scroll_speed", "value": 3})
    assert changed["key"] == "ui.scroll_speed"
    assert changed["value"] == 3
    current = await client.request("config.get", {})
    assert current["config"]["ui"]["scroll_speed"] == 3

    await _refused(client, "turn.get", {"turn_id": "turn_missing"}, "NOT_FOUND")
    assert await client.request("turn.cancel", {"session_id": "sess_missing"}) == {
        "cancelled": False
    }

    session_id = await _bare_session(runtime)
    await _refused(
        client,
        "turn.submit",
        {"session_id": session_id, "prompt": "p", "files": "not-a-list"},
        "INVALID_MESSAGE",
        "files must be a list",
    )
    await _refused(
        client,
        "turn.submit",
        {"session_id": session_id, "prompt": "p", "files": ["a.py"]},
        "INVALID_MESSAGE",
        "no workspace",
    )

    queued = await client.request(
        "turn.submit", {"session_id": session_id, "prompt": "later", "queue": True}
    )
    assert queued["turn"]["queued"] is True
    listed = await client.request("turn.list", {"session_id": session_id})
    assert [row["id"] for row in listed["turns"]] == [queued["turn"]["id"]]
    cancelled = await client.request(
        "turn.cancel", {"session_id": session_id, "turn_id": queued["turn"]["id"]}
    )
    assert cancelled == {
        "cancelled": True,
        "removed": True,
        "turn_id": queued["turn"]["id"],
    }
    assert (await client.request("turn.list", {"session_id": session_id}))["turns"] == []

    again = await client.request(
        "turn.submit", {"session_id": session_id, "prompt": "take me back", "queue": True}
    )
    taken = await client.request("turn.take_back", {"session_id": session_id})
    assert taken["turn"]["id"] == again["turn"]["id"]
    empty = await client.request("turn.take_back", {"session_id": session_id})
    assert empty["turn"] is None

    await _refused(
        client, "session.create", {"name": "x", "workspace_id": "ws_missing"}, "NOT_FOUND"
    )
    untrusted = tmp_path / "untrusted"
    untrusted.mkdir()
    await _refused(
        client,
        "session.create",
        {"name": "x", "workspace_path": str(untrusted)},
        "WORKSPACE_TRUST_REQUIRED",
    )


async def test_api_edges_on_a_real_session(runtime, client, tmp_path):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (workspace / "demo.py").write_text("print('hi')\n")
    await client.request("trust.set", {"workspace_path": str(workspace)})
    created = await client.request(
        "session.create", {"name": "edge", "workspace_path": str(workspace)}
    )
    session_id = created["session"]["id"]

    # A plan with content is stored and written to disk; reading it back names
    # the file, and an empty set keeps the existing file.
    written = await client.request(
        "session.plan.set", {"session_id": session_id, "content": "# Plan\n\n1. do it"}
    )
    assert written["plan"]["content"] == "# Plan\n\n1. do it"
    assert written["plan"]["path"]
    read = await client.request("session.plan", {"session_id": session_id})
    assert read["plan"]["path"] == written["plan"]["path"]
    kept = await client.request("session.plan.set", {"session_id": session_id})
    assert kept["plan"]["path"] == written["plan"]["path"]

    peers = await client.request("session.peers", {"session_id": session_id})
    assert isinstance(peers["peers"], list)

    submitted = await client.request(
        "turn.submit",
        {
            "session_id": session_id,
            "prompt": "look at @demo.py",
            "queue": True,
            "files": ["demo.py"],
        },
    )
    assert submitted["references"][0]["path"] == "demo.py"
    await client.request("turn.cancel", {"session_id": session_id})

    # session.fork copies the session under a new name.
    forked = await client.request("session.fork", {"session_id": session_id, "name": "copy"})
    assert forked["session"]["name"] == "copy"

    await _refused(client, "turn.submit", {"session_id": session_id}, "INVALID_MESSAGE")
