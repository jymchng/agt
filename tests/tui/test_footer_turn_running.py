"""The footer's ``esc to interrupt`` follows the turn the page is running.

The live 2026-12-07 side-by-side caught this: Claude Code's footer read
``⏸ manual mode on · esc to interrupt`` for the whole of a slow turn, and agt's
read ``⏸ manual mode on · ? for shortcuts`` — no stop key, on a turn the user
could see running. The cause was the signal: the footer's running state came
only from ``runtime_status["agents"]["working"]``, and a session page's turn is
not an agent row, so nothing ever told the footer a turn was in flight.

``UIState.turn_running`` is that signal now, set by the page on
``_start_turn``/``_end_turn``. These tests drive the app, not the pure
``StatusLine``, because the bug was in the wiring rather than in the renderer.
"""

from __future__ import annotations

from agt.tui.statusline import INTERRUPT_HINT, SHORTCUTS_HINT, StatusLine


def _footer(app) -> str:
    return StatusLine(app.status_state()).render(110).plain


async def _session_page(app, pilot):
    await app.navigator.navigate("session")
    for _ in range(12):
        await pilot.pause()
    return app.screen


async def test_a_running_turn_offers_the_stop_key(tui_app) -> None:
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="hi")
    await pilot.pause()
    assert app.status_state().state == "working"
    row = _footer(app)
    assert INTERRUPT_HINT in row
    assert SHORTCUTS_HINT not in row


async def test_the_stop_key_goes_when_the_turn_ends(tui_app) -> None:
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="hi")
    await pilot.pause()
    page._end_turn()
    await pilot.pause()
    assert app.status_state().state != "working"
    assert INTERRUPT_HINT not in _footer(app)


def test_the_flag_starts_clear() -> None:
    """A fresh store must not claim a turn is running."""
    from agt.tui.state.store import UIState

    assert UIState().turn_running is False


async def test_a_running_turn_drives_the_animation_clock(tui_app) -> None:
    """The mark and the counters advance only if the app's clock is running."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="hi")
    await pilot.pause()
    before = app.state.frame
    app._tick()
    app._tick()
    assert app.state.frame > before


def test_a_tick_after_the_screen_stack_is_emptied_does_nothing() -> None:
    """The animation timer must survive the instant a shutdown empties the stack.

    ``AgtApp._tick`` read ``self.screen`` unguarded, so a tick that landed after
    the stack was emptied raised ``ScreenStackError`` out of ``run_test`` at
    teardown — an ERROR for a test whose body had passed, seen once in a full
    run. Deterministic form: an app that was never mounted has no screens, which
    is exactly the state the race produces.
    """
    from agt.tui.app import AgtApp

    app = AgtApp("/nonexistent.sock")
    app._driving = True
    app.state.turn_running = True
    assert app._screen_stack == []
    app._tick()  # must not raise
