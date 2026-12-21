"""A goal keeps working until its condition is met (the daemon loop, for real).

The whole model → turn → evaluator path is real; only the model is scripted.
Each scripted call is one model request, so a script spells out the
interleaving: the user's turn, the evaluator's verdict, the continuation turn,
the next verdict.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from agt.exceptions import NotFoundError
from agt.goals.service import EVALUATOR_PROMPT


async def _session_with_agent(runtime, name="goal"):
    session = await runtime.sessions.create(name)
    agent = await runtime.db.fetch_one(
        "SELECT * FROM agents WHERE session_id = ? LIMIT 1", (session["id"],)
    )
    if agent is None:
        detail = await runtime.orchestrator.spawn_root(await runtime.sessions.get(session["id"]))
        agent = detail
    return session["id"], agent["id"]


async def _goal(runtime, session_id):
    return await runtime.goals.get(session_id)


async def _wait_until(check, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if await check():
            return True
        await asyncio.sleep(0.02)
    return False


async def _evaluating(runtime, session_id):
    return session_id in runtime.goals._evaluating


async def _state_is(runtime, session_id, state):
    row = await _goal(runtime, session_id)
    return row is not None and row["state"] == state


async def _turns(runtime, session_id):
    return await runtime.db.fetch_all(
        "SELECT source, prompt, status FROM turns WHERE session_id = ? ORDER BY rowid",
        (session_id,),
    )


async def test_a_goal_continuation_turn_actually_runs(runtime):
    """The turn queued by the evaluator must not be left sitting in the queue.

    The evaluator runs from the finishing turn's ``finally`` block, where the
    turn still counts as running, so a plain ``submit`` only queues. This is
    the regression: the queued goal turn was never started afterwards.
    """
    session_id, agent_id = await _session_with_agent(runtime)
    provider = scripted(
        [
            [text("first answer")],
            [text('{"met": false, "reason": "not yet", "next": "do more"}')],
            [text("more work")],
            [text('{"met": true, "reason": "done"}')],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.goals.set(session_id, "the work is done")
    await runtime.turn_engine.submit(session_id, "start the work", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert await _wait_until(
        lambda: _state_is(runtime, session_id, "met")
    ), f"goal never completed; row={await _goal(runtime, session_id)}"

    rows = await _turns(runtime, session_id)
    assert [row["source"] for row in rows] == ["user", "goal"], rows
    assert "Continue working towards the goal" in rows[1]["prompt"]
    events = await runtime.db.fetch_all(
        "SELECT event_type FROM events WHERE session_id = ? AND event_type LIKE 'goal.%'"
        " ORDER BY rowid",
        (session_id,),
    )
    assert [event["event_type"] for event in events] == ["goal.set", "goal.met"]


async def test_a_goal_is_judged_only_after_queued_user_work(runtime):
    """The user's queued turn goes first; the judge must not run in between."""
    session_id, agent_id = await _session_with_agent(runtime)
    provider = scripted(
        [
            [text("first")],
            [text("second")],
            [text('{"met": true, "reason": "both done"}')],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.goals.set(session_id, "both prompts are answered")
    await runtime.turn_engine.submit(session_id, "one", agent_id=agent_id)
    await runtime.turn_engine.submit(session_id, "two", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)
    assert await _wait_until(lambda: _state_is(runtime, session_id, "met"))

    assert len(provider.calls) == 3, "the judge ran between the two user turns"
    assert provider.calls[1].system != EVALUATOR_PROMPT


async def test_clearing_a_goal_while_it_is_judged_discards_the_verdict(runtime):
    """A verdict about a goal that no longer exists must not queue a turn."""
    session_id, agent_id = await _session_with_agent(runtime)
    provider = scripted(
        [
            [text("working")],
            [text('{"met": false, "reason": "not yet", "next": "more"}', delay=0.3)],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.goals.set(session_id, "never mind")
    await runtime.turn_engine.submit(session_id, "start", agent_id=agent_id)
    assert await _wait_until(lambda: _evaluating(runtime, session_id))
    assert await runtime.goals.clear(session_id) is True
    await runtime.turn_engine.wait_idle(session_id)
    await asyncio.sleep(0.4)  # let the judge finish and be discarded

    assert await _goal(runtime, session_id) is None
    rows = await _turns(runtime, session_id)
    assert [row["source"] for row in rows] == ["user"], rows


async def test_the_attempt_limit_blocks_instead_of_spinning(runtime, monkeypatch):
    monkeypatch.setattr("agt.goals.service.MAX_ATTEMPTS", 2)
    session_id, agent_id = await _session_with_agent(runtime)
    provider = scripted(
        [
            [text("start")],
            [text('{"met": false, "reason": "a", "next": "b"}')],
            [text("try again")],
            [text('{"met": false, "reason": "c", "next": "d"}')],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.goals.set(session_id, "impossible")
    await runtime.turn_engine.submit(session_id, "go", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)
    assert await _wait_until(lambda: _state_is(runtime, session_id, "blocked"))

    rows = await _turns(runtime, session_id)
    assert [row["source"] for row in rows] == ["user", "goal"], rows
    blocked = await runtime.db.fetch_one(
        "SELECT * FROM conversation_items WHERE session_id = ? AND kind = 'goal'",
        (session_id,),
    )
    assert blocked is not None
    assert '"blocked": true' in (blocked["payload"] or "")


async def test_a_transient_judge_failure_is_retried(runtime, monkeypatch):
    """One provider hiccup must not leave the goal active with nothing running."""
    monkeypatch.setattr("agt.goals.service.RETRY_BASE_SECONDS", 0.01)
    session_id, agent_id = await _session_with_agent(runtime)
    provider = scripted(
        [
            [text("first answer")],
            [error("judge hiccup")],
            [text('{"met": false, "reason": "not yet", "next": "more"}')],
            [text("more work")],
            [text('{"met": true, "reason": "done"}')],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.goals.set(session_id, "the work is done")
    await runtime.turn_engine.submit(session_id, "start", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert await _wait_until(lambda: _state_is(runtime, session_id, "met")), (
        f"the retry never ran; row={await _goal(runtime, session_id)}"
    )
    rows = await _turns(runtime, session_id)
    assert [row["source"] for row in rows] == ["user", "goal"], rows


async def test_repeated_evaluation_failures_pause_the_goal(runtime, monkeypatch):
    """A broken evaluator stops with a reason instead of retrying forever."""
    # Long enough that the retries never fire during the test: the three
    # failures come from the three user turns, deterministically.
    monkeypatch.setattr("agt.goals.service.RETRY_BASE_SECONDS", 60.0)
    session_id, agent_id = await _session_with_agent(runtime)
    provider = scripted(
        [
            [text("one")],
            [error("judge unavailable")],
            [text("two")],
            [error("judge unavailable")],
            [text("three")],
            [error("judge unavailable")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.goals.set(session_id, "condition")
    for prompt in ("one", "two", "three"):
        await runtime.turn_engine.submit(session_id, prompt, agent_id=agent_id)
        await runtime.turn_engine.wait_idle(session_id)

    assert await _wait_until(lambda: _state_is(runtime, session_id, "paused"))
    row = await _goal(runtime, session_id)
    assert "evaluation_failures" in (row["last_verdict"] or "")
    reason = await runtime.goals.reason(row)
    assert "judge unavailable" in reason
    rows = await _turns(runtime, session_id)
    assert [row["source"] for row in rows] == ["user", "user", "user"], (
        "a failed judge must not queue goal turns"
    )


async def test_a_queued_goal_turn_is_not_queued_twice(runtime):
    """The evaluator must see the continuation it already queued."""
    session_id, agent_id = await _session_with_agent(runtime)
    provider = scripted([[text("answer")]])
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.goals.set(session_id, "condition")
    await runtime.db.execute(
        "INSERT INTO turns (id, session_id, agent_id, source, prompt, status, queued_at)"
        " VALUES ('turn_queued_goal', ?, ?, 'goal', 'continue', 'queued', ?)",
        (session_id, agent_id, "2026-12-21T00:00:00.000Z"),
    )
    result = await runtime.goals.evaluate(session_id, engine=runtime.turn_engine)
    assert result["attempted"] is False
    assert result["reason"] == "goal turn queued"
    assert provider.calls == []


async def test_setting_a_goal_again_restarts_its_clock_and_attempts(runtime):
    session_id, _agent_id = await _session_with_agent(runtime)
    first = await runtime.goals.set(session_id, "first")
    await runtime.db.execute(
        "UPDATE goals SET attempts = 4, state = 'blocked' WHERE session_id = ?",
        (session_id,),
    )
    second = await runtime.goals.set(session_id, "second")

    assert second["condition"] == "second"
    assert second["state"] == "active"
    assert second["attempts"] == 0
    assert second["last_verdict"] is None
    assert second["created_at"] >= first["created_at"]


async def test_a_goal_needs_a_real_session_and_a_condition(runtime):
    with pytest.raises(NotFoundError):
        await runtime.goals.set("session_missing", "condition")

    session_id, _agent_id = await _session_with_agent(runtime)
    with pytest.raises(ValueError):
        await runtime.goals.set(session_id, "   ")
    with pytest.raises(ValueError):
        await runtime.goals.set(session_id, "x" * 4001)


# ── helpers ─────────────────────────────────────────────────────────────────


def scripted(steps):
    from agt.providers.fake import scripted_provider

    return scripted_provider(steps)


def text(value, **kwargs):
    from agt.providers.fake import ScriptStep

    return ScriptStep("text", text=value, **kwargs)


def error(value):
    from agt.providers.fake import ScriptStep

    return ScriptStep("error", text=value)
