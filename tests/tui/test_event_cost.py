"""The page must not refetch the session once per streamed token (REND/TERM).

The stutter's cause was structural, not a slow frame: the socket delivers one
``turn.delta`` per streamed token, ``SessionPage.on_runtime_event`` refetched on
*every* envelope whose ``apply_event`` answer was truthy, and that answer is a
dict for every event. Each token therefore paid eight sequential daemon
round-trips (``session.get``, ``runtime.status``, ``session.plan``,
``workspace.get``, ``agents.definitions``, the help listing, ``items.list``) plus
a full transcript rebuild and relayout — thousands of times per turn, which is
what made the TUI feel heavier than the reference.
"""

from __future__ import annotations

import pytest

from agt.tui.state.store import changes_the_session


@pytest.mark.parametrize(
    "event_type",
    ["turn.delta", "agent.progress", "notice", "heartbeat", "log", "process.output"],
)
def test_a_streaming_event_does_not_earn_a_refetch(event_type: str) -> None:
    assert changes_the_session({"event_type": event_type}) is False


@pytest.mark.parametrize(
    "event_type",
    [
        "turn.completed",
        "turn.failed",
        "turn.cancelled",
        "session.completed",
        "session.mode_changed",
        "session.plan_decided",
        "session.model_changed",
        "agent.started",
        "agent.completed",
        "permission.approved",
        "permission.rejected",
        "item.appended",
        # A process starting or ending changes the footer's background pills
        # (``N shells``/``N monitors``), which the page re-reads from
        # ``runtime.status`` when it refreshes; without this the pill stayed at
        # ``1 shell`` for a shell that had already exited (BG-01).
        "process.started",
        "process.exited",
        "process.restarted",
    ],
)
def test_a_session_changing_event_still_refetches(event_type: str) -> None:
    """The gate must not starve the screen: these are what repaint it."""
    assert changes_the_session({"event_type": event_type}) is True


def test_an_unknown_event_is_cheap() -> None:
    """A future event type costs a render, not a round-trip, until it is listed."""
    assert changes_the_session({"event_type": "something.new"}) is False
    assert changes_the_session({}) is False
