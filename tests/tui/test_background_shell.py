"""BG-01, TUI half: the three background strings and where they appear.

Claude Code tells the user about a backgrounded shell in exactly three places,
with exactly three pieces of text (T-BG-01):

* the tool result row — ``⎿ Running in the background (↓ to manage)``;
* the footer pill — ``1 shell · ↓ to manage``;
* the turn summary's tail — ``· 1 shell still running``.

Every string is built by :mod:`agt.tui.background_shell`, which is pure (no
Textual import) and is the only producer: the tests here assert the exact
wording, the singular/plural forms, the **absence** case (nothing running means
nothing drawn — never ``0 shells``), the daemon-owned counts, and the
sanitiser (TERM-25). The footer tests at the bottom are the same strings as the
user reads them, in the row the footer really renders.
"""

from __future__ import annotations

import pytest

from agt.tui.background_shell import (
    BACKGROUND_WORDS,
    background_row,
    background_text,
    counts_from_status,
    focused_pill,
    footer_pill,
    footer_pill_from_status,
    manage_hint,
    summary_fragment,
    summary_suffix,
)
from agt.tui.live_tail import LiveTails
from agt.tui.statusline import StatusLine, StatusState
from agt.tui.theme import glyphs

G = glyphs()


# ── the tool result row ─────────────────────────────────────────────────────


def test_the_tool_result_row_is_claude_code_s_line() -> None:
    """The row the transcript draws under the tool call, verbatim.

    ``⎿`` is the theme's elbow and the text after it is the daemon's, so the
    whole line is asserted as a string: a paraphrase ("ran in background") would
    look plausible and be wrong.
    """
    assert background_row() == "\u23bf Running in the background (\u2193 to manage)"
    assert background_row() == f"{G.elbow} {BACKGROUND_WORDS} ({G.down} to manage)"


def test_the_tool_result_text_carries_no_marker_of_its_own() -> None:
    """The transcript prefixes the elbow; a second one would read ``⎿ ⎿``."""
    text = background_text()
    assert text == "Running in the background (\u2193 to manage)"
    assert G.elbow not in text
    assert text.startswith(BACKGROUND_WORDS)


def test_the_manage_hint_uses_the_theme_s_arrow() -> None:
    assert manage_hint() == f"{G.down} to manage"


# ── the footer pill ─────────────────────────────────────────────────────────


def test_one_shell_gives_the_capture_s_pill() -> None:
    assert footer_pill(1) == "1 shell \u00b7 \u2193 to manage"


def test_the_pill_pluralises_and_names_both_kinds() -> None:
    assert footer_pill(3) == "3 shells \u00b7 \u2193 to manage"
    # Claude Code: ``3 shells, 1 monitor`` — kinds are named when known.
    assert footer_pill(3, 1) == "3 shells, 1 monitor \u00b7 \u2193 to manage"
    assert footer_pill(0, 1) == "1 monitor \u00b7 \u2193 to manage"


@pytest.mark.parametrize("shells,monitors", [(0, 0), (None, 0), (0, None), (None, None)])
def test_nothing_running_draws_no_pill_at_all(shells, monitors) -> None:
    """Absence, not zero: ``0 shells`` is a claim the footer must never make."""
    assert footer_pill(shells, monitors) == ""
    assert "0" not in footer_pill(shells, monitors)


# ── the counts come from the daemon ─────────────────────────────────────────


def test_the_counts_are_read_from_the_daemon_status_block() -> None:
    status = {"background": {"shells": 1, "monitors": 2}, "running": True}
    assert counts_from_status(status) == (1, 2)
    assert footer_pill_from_status(status) == "1 shell, 2 monitors \u00b7 \u2193 to manage"


def test_a_status_without_a_background_block_says_nothing() -> None:
    """An older daemon (or a client that has not polled) draws no pill.

    This is the "no fabricated state" rule: a missing count is not zero.
    """
    assert counts_from_status(None) is None
    assert counts_from_status({}) is None
    assert counts_from_status({"background": None}) is None
    assert counts_from_status({"background": {}}) is None
    assert footer_pill_from_status({}) == ""
    assert footer_pill_from_status({"uptime_seconds": 3}) == ""


def test_a_malformed_count_is_ignored_rather_than_guessed() -> None:
    assert counts_from_status({"background": {"shells": "many"}}) is None
    # A partial block still counts what it has: the daemon did answer.
    assert counts_from_status({"background": {"shells": 2}}) == (2, 0)


# ── the turn summary ────────────────────────────────────────────────────────


def test_the_turn_summary_fragment_is_claude_code_s_tail() -> None:
    assert summary_fragment(1) == "1 shell still running"
    assert summary_fragment(2) == "2 shells still running"
    assert summary_fragment(0, 1) == "1 monitor still running"
    assert summary_fragment(1, 2) == "1 shell still running, 2 monitors still running"


def test_the_summary_suffix_carries_the_separator() -> None:
    """``· 1 shell still running`` — the transcript joins segments with `` · ``."""
    assert summary_suffix(1) == "\u00b7 1 shell still running"


@pytest.mark.parametrize("shells,monitors", [(0, 0), (None, 0), (None, None)])
def test_a_finished_session_has_no_summary_tail(shells, monitors) -> None:
    assert summary_fragment(shells, monitors) == ""
    assert summary_suffix(shells, monitors) == ""


def test_the_transcript_builds_the_same_closing_line() -> None:
    """End to end: ``✻ Worked for 10s · done 12:58 PM · 1 shell still running``.

    ``agt.tui.transcript.turn_summary`` already knows how to say this; the
    assertion is that the words match the fragment this module produces, so the
    two cannot drift apart.
    """
    from agt.tui.transcript import turn_summary, turn_verb

    row = turn_summary(seconds=10, done_at="12:58 PM", shells_running=1).plain
    # The verb is per-turn (``Worked``, ``Baked`` …); the shape is the contract.
    assert row == f"\u273b {turn_verb(10)} for 10s \u00b7 done 12:58 PM \u00b7 1 shell still running"
    assert summary_fragment(1) in row


# ── the sanitiser ───────────────────────────────────────────────────────────


def test_every_string_goes_through_the_sanitiser() -> None:
    """A daemon-sourced string reaches the screen clean (TERM-25).

    The counts are integers today, but the module is the one row that must not
    forget the rule if it ever carries a command description: an ESC sequence
    would otherwise reach the terminal through the footer.
    """
    from agt.tui.sanitize import sanitize

    # Every builder's output is already sanitised, i.e. it is a fixed point of
    # the sanitiser: a second pass (the transcript does one at render time)
    # changes nothing, and no escape or raw control byte survives in any of them.
    for text in (background_row(), background_text(), footer_pill(1, 1), summary_suffix(1, 1)):
        assert text == sanitize(text)
        assert "\x1b" not in text and "\x07" not in text
    # The same rule as it would apply to a daemon-supplied string: a bell
    # becomes visible caret notation rather than a silent beep, and an OSC
    # sequence (which could retitle the tab) disappears entirely.
    assert sanitize("\x07bell") == "^Gbell"
    assert sanitize("\x1b]0;pwned\x07") == ""


def test_the_transcript_draws_the_row_under_the_tool_call() -> None:
    """Where the user actually sees it: as the tool result's ``⎿`` row.

    ``agt.tui.transcript.tool_row`` prefixes a result's first line with the
    theme's elbow, which is why the daemon's result text carries no marker of its
    own and the row is the *first* line of the tool result: the TUI draws
    ``output_lines[:4]``, and the completion event's preview is built from the
    head of the result.
    """
    from agt.tui.transcript import tool_row
    from agt.turns.tools import BACKGROUND_ROW

    rows = tool_row("Bash", "npm run dev", ok=True, width=100, output=BACKGROUND_ROW)
    # Claude Code's grammar: the command is bracketed (REND-06).
    assert rows[0].plain == "\u25cf Bash(npm run dev)"
    # The row hangs two columns in with one space after the elbow (capture 16).
    assert rows[1].plain == f"  \u23bf {BACKGROUND_WORDS} (\u2193 to manage)"


def test_the_daemon_row_and_the_tui_row_agree() -> None:
    """One wording, two processes: the daemon's result line is the TUI row.

    The daemon cannot import the TUI (separate process, separate dependencies), so
    the two copies of the sentence are pinned to each other here. If one is edited
    without the other, this fails.
    """
    from agt.turns.tools import BACKGROUND_ROW

    assert background_text() == BACKGROUND_ROW


# ── the footer row, as the user reads it ────────────────────────────────────


def footer(**fields) -> str:
    return StatusLine(StatusState(**fields)).render(110).plain


def test_the_footer_draws_the_pill_while_a_shell_runs() -> None:
    row = footer(mode="default", shells=1)
    assert "1 shell" in row
    assert "\u2193 to manage" in row
    # The capture's order: the mode, then the count, then the hint.
    assert row.index("manual mode on") < row.index("1 shell") < row.index("\u2193 to manage")


def test_the_footer_has_no_pill_when_nothing_is_running() -> None:
    row = footer(mode="default")
    assert "shell" not in row
    assert "\u2193 to manage" not in row
    assert row.strip().endswith("? for shortcuts")


def test_the_footer_counts_both_kinds() -> None:
    row = footer(mode="acceptEdits", shells=3, monitors=1)
    assert "3 shells, 1 monitor" in row
    assert "\u2193 to manage" in row


@pytest.mark.parametrize("width", [12, 20, 28, 34, 40, 60, 80, 120])
def test_the_pill_never_overflows_and_gives_up_the_hint_first(width: int) -> None:
    row = StatusLine(StatusState(mode="acceptEdits", shells=2, monitors=1)).render(width)
    assert row.cell_len <= width
    # The count outranks the hint: the hint is dropped first. Both go only when
    # the mode pill and the count cannot share the row at all.
    if width >= 60:
        assert "shell" in row.plain
        assert "\u2193 to manage" in row.plain


# ── no live tail for a backgrounded call ───────────────────────────────────


def _envelope(event_type: str, **payload) -> dict:
    return {"event_type": event_type, "session_id": "s1", "payload": payload}


def test_a_backgrounded_call_opens_no_live_tail() -> None:
    """A ``run_in_background`` start must not open a tail (BG-01).

    The call returns at once, so a live window would sit there claiming a tool is
    still blocking the turn, and it would never be closed by a completion event
    in the ordinary case. The ``⎿ Running in the background`` result row is what
    the user manages the command from instead.
    """
    tails = LiveTails()
    opened = tails.absorb(
        _envelope(
            "tool.execution.started",
            execution_id="ex_bg",
            tool="Bash",
            args={"command": "npm run dev", "run_in_background": True},
        )
    )
    assert opened is False
    assert tails.render(80, indent=2) == []


def test_a_foreground_call_still_opens_its_tail() -> None:
    """The REND-10 behaviour is untouched for an ordinary call."""
    tails = LiveTails()
    assert tails.absorb(
        _envelope(
            "tool.execution.started",
            execution_id="ex_fg",
            tool="Bash",
            args={"command": "make test", "timeout": 600},
        )
    ) is True
    assert tails.render(80, indent=2)


# ── the focused pill (KEY-08) ───────────────────────────────────────────────


def test_the_pill_names_the_arrow_until_it_is_focused() -> None:
    assert footer_pill(1, 0) == "1 shell · ↓ to manage"


def test_a_focused_pill_names_the_key_that_acts_now() -> None:
    """Focus moves the next move from "get here" to "do something".

    Repeating ``↓ to manage`` after Down had been pressed would tell the reader
    to press the key they had just pressed (``claude-code-monitor.md`` U2).
    """
    assert focused_pill(1, 0) == "1 shell · enter to view tasks"


def test_the_counts_do_not_change_when_the_pill_gains_focus() -> None:
    """Only the last segment changes: the numbers are the daemon's, not focus's."""
    assert focused_pill(3, 1) == "3 shells, 1 monitor · enter to view tasks"


def test_a_focused_pill_still_pluralises_its_kinds() -> None:
    assert focused_pill(2, 2) == "2 shells, 2 monitors · enter to view tasks"


def test_nothing_running_means_nothing_to_focus() -> None:
    """An empty pill, not ``0 shells · enter to view tasks``."""
    assert focused_pill(0, 0) == ""
    assert focused_pill(None, None) == ""


def test_a_monitor_alone_still_gets_a_focused_pill() -> None:
    assert focused_pill(0, 1) == "1 monitor · enter to view tasks"


def test_the_footer_hint_follows_the_pill_focus() -> None:
    """Down focuses the pill; the hint then names the key that acts, not the arrow.

    This is KEY-08's second half: the vocabulary existed and nothing selected
    it, so a focused footer still said ``↓ to manage`` and told the reader to
    press the key they had just pressed.
    """
    from agt.tui.statusline import StatusLine, StatusState

    unfocused = StatusLine(StatusState(shells=1)).segments()
    assert ("↓ to manage", "subtle", "sep") in unfocused
    focused = StatusLine(StatusState(shells=1, pill_focused=True)).segments()
    assert ("enter to view tasks", "subtle", "sep") in focused
    assert ("↓ to manage", "subtle", "sep") not in focused


def test_a_focused_pill_with_nothing_running_draws_no_hint() -> None:
    """There is nothing to focus, so the hint must not claim there is."""
    from agt.tui.statusline import StatusLine, StatusState

    assert StatusLine(StatusState(pill_focused=True))._manage_hint() == ""
