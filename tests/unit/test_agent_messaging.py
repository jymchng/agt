"""Agent-to-agent messaging: handle resolution, the two tools, and peers.

The broker already delivered bytes to an inbox. What was missing was
*addressing*: a model had no way to learn who it could talk to (no
``list_agents`` tool), no way to send a message as a tool at all (``SendMessage``
did not exist), and no name resolution, so the only addressable thing was a raw
agent id that nobody knows.

Reference: Claude Code's ``sub-agents#subagent-names`` — an agent is addressed by
name, and a collision is an error, never a coin flip.
"""

from __future__ import annotations

import pytest

from agt.agents.messaging import (
    AmbiguousHandle,
    Messenger,
    UnknownAgent,
    resolve_handle,
)
from agt.turns.tools import BUILTIN_TOOLS

_AGENTS = [
    {"id": "id-root", "name": "main"},
    {"id": "id-rev", "name": "reviewer"},
    {"id": "id-rev2", "name": "reviewer-two"},
    {"id": "id-test", "name": "tester"},
]


# ── handle resolution ────────────────────────────────────────────────────────


def test_an_id_resolves_to_its_agent() -> None:
    assert resolve_handle("id-rev", _AGENTS)["name"] == "reviewer"


def test_an_exact_name_resolves() -> None:
    assert resolve_handle("tester", _AGENTS)["id"] == "id-test"


def test_an_at_handle_resolves_like_the_bare_name() -> None:
    """The composer writes ``@reviewer``; the tool takes ``reviewer``. Same agent."""
    assert resolve_handle("@reviewer", _AGENTS)["id"] == "id-rev"


def test_a_unique_prefix_resolves() -> None:
    assert resolve_handle("test", _AGENTS)["id"] == "id-test"


def test_an_ambiguous_prefix_is_refused_and_names_the_candidates() -> None:
    """``rev`` matches two agents: delivering to either would be a guess."""
    with pytest.raises(AmbiguousHandle) as caught:
        resolve_handle("rev", _AGENTS)
    assert "reviewer" in str(caught.value)
    assert "reviewer-two" in str(caught.value)


def test_an_exact_name_wins_over_a_prefix_match() -> None:
    """``reviewer`` must not be stolen by ``reviewer-two``'s prefix."""
    assert resolve_handle("reviewer", _AGENTS)["id"] == "id-rev"


def test_an_unknown_handle_is_an_error_not_a_default() -> None:
    with pytest.raises(UnknownAgent):
        resolve_handle("nobody", _AGENTS)


def test_an_empty_handle_names_nobody() -> None:
    with pytest.raises(UnknownAgent):
        resolve_handle("  ", _AGENTS)


def test_an_empty_session_has_no_addressable_agents() -> None:
    with pytest.raises(UnknownAgent):
        resolve_handle("reviewer", [])


# ── the model's tools ────────────────────────────────────────────────────────


def test_send_message_is_a_real_model_tool() -> None:
    spec = BUILTIN_TOOLS["SendMessage"]
    assert "to" in spec.input_schema["properties"]
    assert "message" in spec.input_schema["properties"]
    assert spec.input_schema["required"] == ["to", "message"]
    assert spec.handler is not None


def test_list_agents_is_a_real_model_tool() -> None:
    spec = BUILTIN_TOOLS["ListAgents"]
    assert spec.handler is not None
    assert spec.input_schema["properties"] == {}


def test_sending_a_message_is_not_a_mutating_permission() -> None:
    """It writes no file, so it must not ask the user to approve it."""
    assert BUILTIN_TOOLS["SendMessage"].mutating is False
    assert BUILTIN_TOOLS["ListAgents"].mutating is False


# ── the messenger ────────────────────────────────────────────────────────────


class _FakeAgents:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    async def list(self, session_id: str) -> list[dict]:
        _ = session_id
        return self._rows


class _FakeQueues:
    def __init__(self, depths: dict[str, int]) -> None:
        self._depths = depths

    def depth(self, name: str) -> dict:
        return {"pending": self._depths.get(name, 0), "capacity": 100}


class _FakeBroker:
    def __init__(self, depths: dict[str, int]) -> None:
        self.queues = _FakeQueues(depths)


class _FakeOrchestrator:
    def __init__(self) -> None:
        self.sent: list[tuple[str, str, str]] = []

    async def send_to_agent(self, target_id, content, *, sender_agent_id=None, kind="user_message"):
        self.sent.append((target_id, content, kind))
        return {"message_id": "msg-1"}


class _FakeRuntime:
    def __init__(self, rows: list[dict], depths: dict[str, int] | None = None) -> None:
        self.agents = _FakeAgents(rows)
        self.broker = _FakeBroker(depths or {})
        self.orchestrator = _FakeOrchestrator()


async def test_list_agents_marks_the_caller() -> None:
    runtime = _FakeRuntime(_AGENTS)
    rows = await Messenger(runtime).list_agents("sess", me="id-rev")
    mine = [row for row in rows if row["self"]]
    assert [row["name"] for row in mine] == ["reviewer"]
    assert all(row["handle"].startswith("@") for row in rows)


async def test_a_send_resolves_the_handle_and_delivers_once() -> None:
    runtime = _FakeRuntime(_AGENTS)
    result = await Messenger(runtime).send(
        sender_agent_id="id-root",
        session_id="sess",
        target="@tester",
        content="run the suite",
    )
    assert result["delivered"] is True
    assert result["to"] == "tester"
    assert runtime.orchestrator.sent == [("id-test", "run the suite", "agent_message")]


async def test_an_unknown_target_is_reported_not_raised() -> None:
    """The model gets a sentence it can act on, and nothing is delivered."""
    runtime = _FakeRuntime(_AGENTS)
    result = await Messenger(runtime).send(
        sender_agent_id="id-root", session_id="sess", target="nobody", content="hi"
    )
    assert result["delivered"] is False
    assert "nobody" in result["error"]
    assert runtime.orchestrator.sent == []


async def test_an_ambiguous_target_delivers_nothing() -> None:
    runtime = _FakeRuntime(_AGENTS)
    result = await Messenger(runtime).send(
        sender_agent_id="id-root", session_id="sess", target="rev", content="hi"
    )
    assert result["delivered"] is False
    assert runtime.orchestrator.sent == []


async def test_in_reply_to_and_notify_when_idle_ride_along() -> None:
    runtime = _FakeRuntime(_AGENTS)
    result = await Messenger(runtime).send(
        sender_agent_id="id-root",
        session_id="sess",
        target="tester",
        content="hi",
        summary="a label",
        in_reply_to="msg-0",
        notify_when_idle=True,
    )
    assert result["in_reply_to"] == "msg-0"
    assert result["notify_when_idle"] is True
    assert result["summary"] == "a label"


async def test_waiting_counts_read_the_real_inbox_queue_name() -> None:
    """The queue is ``agent:<id>``; a wrong name would always report zero."""
    runtime = _FakeRuntime(_AGENTS, depths={"agent:id-rev": 3})
    assert await Messenger(runtime).waiting_messages("id-rev") == 3
    assert await Messenger(runtime).waiting_messages("id-test") == 0


async def test_waiting_on_an_agent_with_no_queue_is_zero_not_an_error() -> None:
    class _Missing:
        def depth(self, name: str) -> dict:
            raise KeyError(name)

    runtime = _FakeRuntime(_AGENTS)
    runtime.broker.queues = _Missing()
    assert await Messenger(runtime).waiting_messages("id-rev") == 0
