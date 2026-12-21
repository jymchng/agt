"""BG-26: the footer names the goal the session is working toward.

Claude Code's footer puts ``◎ /goal active (3m)`` immediately after the
permission-mode pill, in the permission colour, and counts elapsed from when the
goal was set. A paused goal is the same segment with no counter.

The segment is fed from the daemon's own record, never from what the client last
typed: another client can set or clear a goal, and the engine changes the state
as it evaluates the condition, so a remembered copy is a copy that goes stale.
"""

from __future__ import annotations

import time

import pytest

from agt.tui.statusline import StatusLine, StatusState, goal_elapsed


@pytest.fixture(autouse=True)
def _restore_theme():
    """An ``AgtApp`` installs a theme process-wide; put the old one back."""
    from agt.tui.theme import current_theme, use_theme

    before = current_theme()
    yield
    use_theme(before)


def _footer(**fields) -> StatusLine:
    return StatusLine(StatusState(**fields))


def test_no_goal_no_segment() -> None:
    """A footer that named a goal the session does not have is worse than none."""
    assert _footer()._goal_words() == ""
    assert not any("goal" in text for text, _token, _join in _footer().segments())


def test_an_active_goal_names_its_elapsed_in_the_largest_unit() -> None:
    line = _footer(goal_state="active", goal_since=time.time() - 180)
    words = line._goal_words()
    assert words.startswith("\u25ce /goal active (")
    assert words.endswith("m)"), words


def test_a_goal_under_a_second_has_no_counter() -> None:
    """The counter is dropped rather than drawn as ``0s``."""
    now = time.time()
    assert goal_elapsed(now, now=now + 0.4) == ""
    words = _footer(goal_state="active", goal_since=now)._goal_words()
    assert "(" not in words


def test_a_paused_goal_does_not_count() -> None:
    """A paused clock that kept counting would report time not spent working."""
    words = _footer(goal_state="paused", goal_since=time.time() - 600)._goal_words()
    assert words == "\u25ce /goal paused"


def test_a_goal_with_no_start_time_still_appears_but_does_not_count() -> None:
    words = _footer(goal_state="active")._goal_words()
    assert words == "\u25ce /goal active"
    assert goal_elapsed(0) == ""


@pytest.mark.parametrize(
    "seconds,expected",
    [(1, "1s"), (59, "59s"), (60, "1m"), (3599, "59m"), (3600, "1h"), (90000, "1d")],
)
def test_the_largest_unit_only(seconds: int, expected: str) -> None:
    """``1h 47m 12s`` in a footer shoves the shortcuts hint off a narrow terminal."""
    assert goal_elapsed(1000.0, now=1000.0 + seconds) == expected


def test_the_goal_segment_follows_the_permission_pill() -> None:
    """Claude Code's order: pill, cycle hint, goal, then the counts."""
    footer = _footer(mode="acceptEdits", goal_state="active", goal_since=time.time() - 120, shells=1)
    texts = [text for text, _token, _join in footer.segments()]
    assert texts[0].startswith("\u23f5\u23f5 ")
    goal_at = next(index for index, text in enumerate(texts) if "/goal" in text)
    pill_at = texts.index(next(text for text in texts if text.startswith("\u23f5\u23f5 ")))
    assert goal_at == pill_at + 2, "pill, then (shift+tab to cycle), then the goal"


def test_the_goal_is_drawn_in_the_permission_colour() -> None:
    footer = _footer(goal_state="active")
    token = next(token for text, token, _join in footer.segments() if "/goal" in text)
    assert token == "agent"


def test_the_ascii_glyph_set_flattens_the_mark() -> None:
    from agt.tui.theme import ASCII_GLYPHS, current_theme, use_theme

    before = current_theme()
    try:
        use_theme(before.with_glyphs(ASCII_GLYPHS))
        words = _footer(goal_state="paused")._goal_words()
        assert words == "o /goal paused"
    finally:
        use_theme(before)


# ── against the runtime ──────────────────────────────────────────────────────


async def test_a_set_goal_reaches_the_footer(runtime) -> None:
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "goal-footer"})
    session_id = created["session"]["id"]
    await client.request("goal.set", {"session_id": session_id, "condition": "ship the tests"})
    goal = (await client.request("goal.get", {"session_id": session_id}))["goal"]
    assert goal["state"] == "active"
    assert goal["condition"] == "ship the tests"

    footer = _footer(goal_state=str(goal["state"]), goal_since=time.time())
    assert "/goal active" in footer._goal_words()


async def test_the_app_takes_the_goal_from_the_daemon_not_from_a_typing(tui_app, runtime) -> None:
    """A goal set by another client still reaches this footer (BG-26)."""
    from agt.ipc.client import RuntimeClient

    app, pilot = tui_app
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "goal-app"})
    session_id = created["session"]["id"]
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()

    await client.request("goal.set", {"session_id": session_id, "condition": "land parity"})
    app._track_goal(
        {
            "event_type": "goal.set",
            "session_id": session_id,
            "payload": {"condition": "land parity"},
        }
    )
    assert app.session_goal["state"] == "active"
    assert "/goal active" in app.status_state().goal_state or app.status_state().goal_state == "active"

    app._track_goal({"event_type": "goal.cleared", "session_id": session_id})
    assert app.session_goal == {}, "a cleared goal must leave no segment behind"


async def test_a_goal_event_for_another_session_is_ignored(tui_app) -> None:
    app, _pilot = tui_app
    app.current_session_id = "session_mine"
    app._track_goal(
        {"event_type": "goal.set", "session_id": "session_other", "payload": {"condition": "x"}}
    )
    assert app.session_goal == {}


async def test_the_counter_ages_without_another_change(tui_app) -> None:
    """A goal's age is information, so it must not wait for a repaint.

    Verified live in tmux first: the segment read ``(2s)`` and stayed there, so
    the footer was only repainted by other activity. The app now ages the
    counter once a second itself (BG-26).
    """

    app, _pilot = tui_app
    app.session_goal = {"state": "active", "created_at": "2026-12-06T00:00:00Z"}
    app._goal_painted_at = 0.0
    app.state.notice = None
    app._toast = ""
    app._driving = False
    app._tick()
    assert app._goal_painted_at > 0.0, "the goal counter must repaint on its own"


async def test_the_counter_does_not_repaint_twelve_times_a_second(tui_app) -> None:

    app, _pilot = tui_app
    app.session_goal = {"state": "active", "created_at": "2026-12-06T00:00:00Z"}
    app._tick()
    first = app._goal_painted_at
    app._tick()
    assert app._goal_painted_at == first, "the value's smallest unit is a second"


async def test_a_paused_goal_does_not_age(tui_app) -> None:
    app, _pilot = tui_app
    app.session_goal = {"state": "paused", "created_at": "2026-12-06T00:00:00Z"}
    app._goal_painted_at = 0.0
    app._tick()
    assert app._goal_painted_at == 0.0


def test_a_met_goal_is_worded_achieved() -> None:
    """The record says ``met``; Claude Code's word for it is "achieved"."""
    words = _footer(goal_state="met", goal_since=time.time() - 60)._goal_words()
    assert words == "\u25ce /goal achieved"


async def test_every_goal_transition_reaches_the_footer(tui_app) -> None:
    """Met, blocked, paused and resumed are events too, not only set/clear."""
    app, _pilot = tui_app
    app.current_session_id = "session_goal_events"

    def event(kind: str, **payload) -> None:
        app._track_goal(
            {"event_type": kind, "session_id": "session_goal_events", "payload": payload}
        )

    event("goal.set", condition="ship it", state="active", created_at="2026-12-06T00:00:00Z")
    assert app.session_goal["state"] == "active"
    assert app.session_goal["created_at"] == "2026-12-06T00:00:00Z"

    event("goal.blocked", condition="ship it", state="blocked")
    assert app.session_goal["state"] == "blocked"
    assert app.status_state().goal_state == "blocked"

    event("goal.resumed", condition="ship it", state="active")
    assert app.session_goal["state"] == "active"

    event("goal.met", condition="ship it", state="met")
    assert app.session_goal["state"] == "met"

    # An older daemon's event names mean the same thing.
    event("goal.achieved", condition="ship it")
    assert app.session_goal["state"] == "met"
    event("goal.paused", condition="ship it")
    assert app.session_goal["state"] == "paused"
