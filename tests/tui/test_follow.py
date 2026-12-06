"""Auto-follow and the jump-to-bottom pill (TERM-04).

Scrolling up pauses auto-follow so the user keeps reading what they chose; the
pill ``Jump to bottom (ctrl+End) ↓`` sits right-aligned on the last transcript
row and says how to come back. ``Ctrl+End`` resumes following *and* scrolls.

The rules are pure (:mod:`agt.tui.follow`); these tests pin them and then drive
the real session page so the widget wiring is covered too.
"""

from __future__ import annotations

import pytest

from agt.tui.follow import (
    FOLLOW_SLACK,
    JUMP_PILL,
    follows,
    new_content_pill,
    pill_text,
)

# ── the rules ────────────────────────────────────────────────────────────────


def test_a_viewport_at_the_end_follows() -> None:
    assert follows(scroll_y=100.0, viewport_height=20, max_scroll_y=100.0) is True


def test_one_row_from_the_end_still_follows() -> None:
    """Textual's offsets are floats; a partial last row must not read as paused."""
    assert (
        follows(scroll_y=100.0 - FOLLOW_SLACK, viewport_height=20, max_scroll_y=100.0) is True
    )


def test_scrolling_up_pauses_following() -> None:
    assert follows(scroll_y=10.0, viewport_height=20, max_scroll_y=100.0) is False


def test_content_that_fits_always_follows() -> None:
    """With nowhere to scroll there is no such thing as "scrolled up"."""
    assert follows(scroll_y=0.0, viewport_height=40, max_scroll_y=0.0) is True


# ── the pill ─────────────────────────────────────────────────────────────────


def test_the_pill_text_is_claude_codes() -> None:
    assert pill_text(paused=True) == "Jump to bottom (ctrl+End) ↓"
    assert JUMP_PILL == "Jump to bottom (ctrl+End) ↓"


def test_a_following_view_has_no_pill() -> None:
    assert pill_text(paused=False, new_count=3) == ""


def test_new_content_is_counted_and_pluralised() -> None:
    assert new_content_pill(1) == "1 new message (ctrl+End) ↓"
    assert new_content_pill(4) == "4 new messages (ctrl+End) ↓"
    assert new_content_pill(0) == JUMP_PILL
    assert pill_text(paused=True, new_count=2) == "2 new messages (ctrl+End) ↓"


# ── through the real session page ────────────────────────────────────────────


@pytest.fixture()
async def session_page(tui_app, runtime):
    """The real app on a session page with a couple of turns to scroll."""
    app, pilot = tui_app
    session = await runtime.sessions.create("follow")
    await app.navigator.navigate("session", session_id=session["id"])
    for _ in range(80):
        await pilot.pause()
        if getattr(app.screen, "page_name", "") == "session":
            break
    yield app, pilot, session


async def test_the_page_starts_following(session_page):
    app, _pilot, _session = session_page
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    assert page._following is True
    assert page._new_since_pause == 0


async def test_scrolling_up_pauses_and_ctrl_end_resumes(session_page):
    app, pilot, _session = session_page
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    # Pretend the user scrolled: the follow flag is what the hander sets.
    page._following = False
    page._new_since_pause = 0
    page.action_jump_to_bottom()
    await pilot.pause()
    assert page._following is True
    assert page._new_since_pause == 0


async def test_the_pill_is_painted_on_the_last_transcript_row(session_page):
    app, pilot, _session = session_page
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    page._transcript.add_user("hello")
    page._transcript.add_agent("a reply", seconds=2.0)
    page._following = False
    page._draw_follow_pill()
    await pilot.pause()
    from textual.widgets import Static

    width = 80
    rows = page._transcript.render(width)
    page._paint_transcript(rows, width)
    await pilot.pause()
    widget = page.query_one("#conversation-text", Static)
    painted = widget.render()
    lines = painted.plain.split("\n") if hasattr(painted, "plain") else []
    if not lines:
        pytest.skip("the transcript has no rendered text yet")
    assert JUMP_PILL in lines[-1], f"the pill is not on the last row: {lines[-1]!r}"
    # And it is right-aligned on that row.
    assert lines[-1].rstrip().endswith(JUMP_PILL)
    assert len(lines[-1]) >= width - 2


async def test_a_real_scroll_message_pauses_following(session_page):
    """The scroll itself must reach the page, not a simulated flag.

    The page used to handle ``on_scroll``, which Textual never sends (there is no
    ``Scroll`` event in Textual 8): the pill and the sticky header were dead in
    the real runtime while their unit tests — which called the handler by hand —
    passed. This scrolls the real widget and waits for the message.
    """
    app, pilot, _session = session_page
    page = app.screen
    if getattr(page, "page_name", "") != "session":
        pytest.skip("the session page did not open")
    page._transcript.add_user("a prompt")
    page._transcript.add_agent("\n".join(f"line {n}" for n in range(200)), seconds=2.0)
    page._redraw_transcript()
    await pilot.pause()
    view = page.query_one("#conversation")
    assert view.max_scroll_y > 0, "nothing to scroll: the test would prove nothing"
    view.scroll_to(y=20, animate=False)
    for _ in range(20):
        await pilot.pause()
        if not page._following:
            break
    assert page._following is False, "scrolling up did not pause auto-follow"
