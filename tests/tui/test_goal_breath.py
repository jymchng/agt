"""BG-26: the active goal's mark breathes toward black, and stops when told.

``requirements.md`` BG-26: "While active the colour breathes toward black (20
frames over 4 s, at most 18 %; reduced motion coarser; static without motion or
true colour)." The fade is a *brightness* change, so it cannot be a palette
token — the footer is handed a colour computed for the step it is on.

The app owns the clock and passes the quantised step in ``StatusState``, so the
footer is a pure function of its state: two renders of the same state must give
the same screen, or the diff that decides whether to repaint would see a change
on every single frame.
"""

from __future__ import annotations

import pytest

from agt.config.models import Motion
from agt.tui import motion
from agt.tui.statusline import (
    GOAL_BREATH_COARSE_FRAMES,
    GOAL_BREATH_DEPTH,
    GOAL_BREATH_FRAMES,
    GOAL_BREATH_SECONDS,
    StatusLine,
    StatusState,
    goal_breath,
    goal_breath_step,
)
from agt.tui.theme import blend_toward_black, current_theme, palette, use_theme


@pytest.fixture(autouse=True)
def _clean_process_state():
    """The app and the theme are process-wide; put both back after each test."""
    before = motion.motion_level()
    theme = current_theme()
    motion.set_motion(Motion.FULL)
    yield
    motion.set_motion(before)
    use_theme(theme)


def _footer(**fields) -> StatusLine:
    return StatusLine(StatusState(**fields))


def _goal_colour(step: int, **fields) -> str:
    state = {"goal_state": "active", "goal_breath": step}
    state.update(fields)
    token = next(t for text, t, _j in _footer(**state).segments() if "/goal" in text)
    return token


# ── the maths ────────────────────────────────────────────────────────────────


def test_the_breath_is_a_full_triangular_wave() -> None:
    """Full at both ends of the cycle, dimmest in the middle, and symmetric."""
    shades = [goal_breath(step) for step in range(GOAL_BREATH_FRAMES)]
    midpoint = GOAL_BREATH_FRAMES // 2
    assert shades[0] == pytest.approx(1.0)
    assert shades[midpoint] == pytest.approx(1.0 - GOAL_BREATH_DEPTH)
    assert shades[:midpoint] == sorted(shades[:midpoint], reverse=True), "it dims going in"
    assert shades[midpoint:] == sorted(shades[midpoint:]), "and brightens coming out"
    for offset in range(1, midpoint):
        assert shades[midpoint - offset] == pytest.approx(shades[midpoint + offset])


def test_the_breath_never_takes_more_than_eighteen_percent() -> None:
    """BG-26's ceiling: a mark faded further would read as a missing goal."""
    shades = [goal_breath(step) for step in range(GOAL_BREATH_FRAMES)]
    assert min(shades) >= 1.0 - GOAL_BREATH_DEPTH - 1e-9
    assert max(shades) <= 1.0


def test_the_cycle_repeats_and_has_no_seam_when_it_wraps() -> None:
    """Step 0 and one whole cycle later are the same shade."""
    for step in (0, 3, 10, GOAL_BREATH_FRAMES - 1):
        assert goal_breath(step) == pytest.approx(goal_breath(step + GOAL_BREATH_FRAMES))


def test_the_mark_changes_exactly_the_frames_it_is_given() -> None:
    """The phase is quantised, not the shade, so the tick rate cannot change it."""
    steps = {goal_breath_step(t / 40, frames=GOAL_BREATH_FRAMES) for t in range(160)}
    assert steps == set(range(GOAL_BREATH_FRAMES))


def test_the_cycle_is_four_seconds_whatever_the_tick_rate() -> None:
    """Measured in seconds: the app's tick was 0.2 s once and is 0.12 s now."""
    assert GOAL_BREATH_SECONDS == 4.0
    assert goal_breath_step(GOAL_BREATH_SECONDS + 0.01) == goal_breath_step(0.01)
    assert goal_breath_step(GOAL_BREATH_SECONDS / 2) == GOAL_BREATH_FRAMES // 2


def test_reduced_motion_uses_fewer_steps() -> None:
    """Coarser, not frozen: the mark still says the goal is live."""
    assert GOAL_BREATH_COARSE_FRAMES < GOAL_BREATH_FRAMES
    steps = {goal_breath_step(t / 40, frames=GOAL_BREATH_COARSE_FRAMES) for t in range(160)}
    assert len(steps) == GOAL_BREATH_COARSE_FRAMES


def test_a_zero_or_negative_frame_count_is_not_a_division_by_zero() -> None:
    assert goal_breath_step(1.0, frames=0) == 0
    assert goal_breath(3, frames=0) == 1.0
    assert goal_breath(3, frames=1) == 1.0


# ── the colour ───────────────────────────────────────────────────────────────


def test_the_blend_scales_the_palette_colour_toward_black() -> None:
    agent = palette().agent
    assert blend_toward_black("agent", 1.0) == agent
    dim = blend_toward_black("agent", 0.82)
    assert dim != agent
    assert dim.startswith("#") and len(dim) == 7


def test_the_blend_leaves_a_colour_it_cannot_scale_alone() -> None:
    """``NO_COLOR`` and a named ANSI colour have no RGB of their own."""
    from agt.tui.theme import BUILTIN_THEMES

    before = current_theme()
    try:
        use_theme(BUILTIN_THEMES["no-color"])
        # ``none`` is not a colour, so there is nothing to dim: the token comes
        # back untouched and draws as no colour at all.
        assert blend_toward_black("agent", 0.5) == "agent"
    finally:
        use_theme(before)
    # A named ANSI colour's triplet is ``None``: its value is the terminal's.
    assert blend_toward_black("magenta", 0.5) == "magenta"


def test_a_colour_that_is_not_a_token_is_drawn_as_it_stands() -> None:
    """The footer passes a computed ``#rrggbb`` where it would pass a token."""
    token = _goal_colour(10)
    assert token.startswith("#")
    line = _footer(goal_state="active", goal_breath=10)
    assert line.render(120).plain, "a computed colour must still draw"
    assert token.lower() != palette().agent.lower()


def test_a_mistyped_token_is_still_an_error() -> None:
    """A colour passed through must not make a typo silently become nothing."""
    from agt.tui.theme import style

    with pytest.raises(KeyError):
        style("no_such_token")


# ── what the footer draws ────────────────────────────────────────────────────


def test_the_goal_dims_at_the_middle_of_the_breath() -> None:
    """Full brightness is the plain token; the middle of the cycle is dimmer."""
    full = _goal_colour(0)
    dim = _goal_colour(GOAL_BREATH_FRAMES // 2)
    assert full == "agent", "the brightest step is the token, not a blend of it"
    assert dim != full
    assert dim.lower() == blend_toward_black("agent", 1.0 - GOAL_BREATH_DEPTH).lower()


def test_no_breath_step_draws_the_static_permission_colour() -> None:
    """``-1`` is the app saying "do not breathe" — paused, off, no true colour."""
    assert _goal_colour(-1) == "agent"


def test_a_paused_goal_never_breathes() -> None:
    """BG-26: "A paused goal shows the static ``◎ /goal paused``."""
    token = _goal_colour(GOAL_BREATH_FRAMES // 2, goal_state="paused")
    assert token == "agent"


def test_off_motion_draws_the_static_mark() -> None:
    """Equivalent to ``-1``: with the clock stopped there is no step to draw."""
    motion.set_motion(Motion.OFF)
    assert _goal_colour(-1) == "agent"


def test_reduced_motion_breathes_coarsely() -> None:
    """Fewer shades, still a breath: the coarse frames are the ones used."""
    motion.set_motion(Motion.REDUCED)
    shades = {
        _goal_colour(step) for step in range(GOAL_BREATH_FRAMES)
    }
    # Only the coarse steps are distinct colours; the rest repeat.
    assert 2 <= len(shades) <= GOAL_BREATH_COARSE_FRAMES + 1


def test_rendering_the_same_state_twice_gives_the_same_screen() -> None:
    """The footer must not read the clock: a repaint would never settle."""
    line = _footer(goal_state="active", goal_breath=7, goal_since=1.0)
    assert line.render(120).plain == line.render(120).plain
    assert line.segments() == line.segments()


# ── against the app's clock ──────────────────────────────────────────────────


async def test_the_app_breaths_only_when_a_goal_is_active(tui_app, monkeypatch) -> None:
    """The app's own truecolour probe says no in a test harness, so it is forced."""
    app, _pilot = tui_app
    monkeypatch.setattr(type(app), "truecolor", lambda self: True)
    app.session_goal = {}
    assert app._goal_breath_step() == -1
    app.session_goal = {"state": "paused", "created_at": "2026-12-06T00:00:00Z"}
    assert app._goal_breath_step() == -1
    app.session_goal = {"state": "active", "created_at": "2026-12-06T00:00:00Z"}
    assert app._goal_breath_step() >= 0


async def test_the_app_does_not_breathe_without_a_start_time(tui_app, monkeypatch) -> None:
    """A breath with no phase would be an invention (BG-26's own rule)."""
    app, _pilot = tui_app
    monkeypatch.setattr(type(app), "truecolor", lambda self: True)
    app.session_goal = {"state": "active"}
    assert app._goal_breath_step() == -1


async def test_the_app_does_not_breathe_without_true_colour(tui_app, monkeypatch) -> None:
    app, _pilot = tui_app
    monkeypatch.setattr(type(app), "truecolor", lambda self: False)
    app.session_goal = {"state": "active", "created_at": "2026-12-06T00:00:00Z"}
    assert app._goal_breath_step() == -1


async def test_the_app_does_not_breathe_at_off_motion(tui_app, monkeypatch) -> None:
    app, _pilot = tui_app
    monkeypatch.setattr(type(app), "truecolor", lambda self: True)
    app.session_goal = {"state": "active", "created_at": "2026-12-06T00:00:00Z"}
    motion.set_motion(Motion.OFF)
    assert app._goal_breath_step() == -1


async def test_the_app_does_not_breathe_while_the_window_is_blurred(tui_app, monkeypatch) -> None:
    app, _pilot = tui_app
    monkeypatch.setattr(type(app), "truecolor", lambda self: True)
    app.session_goal = {"state": "active", "created_at": "2026-12-06T00:00:00Z"}
    app.animations_stopped = True
    assert app._goal_breath_step() == -1


async def test_the_tick_repaints_once_per_breath_step(tui_app, monkeypatch) -> None:
    """Twelve ticks a second must not be twelve repaints: BG-26 is 5 per second."""
    app, _pilot = tui_app
    monkeypatch.setattr(type(app), "truecolor", lambda self: True)
    app.session_goal = {"state": "active", "created_at": "2026-12-06T00:00:00Z"}
    app._goal_breath_painted = -1
    app._goal_painted_at = 1e18  # the counter is not due; only the breath is
    step = app._goal_breath_step()
    app._tick()
    assert app._goal_breath_painted == step
    # The same instant again: the step has not changed, so nothing is repainted.
    repainted: list[bool] = []
    monkeypatch.setattr(app, "_redraw_status", lambda: repainted.append(True))
    app._tick()
    assert not repainted, "a still shade must not repaint"


async def test_the_state_the_footer_draws_carries_the_step(tui_app, monkeypatch) -> None:
    app, _pilot = tui_app
    monkeypatch.setattr(type(app), "truecolor", lambda self: True)
    app.session_goal = {"state": "active", "created_at": "2026-12-06T00:00:00Z"}
    assert app._status().goal_breath == app._goal_breath_step()


async def test_the_app_probes_true_colour_from_textuals_console(tui_app) -> None:
    """Textual has agreed a colour system with the real stream; ``TERM`` can lie."""
    app, _pilot = tui_app
    assert app.truecolor() is (str(app.console.color_system).casefold() == "truecolor")
