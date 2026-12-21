"""``session.list`` carries the facts a resume picker draws (SESS-03).

The overview joins workspace, branch, last activity/outcome, model, goal phase,
size and live state in batch queries. What is asserted here is the contract the
TUI relies on: a fact that exists is present and correct, and a fact that does
not exist is *absent* rather than a zero or an empty string.
"""

from __future__ import annotations

from agt.utils import iso_now


async def test_a_session_row_carries_its_derived_facts(runtime, client):
    created = await runtime.sessions.create("pick me", prompt="first prompt")
    session_id = created["id"]
    later = "2026-12-21T10:00:00+00:00"
    await runtime.db.execute(
        "INSERT INTO turns (id, session_id, prompt, status, model, stop_reason,"
        " queued_at, started_at, ended_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("turn-1", session_id, "first prompt", "completed", "gpt-6-luna",
         "end_turn", later, later, later),
    )
    await runtime.db.execute(
        "INSERT INTO goals (session_id, condition, state, last_verdict, created_at, updated_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (session_id, "all tests pass", "active", "not met", later, later),
    )
    await runtime.db.execute(
        "INSERT INTO conversation_items (id, session_id, seq, kind, content, payload, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        ("item-1", session_id, 1, "message", "hello there", "{}", later),
    )

    listing = await client.request("session.list", {})
    row = next(row for row in listing["sessions"] if row["id"] == session_id)

    assert row["last_activity_at"] == later
    assert row["last_outcome"] == {
        "status": "completed",
        "stop_reason": "end_turn",
        "error": "",
    }
    assert row["model"] == "gpt-6-luna"
    assert row["goal"] == {
        "state": "active",
        "condition": "all tests pass",
        "last_verdict": "not met",
    }
    assert row["turn_count"] == 1
    assert row["size_bytes"] >= len("hello there")
    # This test's own connected client is attached to the session's root agent.
    assert row["live"] == {
        "turn_running": False,
        "agents": 1,
        "attached_clients": 1,
        "pending_approvals": 0,
    }


async def test_a_session_with_no_history_omits_rather_than_invents(runtime, client):
    """No turn, no goal, no workspace: the keys are absent, not zeroed."""
    created = await runtime.sessions.create("bare")
    listing = await client.request("session.list", {})
    row = next(row for row in listing["sessions"] if row["id"] == created["id"])

    assert "last_outcome" not in row
    assert "last_activity_at" not in row
    assert "goal" not in row
    assert "branch" not in row
    assert "workspace_path" not in row
    # The counters that always have a meaning are present and zero.
    assert row["turn_count"] == 0
    assert row["size_bytes"] == 0
    assert row["live"]["turn_running"] is False


async def test_the_latest_turn_is_the_last_outcome(runtime, client):
    created = await runtime.sessions.create("two turns")
    session_id = created["id"]
    for index, (status, at) in enumerate(
        [("failed", "2026-12-21T09:00:00+00:00"), ("completed", "2026-12-21T11:00:00+00:00")]
    ):
        await runtime.db.execute(
            "INSERT INTO turns (id, session_id, prompt, status, queued_at, ended_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (f"turn-{index}", session_id, "p", status, at, at),
        )
    listing = await client.request("session.list", {})
    row = next(row for row in listing["sessions"] if row["id"] == session_id)
    assert row["last_outcome"]["status"] == "completed"
    assert row["last_activity_at"] == "2026-12-21T11:00:00+00:00"
    assert row["turn_count"] == 2


async def test_the_workspace_and_worktree_branch_are_joined(runtime, client, tmp_path):
    workspace = await runtime.workspaces.register(tmp_path)
    created = await runtime.sessions.create(
        "in a worktree", workspace_id=workspace["id"]
    )
    await runtime.db.execute(
        "INSERT INTO worktrees (id, workspace_id, path, branch, status, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        ("wt-1", workspace["id"], "/tmp/somewhere", "feature/picker", "active", iso_now()),
    )
    listing = await client.request("session.list", {})
    row = next(row for row in listing["sessions"] if row["id"] == created["id"])
    assert row["workspace_path"] == str(tmp_path)
    assert row["branch"] == "feature/picker"
