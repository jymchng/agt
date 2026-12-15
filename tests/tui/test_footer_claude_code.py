"""The footer, in Claude Code's shape: a mode pill, joined hints, a status.

Every string asserted here comes from an observed Claude Code capture under
``claude-code-parity/docs/cc-parity/captures/`` — the footer *is* the mode line,
segments are joined with `` · `` and dropped from the right, and the shortcut
hint appears only while nothing is running.
"""

from __future__ import annotations

import pytest

from agt.tui.statusline import (
    CYCLE_HINT,
    INTERRUPT_HINT,
    SHORTCUTS_HINT,
    StatusLine,
    StatusState,
    mode_segment,
    status_sentence,
)


def footer(**fields) -> str:
    """The footer row at 110 columns, for the given state fields."""
    state = StatusState(**fields)
    return StatusLine(state).render(110).plain


def test_every_mode_has_claude_code_s_pill() -> None:
    assert mode_segment("default") == ("\u23f8 manual mode on", "muted")
    assert mode_segment("auto") == ("\u23f5\u23f5 auto mode on", "agent")
    assert mode_segment("acceptEdits") == ("\u23f5\u23f5 accept edits on", "agent")
    assert mode_segment("plan") == ("\u23f8 plan mode on", "info")
    assert mode_segment("bypassPermissions") == ("\u23f5\u23f5 bypass permissions on", "danger")
    # An unknown or absent mode shows no pill at all rather than a guess.
    assert mode_segment("")[0] == ""
    assert mode_segment("nonsense")[0] == ""


def test_auto_mode_draws_the_capture_s_footer() -> None:
    """The measured capture, character for character.

    ``19-live-agt-session-message-lines.txt`` reads
    ``⏵⏵ auto mode on (shift+tab to cycle)``. agt is in auto exactly like
    Claude Code is (the pill), and out of it in every other respect — see
    ``docs/differences-from-cc.md``: no classifier runs.
    """
    row = "".join(part.plain for part in StatusLine(StatusState(state="idle", mode="auto")).render(80))
    assert row.startswith("  \u23f5\u23f5 auto mode on (shift+tab to cycle)")


def test_the_idle_footer_is_the_mode_line_plus_the_shortcut_hint() -> None:
    row = footer(mode="acceptEdits")
    assert row.startswith("  \u23f5\u23f5 accept edits on")
    assert CYCLE_HINT in row
    assert SHORTCUTS_HINT in row
    assert row.strip().endswith(SHORTCUTS_HINT)


def test_a_running_turn_offers_the_stop_key_instead_of_the_shortcut_hint() -> None:
    row = footer(state="working", mode="acceptEdits")
    assert INTERRUPT_HINT in row
    # Claude Code drops `? for shortcuts` while a turn runs.
    assert SHORTCUTS_HINT not in row


def test_manual_mode_matches_the_capture() -> None:
    """``  ⏸ manual mode on · ? for shortcuts`` — the whole idle row.

    Manual mode carries no ``(shift+tab to cycle)``: every Claude Code capture
    of ``⏸ manual mode on`` shows the pill bare (``08-tool-group-running.txt``,
    ``40-resize-80x24.txt``).
    """
    assert footer(mode="default").rstrip() == "  \u23f8 manual mode on \u00b7 ? for shortcuts"


def test_the_cycle_hint_hugs_the_pill_instead_of_being_its_own_segment() -> None:
    """``⏵⏵ accept edits on (shift+tab to cycle) · ? for shortcuts``."""
    row = footer(mode="acceptEdits")
    assert row.rstrip() == (
        "  \u23f5\u23f5 accept edits on (shift+tab to cycle) \u00b7 ? for shortcuts"
    )


def test_the_right_side_shows_the_model_without_context_percentage() -> None:
    row = footer(mode="plan", model="claude-opus-4-8", context_tokens=24_000, context_window=200_000)
    assert "ctx" not in row
    assert "opus-4.8" in row


def test_the_right_side_is_omitted_when_the_runtime_reports_nothing() -> None:
    """No fabricated status (ARCH-04): an unreported model is left out."""
    row = footer(mode="plan")
    assert "ctx" not in row
    assert row.rstrip().endswith(SHORTCUTS_HINT)


def test_the_right_side_needs_two_columns_of_gap_or_it_is_dropped() -> None:
    state = StatusState(mode="acceptEdits", model="gpt-6-luna")
    wide = StatusLine(state).render(110).plain
    assert wide.rstrip().endswith("gpt-6-luna")
    # The pill is 21 cells and the model 11: at 30 columns there is no room for
    # both plus the two-column gap the reference keeps.
    narrow = StatusLine(state).render(30).plain
    assert "gpt-6-luna" not in narrow
    assert "accept edits" in narrow


def test_background_tasks_and_agents_get_their_pills() -> None:
    row = footer(mode="acceptEdits", shells=1, monitors=2, agents=3)
    assert "1 shell" in row
    assert "2 monitors" in row
    assert "\u2190 3 agents" in row


def test_one_agent_is_singular_and_zero_hides_the_pill() -> None:
    assert "\u2190 1 agent" in footer(mode="plan", agents=1)
    assert "agents" not in footer(mode="plan", agents=0)


def test_a_flash_line_replaces_the_shortcut_hint() -> None:
    """``? for shortcuts draft stashed``: Claude Code swaps in the transient word."""
    row = footer(mode="plan", flash="draft stashed")
    assert "draft stashed" in row
    assert SHORTCUTS_HINT not in row


def test_the_detailed_transcript_notice_names_its_toggle() -> None:
    row = footer(mode="plan", transcript=True)
    assert "Showing detailed transcript" in row
    assert "ctrl+o to toggle" in row
    assert SHORTCUTS_HINT not in row


@pytest.mark.parametrize("width", [1, 4, 8, 12, 20, 28, 34, 40, 60, 80, 120])
def test_the_footer_never_overflows_its_width(width: int) -> None:
    state = StatusState(
        mode="acceptEdits",
        state="working",
        model="gpt-6-luna",
        shells=2,
        monitors=1,
        agents=4,
        context_tokens=15_900,
        context_window=200_000,
    )
    row = StatusLine(state).render(width)
    assert row.cell_len <= width


def test_the_mode_pill_survives_a_narrow_row() -> None:
    """The mode is the one segment Claude Code never drops, and the
    parenthetical is the first thing it sheds."""
    row = StatusLine(StatusState(mode="acceptEdits")).render(40).plain
    assert "accept edits" in row
    assert CYCLE_HINT not in row


def test_the_screen_reader_sentence_names_the_mode_and_the_context() -> None:
    sentence = status_sentence(
        StatusState(mode="plan", model="gpt-6-luna", context_tokens=15_900, context_window=200_000)
    )
    assert sentence.startswith("Idle.")
    assert "plan mode on" in sentence
    assert "gpt-6-luna" in sentence
    assert "Context 8 percent" in sentence


def test_the_version_row_is_right_aligned_and_optional() -> None:
    """The helper still works; the *frame* no longer calls it (next test)."""
    assert StatusLine(StatusState(version="0.1.0")).render_version(20).plain == " " * 15 + "0.1.0"
    assert StatusLine(StatusState()).render_version(20).plain == ""


async def test_the_footer_draws_no_build_number() -> None:
    """The owner asked for the ``0.1.0`` gone from the frame.

    Asserted on the mounted widget's content, not on the helper: the row is
    reserved (so nothing moves) but must be blank, and a bar that still painted
    the version would pass a helper-only test.
    """
    from textual.app import App, ComposeResult
    from textual.widgets import Static

    from agt.tui.components.status_bar import StatusBar

    class _Harness(App):
        def compose(self) -> ComposeResult:
            yield StatusBar(StatusState(version="0.1.0", model="gpt-6-luna"))

    app = _Harness()
    async with app.run_test(size=(100, 12)) as pilot:
        await pilot.pause()
        bar = app.query_one(StatusBar)
        reserved = bar.query_one("#status-version", Static)
        content = getattr(reserved, "_Static__content", "")
        painted = content.plain if hasattr(content, "plain") else str(content)
        assert painted.strip() == "", f"the footer drew a build number: {painted!r}"
        assert bar.size.height == 2, "the reserved row must stay, or the layout moves"
