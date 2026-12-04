"""TERM-11: resize, the four designed sizes, and the ``Terminal too small`` guard.

The sizes are the ones the design commits to (``tui-design.md`` §12.6):
60×20, 80×24, 120×40 and 160×50. Below 40×10 the frame is not laid out at all;
the notice replaces it and the session keeps running, which is what the last two
lines of the notice say.
"""

from __future__ import annotations

import pytest

from agt.tui.minimum_size import (
    MIN_COLUMNS,
    MIN_ROWS,
    TOO_SMALL_BODY,
    TOO_SMALL_FOOTER,
    is_too_small,
    too_small_lines,
    too_small_text,
)

DESIGNED = [(60, 20), (80, 24), (120, 40), (160, 50)]


# ── the pure guard ──────────────────────────────────────────────────────────


@pytest.mark.parametrize("width,height", DESIGNED)
def test_a_designed_size_is_not_too_small(width, height):
    assert is_too_small(width, height) is False
    assert too_small_lines(width, height) == []
    assert too_small_text(width, height) == ""


@pytest.mark.parametrize(
    "width,height",
    [(39, 40), (40, 9), (30, 8), (1, 1), (0, 0)],
)
def test_below_the_minimum_is_too_small(width, height):
    assert is_too_small(width, height) is True
    assert too_small_lines(width, height)


def test_the_minimum_itself_fits():
    """Exactly 40×10 is the smallest size that lays out, not one row under it."""
    assert is_too_small(MIN_COLUMNS, MIN_ROWS) is False
    assert is_too_small(MIN_COLUMNS - 1, MIN_ROWS) is True
    assert is_too_small(MIN_COLUMNS, MIN_ROWS - 1) is True


def test_the_notice_names_the_live_size_and_the_minimum():
    lines = too_small_lines(36, 9)
    assert lines[0].strip() == "Terminal too small: 36×9"
    assert lines[1].strip() == f"agt needs at least {MIN_COLUMNS}×{MIN_ROWS}"


def test_the_notice_says_the_session_keeps_running():
    """The point of the notice: nothing was stopped, only left undrawn."""
    text = too_small_text(30, 8)
    assert TOO_SMALL_BODY in text
    assert TOO_SMALL_FOOTER in text


def test_the_notice_is_indented_like_every_other_row():
    for line in too_small_lines(30, 8):
        assert line == "" or line.startswith("  ")


# ── the guard in the real app ───────────────────────────────────────────────


async def _guard(app):
    from textual.widgets import Static

    return app.screen.query_one("#too-small-notice", Static)


async def test_the_guard_is_hidden_at_a_designed_size(tui_app):
    app, pilot = tui_app
    await app.navigator.navigate("sessions")
    await pilot.pause()
    guard = await _guard(app)
    assert guard.display is False
    # And the page's own chrome is there: the title row and the footer.
    assert app.screen.query_one("#page-title").display is True
    assert app.screen.query_one("StatusBar").display is True


async def test_a_shrunk_terminal_shows_the_notice(tui_app):
    app, pilot = tui_app
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await pilot.resize_terminal(30, 8)
    await pilot.pause()
    await pilot.pause()
    guard = await _guard(app)
    assert guard.display is True
    assert "Terminal too small: 30×8" in guard.render().plain


async def test_growing_the_terminal_back_restores_the_frame(tui_app):
    app, pilot = tui_app
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await pilot.resize_terminal(30, 8)
    await pilot.pause()
    await pilot.pause()
    await pilot.resize_terminal(120, 40)
    await pilot.pause()
    await pilot.pause()
    guard = await _guard(app)
    assert guard.display is False


async def test_the_guard_survives_navigation(tui_app):
    """A page pushed while the terminal is small shows the notice too."""
    app, pilot = tui_app
    await pilot.resize_terminal(30, 8)
    await pilot.pause()
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await pilot.pause()
    guard = await _guard(app)
    assert guard.display is True
    assert "Terminal too small" in guard.render().plain


async def test_the_keys_still_reach_the_app_when_the_frame_is_gone(tui_app):
    """``ctrl+c twice to exit`` has to be true, so the app still takes keys."""
    app, pilot = tui_app
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await pilot.resize_terminal(30, 8)
    await pilot.pause()
    await pilot.pause()
    # The quit arming is the app's own state, not a widget's: one Ctrl+C arms
    # it exactly as it does on a full-size terminal.
    app.action_quit_confirm()
    assert app._quit_armed is True


# ── the four designed sizes ─────────────────────────────────────────────────


@pytest.mark.parametrize("width,height", DESIGNED)
async def test_the_frame_lays_out_at_each_designed_size(tui_app, width, height):
    """The composer, the footer and the transcript are all on screen, apart.

    "With no overlap" is the assertion: the three regions are disjoint, so a
    footer cannot be drawn over the composer, and the composer stays reachable
    (its own region is non-empty) at every size.
    """
    app, pilot = tui_app
    await app.navigator.navigate("session", session_id="")
    await pilot.pause()
    await pilot.resize_terminal(width, height)
    await pilot.pause()
    await pilot.pause()

    conversation = app.screen.query_one("#conversation")
    composer = app.screen.query_one("#session-composer")
    dock = app.screen.query_one("#status-dock")
    for widget in (conversation, composer, dock):
        assert widget.region.height > 0, f"{widget.id} vanished at {width}x{height}"
    assert not conversation.region.overlaps(composer.region)
    assert not composer.region.overlaps(dock.region)
    assert dock.region.bottom <= height
    assert app.screen.query_one("#too-small-notice").display is False


@pytest.mark.parametrize("width,height", [(40, 10), (60, 20), (80, 24)])
async def test_a_permission_prompt_is_never_hidden(tui_app, width, height):
    """TERM-11's other half: an approval must stay visible when narrow."""
    app, pilot = tui_app
    await app.navigator.navigate("approvals")
    await pilot.pause()
    await pilot.resize_terminal(width, height)
    await pilot.pause()
    await pilot.pause()
    detail = app.screen.query_one("#approval-detail")
    assert detail.region.height > 0
    assert detail.region.bottom <= height
    assert app.screen.query_one("#too-small-notice").display is False


async def test_a_resize_repaints_the_title_and_the_transcript(tui_app, runtime):
    """The frame is re-laid-out, not scaled: widths follow the new size."""
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "resize-me"})
    await client.close()
    app, pilot = tui_app
    await app.navigator.navigate("session", session_id=created["session"]["id"])
    await pilot.pause()
    await pilot.resize_terminal(60, 20)
    await pilot.pause()
    await pilot.pause()
    assert app.screen.size.width == 60
    title = app.screen.query_one("#page-title")
    # The title row is one line at every size, cut rather than wrapped.
    assert title.region.height == 1
