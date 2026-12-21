"""The shared turn queue: the user's prompts are listed, the daemon's are not.

The queue is one table, but two audiences: prompts the user submitted (the
resume-style queued block, take-back and send-now act on these) and input the
daemon enqueued for itself (monitor notices, steered text, subagent results),
which must never appear in the user's queue UI (COMP-28).
"""

from __future__ import annotations


async def _session(runtime, name: str = "queue") -> str:
    return (await runtime.sessions.create(name))["id"]


async def test_the_queue_lists_only_the_users_own_prompts(runtime, client):
    session_id = await _session(runtime)
    await runtime.turn_store.enqueue(session_id=session_id, prompt="mine")
    await runtime.turn_store.enqueue(
        session_id=session_id, prompt="monitor note", source="monitor"
    )
    await runtime.turn_store.enqueue(session_id=session_id, prompt="steered", source="steer")

    reply = await client.request("turn.queue", {"session_id": session_id})
    assert [row["prompt"] for row in reply["queued"]] == ["mine"]
    assert reply["queued_count"] == 1, "daemon input is never counted"
    assert all(row["source"] == "user" for row in reply["queued"])


async def test_take_back_skips_input_the_daemon_queued(runtime, client):
    """The newest row may be a notice; the user's newest prompt still comes back."""
    session_id = await _session(runtime)
    await runtime.turn_store.enqueue(session_id=session_id, prompt="mine")
    await runtime.turn_store.enqueue(session_id=session_id, prompt="later notice", source="monitor")

    reply = await client.request("turn.take_back", {"session_id": session_id})
    assert reply["prompt"] == "mine"
    left = await runtime.turn_store.queued(session_id)
    assert [row["source"] for row in left] == ["monitor"], "the daemon's own row stays"

    empty = await client.request("turn.take_back", {"session_id": session_id})
    assert empty["prompt"] is None, "nothing of the user's is left to take"


async def test_take_back_takes_a_named_turn(runtime, client):
    session_id = await _session(runtime)
    first = await runtime.turn_store.enqueue(session_id=session_id, prompt="first")
    await runtime.turn_store.enqueue(session_id=session_id, prompt="second")
    reply = await client.request(
        "turn.take_back", {"session_id": session_id, "turn_id": first["id"]}
    )
    assert reply["prompt"] == "first"
    assert [row["prompt"] for row in await runtime.turn_store.queued(session_id)] == ["second"]


async def test_send_now_without_a_running_turn_leaves_the_queue(runtime, client):
    session_id = await _session(runtime)
    await runtime.turn_store.enqueue(session_id=session_id, prompt="mine")
    reply = await client.request("turn.send_now", {"session_id": session_id})
    assert reply["sent"] == []
    assert await runtime.turn_store.queued_count(session_id, source="user") == 1


async def test_send_now_moves_the_users_prompts_into_the_running_turn(
    runtime, client, monkeypatch
):
    session_id = await _session(runtime)
    await runtime.turn_store.enqueue(session_id=session_id, prompt="mine")
    await runtime.turn_store.enqueue(session_id=session_id, prompt="mine too")
    await runtime.turn_store.enqueue(session_id=session_id, prompt="notice", source="monitor")
    monkeypatch.setattr(runtime.turn_engine, "is_running", lambda _session_id: True)

    reply = await client.request("turn.send_now", {"session_id": session_id})
    assert [turn["prompt"] for turn in reply["sent"]] == ["mine", "mine too"]
    left = await runtime.turn_store.queued(session_id)
    assert [row["source"] for row in left] == ["monitor"]
    pending = await runtime.db.fetch_all(
        "SELECT content FROM pending_inputs WHERE session_id = ? ORDER BY created_at", (session_id,)
    )
    assert [row["content"] for row in pending] == ["mine", "mine too"]
