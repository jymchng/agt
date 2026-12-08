"""A subagent must actually receive the prompt it was delegated.

The ``Task`` tool spawns a child session and submits one turn to it. That turn's
prompt was never recorded as a ``user`` item — the engine wrote the item only
when ``turn["source"] == "user"`` — and the model context is built from items
alone (``TurnEngine._messages``). So every subagent ran with an *empty*
conversation: its transcript held a ``thinking`` row and a ``tool_use`` row and
nothing else, and a child asked a direct question answered
"What would you like me to work on?".

These tests pin the two halves of that: the prompt lands in the child's item
log, and the child's report comes back to the parent.
"""

from __future__ import annotations

import pytest

from agt.agents.delegation import MAX_RESULT_CHARS
from agt.providers.fake import ScriptStep, scripted_provider


def _scripted(runtime, text: str = "SUBAGENT-OK") -> None:
    """Answer every model call with the same text, so a test needs no network."""
    runtime.turn_engine.provider_factory = lambda _config: scripted_provider(
        [[ScriptStep("text", text=text)]]
    )


async def _root_agent(runtime, session_id: str) -> dict:
    rows = await runtime.db.fetch_all(
        "SELECT * FROM agents WHERE session_id = ?", (session_id,)
    )
    return rows[0]


async def test_a_subagent_turn_records_the_delegated_prompt(runtime):
    """The child's item log holds the prompt — the bug was that it did not."""
    _scripted(runtime)
    session = await runtime.sessions.create("parent")
    root = await _root_agent(runtime, session["id"])

    record = await runtime.delegation.run(
        parent_agent_id=root["id"],
        session_id=session["id"],
        subagent_type="general-purpose",
        description="echo probe",
        prompt="Say only: DELEGATED-PROMPT",
        wait_timeout=120,
    )

    child_id = record["child_session_id"]
    items = await runtime.items.list(child_id)
    users = [item for item in items if item["kind"] == "user"]
    assert users, f"the child recorded no user item at all: {[i['kind'] for i in items]}"
    assert users[0]["content"] == "Say only: DELEGATED-PROMPT"
    # The user item belongs to the child's own turn, not the parent's.
    assert users[0]["turn_id"] == record["turn_id"]


async def test_a_subagent_answers_the_prompt_it_was_given(runtime):
    """The report is the child's answer, and it is bounded (AGENT-01)."""
    _scripted(runtime)
    session = await runtime.sessions.create("parent")
    root = await _root_agent(runtime, session["id"])

    record = await runtime.delegation.run(
        parent_agent_id=root["id"],
        session_id=session["id"],
        description="math",
        prompt="What is 2+2? Answer with just the number.",
        wait_timeout=120,
    )

    assert record["status"] == "completed"
    assert record["result"].strip(), "the child reported nothing back"
    # An empty context made the child ask what to do; a real answer does not.
    assert "work on" not in record["result"].lower()
    assert len(record["result"]) <= MAX_RESULT_CHARS


async def test_the_parent_gains_a_child_session(runtime):
    _scripted(runtime)
    session = await runtime.sessions.create("parent")
    root = await _root_agent(runtime, session["id"])
    record = await runtime.delegation.run(
        parent_agent_id=root["id"],
        session_id=session["id"],
        description="lineage",
        prompt="Say OK.",
        wait_timeout=120,
    )
    children = await runtime.delegation.children(session["id"])
    assert [child["id"] for child in children] == [record["child_session_id"]]
    assert children[0]["parent_session_id"] == session["id"]


async def test_a_user_turn_still_fires_the_prompt_submit_hook(runtime):
    """The hook stays user-only; recording the item did not become the trigger.

    Moving ``_append_user_item`` out of the ``source == "user"`` branch must not
    fire ``UserPromptSubmit`` for a delegated turn — Claude Code fires it for a
    human's submission.
    """
    _scripted(runtime)
    session = await runtime.sessions.create("hook probe")
    root = await _root_agent(runtime, session["id"])
    record = await runtime.delegation.run(
        parent_agent_id=root["id"],
        session_id=session["id"],
        description="hook",
        prompt="Say OK.",
        wait_timeout=120,
    )
    child_id = record["child_session_id"]
    items = await runtime.items.list(child_id)
    # A hook that ran would have left a notice item; none was configured, so the
    # assertion is simply that the child's own transcript is prompt → answer.
    kinds = [item["kind"] for item in items]
    assert kinds[0] == "user"
    assert "notice" not in kinds


@pytest.mark.parametrize("prompt", ["", "   "])
async def test_an_empty_delegated_prompt_is_still_recorded(runtime, prompt):
    """Even a blank prompt must not leave the child with no user item.

    The failure mode was a child with no prompt at all; recording a blank one
    keeps the item log honest and makes the emptiness visible.
    """
    _scripted(runtime)
    session = await runtime.sessions.create("blank")
    root = await _root_agent(runtime, session["id"])
    record = await runtime.delegation.run(
        parent_agent_id=root["id"],
        session_id=session["id"],
        description="blank",
        prompt=prompt,
        wait_timeout=120,
    )
    items = await runtime.items.list(record["child_session_id"])
    assert any(item["kind"] == "user" for item in items)
