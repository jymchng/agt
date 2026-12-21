"""``✻ Working… (26s · ↓ 460 tokens)`` and the tip under it (REND-05).

While a turn runs, Claude Code draws a live row at the foot of the transcript
with the elapsed time and the tokens written so far, and — on a turn that has
been running a while — one rotating hint beneath it
(``captures/tui/20-bash-long-running.txt``)::

    ✻ Flibbertigibbeting… (26s · ↓ 460 tokens)
      ⎿  Tip: Use /permissions to pre-approve and pre-deny bash, edit, and MCP tools

The anatomy is a pure function (:mod:`agt.tui.running`), so it is asserted
directly; the *wiring* — that the line appears when a turn starts, ticks, counts
what streams, and disappears when the turn closes — is asserted on the mounted
page, because a renderer nobody calls is exactly the bug this feature invites
(the first live check of it caught ``✻ Working…0s)``: a lost paren from an
f-string prefix that no helper test would have noticed).
"""

from __future__ import annotations

import time

from rich.text import Text
from textual.containers import Vertical

from agt.tui.running import (
    RUNNING_MARKS,
    RUNNING_TIPS,
    TIP_SECONDS,
    TIPS,
    running_line,
    running_row,
    tip_for,
    tip_row,
)
from agt.tui.theme import glyphs

# ── the line ─────────────────────────────────────────────────────────────────


def test_the_line_is_the_mark_a_verb_and_the_elapsed_time() -> None:
    plain = running_line(26, verb="Flibbertigibbeting", tokens_out=460, frame=2).plain
    assert plain.startswith(f"{glyphs().flower} Flibbertigibbeting")
    assert "(26s" in plain
    assert "460 tokens" in plain


def test_the_whole_line_reads_as_the_reference_draws_it() -> None:
    """The exact shape, parens and separators included.

    A paren lost to an f-string prefix (``✻ Working…0s)``) is not a subtle
    difference to a reader — it looked like a broken frame in tmux — so the row
    is compared whole rather than by substring. Frame 2 is ``✻``, the mark the
    reference shows most often.
    """
    g = glyphs()
    plain = running_line(26, verb="Flibbertigibbeting", tokens_out=460, frame=2).plain
    assert plain == f"{g.flower} Flibbertigibbeting… (26s {g.sep} {g.down} 460 tokens)"


def test_minutes_and_seconds_are_both_shown() -> None:
    """``5m 13s``, the form the owner quoted, never ``5m``."""
    assert "(5m 13s" in running_line(313, verb="Boondoggling").plain


def test_a_turn_past_an_hour_still_tells_the_truth() -> None:
    assert "(62m 5s" in running_line(3725, verb="Working").plain


def test_no_token_count_is_omitted_rather_than_drawn_as_zero() -> None:
    """A zero is a claim the model has written nothing; unknown is not zero."""
    plain = running_line(5, verb="Working", tokens_out=0).plain
    assert "tokens" not in plain
    assert glyphs().down not in plain
    assert "(5s)" in plain


def test_the_first_two_seconds_draw_no_parenthetical_at_all() -> None:
    """``✻ Mustering…``, not ``✻ Mustering… (0s)`` and not ``(1s)``.

    Claude Code adds the counters at the two-second mark: the live 2026-12-07
    capture (100x32) read ``· Ionizing…`` at 2.51 s and ``· Ionizing… (3s · ↓ 1
    tokens)`` at 3.91 s, with no parentheses in the 0.5-2.5 s frames. Drawing
    ``(0s)`` said a turn that had just begun had been sitting there.
    """
    for seconds in (0.0, 0.4, 1.0, 1.9):
        plain = running_line(seconds, verb="Ionizing", frame=0).plain
        assert "(" not in plain, plain
        assert plain.endswith("Ionizing…"), plain
    assert running_line(2.0, verb="Ionizing", frame=0).plain.endswith("(2s)")


def test_the_state_is_withheld_with_the_counters_rather_than_shown_alone() -> None:
    """``(thinking)`` with no elapsed time was never a Claude Code shape."""
    assert "thinking" not in running_line(1.0, tokens_out=4, state="thinking").plain
    assert "thinking" in running_line(2.5, tokens_out=4, state="thinking").plain


def test_a_token_count_is_compacted_the_way_the_reference_writes_it() -> None:
    assert "↓ 460 tokens" in running_line(26, tokens_out=460).plain
    assert "↓ 5.6k tokens" in running_line(313, tokens_out=5600).plain
    assert "↓ 1.2M tokens" in running_line(600, tokens_out=1_200_000).plain


def test_a_whole_thousand_does_not_keep_a_dot_zero() -> None:
    """``5k``, not ``5.0k``: a dropped tenth is not a different number."""
    assert "5k tokens" in running_line(30, tokens_out=5000).plain


def test_the_line_is_one_row_even_at_a_short_width() -> None:
    """The popup above it must not be pushed off by a wrapping live line."""
    row = running_line(60, verb="Flibbertigibbeting", tokens_out=123456)
    assert "\n" not in row.plain


# ── the animated mark ────────────────────────────────────────────────────────


def test_the_mark_cycles_the_reference_glyphs() -> None:
    """``✢ ✶ ✻ * · ✽``, in the reference's own order.

    The live 2026-12-07 capture read ``✢ Burrowing…`` and, seconds later,
    ``✽ Burrowing…`` for the same turn, so the glyph moves while the verb does
    not. Three captures of agt 3s apart all read a fixed ``✻``.
    """
    marks = [running_line(5, frame=frame).plain[0] for frame in range(len(RUNNING_MARKS))]
    assert "".join(marks) == "".join(RUNNING_MARKS)
    assert marks[0] != marks[1]


def test_the_mark_wraps_rather_than_running_out() -> None:
    assert running_line(5, frame=0).plain[0] == running_line(5, frame=len(RUNNING_MARKS)).plain[0]


def test_the_verb_does_not_change_as_the_mark_turns() -> None:
    """A word that changed each frame would read as a malfunction."""
    words = {running_line(5, verb="Burrowing", frame=frame).plain.split("…")[0].split(" ", 1)[1]
             for frame in range(12)}
    assert words == {"Burrowing"}


def test_reduced_motion_freezes_the_mark_on_the_flower(monkeypatch) -> None:
    """A spinner stopped mid-blink reads as a bug; ``✻`` reads as a state."""
    from agt.tui import motion

    monkeypatch.setattr(motion, "still_marks", lambda: True)
    plain = running_line(5, frame=1).plain
    assert plain.startswith(f"{glyphs().flower} ")
    assert plain[0] != RUNNING_MARKS[1]


# ── the third field ──────────────────────────────────────────────────────────


def test_the_state_is_drawn_after_the_counters() -> None:
    """``✢ Burrowing… (39s · ↓ 436 tokens · thought for 7s)``, verbatim."""
    g = glyphs()
    plain = running_line(39, verb="Burrowing", tokens_out=436, frame=0, state="thought for 7s").plain
    assert plain == f"{RUNNING_MARKS[0]} Burrowing… (39s {g.sep} {g.down} 436 tokens {g.sep} thought for 7s)"


def test_no_state_draws_no_placeholder() -> None:
    plain = running_line(5, tokens_out=10).plain
    assert plain.endswith(")")


def test_a_state_is_sanitised_like_every_other_string_from_the_daemon() -> None:
    plain = running_line(5, state="thinking \x1b[31mred\x1b[0m").plain
    assert "\x1b" not in plain


# ── the tip ──────────────────────────────────────────────────────────────────


def test_a_short_turn_gets_no_tip() -> None:
    """A hint that flashes inside a two-second answer reads as a glitch."""
    assert tip_for(0) == ""
    assert tip_for(TIP_SECONDS - 1) == ""


def test_a_long_turn_gets_a_tip_from_the_batch() -> None:
    assert tip_for(TIP_SECONDS) in RUNNING_TIPS


def test_the_tip_rotates_as_the_turn_goes_on() -> None:
    first = tip_for(TIP_SECONDS)
    later = tip_for(TIP_SECONDS + TIPS)
    assert first and later
    assert first != later


def test_the_rotation_wraps_without_falling_off() -> None:
    """An hour-long turn must not run out of tips and blank the row."""
    for seconds in range(TIP_SECONDS, TIP_SECONDS + 20 * TIPS, TIPS):
        assert tip_for(seconds) in RUNNING_TIPS


def test_two_turns_do_not_open_with_the_same_tip() -> None:
    assert tip_for(30, turn_seed="a") != tip_for(30, turn_seed="b") or len(RUNNING_TIPS) == 1


def test_every_tip_names_a_command_this_build_really_serves() -> None:
    """A tip advertising a feature agt does not have is worse than no tip."""
    from agt.tui.commands import ACTIONS

    for tip in RUNNING_TIPS:
        for word in tip.split():
            if word.startswith("/") and len(word) > 1:
                name = word[1:].strip(".,;:()")
                assert name in ACTIONS, f"tip names an unknown command: {word}"


def test_the_tip_row_is_the_elbow_and_the_word_tip() -> None:
    plain = tip_row("Use /permissions to pre-approve tools").plain
    assert plain.startswith(f"  {glyphs().elbow}  Tip: ")
    assert "Use /permissions" in plain


def test_the_tip_is_wrapped_not_cropped() -> None:
    """A tip is a sentence; cutting its end makes it advice with no object."""
    row = tip_row("x" * 300, width=40)
    assert "x" * 300 in row.plain


def test_control_characters_never_reach_the_row() -> None:
    """The tip is static today, but the row is a text surface like any other."""
    assert "\x1b" not in tip_row("bad\x1b[31mred").plain


# ── the block ────────────────────────────────────────────────────────────────


def test_a_short_turn_draws_one_row() -> None:
    assert len(running_row(3, verb="Working")) == 1


def test_a_long_turn_draws_the_line_then_the_tip() -> None:
    rows = running_row(TIP_SECONDS + 1, verb="Brewing", tokens_out=900, turn_seed="s")
    assert len(rows) == 2
    assert isinstance(rows[0], Text) and isinstance(rows[1], Text)
    assert "Brewing" in rows[0].plain
    assert "Tip:" in rows[1].plain


# ── the verb ─────────────────────────────────────────────────────────────────


def test_every_summary_verb_has_a_participle() -> None:
    from agt.tui.transcript import RUNNING_VERBS, TURN_VERBS

    for verb in TURN_VERBS:
        assert verb in RUNNING_VERBS, verb
        assert RUNNING_VERBS[verb].endswith("ing"), verb


def test_an_unknown_verb_is_left_alone_rather_than_mangled() -> None:
    from agt.tui.transcript import running_verb

    assert running_verb("Splorped") == "Splorped"


# ── the wiring, on the mounted page ──────────────────────────────────────────


def _painted(page) -> str:
    """Everything the page shows above the composer.

    The live line moved into its own slot above the input bar (REND-05), so the
    screen is the transcript *plus* that slot: a test that read only
    ``#conversation-text`` would miss the row it is about.
    """
    from textual.widgets import Static

    out = []
    for selector in ("#conversation-text", "#running-line"):
        try:
            content = page.query_one(selector, Static).render()
        except Exception:  # pragma: no cover - a page without the slot
            continue
        out.append(content.plain if hasattr(content, "plain") else str(content))
    return "\n".join(out)


async def _session_page(app, pilot):
    await app.navigator.navigate("session")
    for _ in range(12):
        await pilot.pause()
    return app.screen


async def test_a_running_turn_puts_the_live_line_on_screen(tui_app) -> None:
    """The line is drawn while a turn runs, not only when it closes."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="hi")
    await pilot.pause()
    page._redraw_transcript()
    await pilot.pause()
    painted = _painted(page)
    # Any frame of the reference's cycle is a correct mark; the flower is the
    # glyph the cycle passes through and the one reduced motion freezes on.
    assert any(mark in painted for mark in RUNNING_MARKS)
    assert "Working…" in painted or "…" in painted


async def test_the_live_line_counts_the_tokens_that_stream(tui_app) -> None:
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="hi")
    for _ in range(5):
        page._absorb_stream(
            {
                "event_type": "turn.delta",
                "session_id": page.session_id,
                "payload": {"kind": "text", "text": "one two three"},
            }
        )
    # The counters appear at the two-second mark, so a test that asserted them
    # on a turn started microseconds ago was asserting against a rule Claude
    # Code does not have (live 2026-12-07: ``✻ Mustering…`` first, then
    # ``(2s · ↓ N tokens)``). Wind the clock past the mark instead.
    page._turn_started = time.monotonic() - 3.0
    page._redraw_transcript()
    await pilot.pause()
    assert page._turn_tokens == 15
    assert "15 tokens" in _painted(page)


async def test_the_line_goes_when_the_turn_completes(tui_app) -> None:
    """Two footers over one answer is the failure this prevents."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="hi")
    page._end_turn()
    page._redraw_transcript()
    await pilot.pause()
    assert page._turn_started is None
    assert "Working…" not in _painted(page)


async def test_a_delta_is_how_a_session_entered_mid_turn_learns(tui_app) -> None:
    """``turn.started`` may have happened before this page existed (REND-05)."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    assert page._turn_started is None
    page._absorb_stream(
        {
            "event_type": "turn.delta",
            "session_id": page.session_id,
            "payload": {"kind": "text", "text": "already talking"},
        }
    )
    assert page._turn_started is not None


async def test_thinking_deltas_do_not_inflate_the_token_count(tui_app) -> None:
    """The reference counts reasoning; agt counts the text it actually streams."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="hi")
    page._absorb_stream(
        {
            "event_type": "turn.delta",
            "session_id": page.session_id,
            "payload": {"kind": "thinking", "text": "one two three four"},
        }
    )
    assert page._turn_tokens == 0
    assert page._turn_started is not None, "reasoning still means a turn is running"


async def test_the_verb_is_stable_across_repaints(tui_app) -> None:
    """A verb that changed every frame would read as a malfunction."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="a fixed seed")
    first = page._turn_verb()
    page._redraw_transcript()
    await pilot.pause()
    assert page._turn_verb() == first


async def test_the_toggle_reaches_the_page_from_the_app(tui_app) -> None:
    """The page reads the app's flag, so the config key really lands (REND-13)."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    app.show_turn_duration = False
    page._redraw_transcript()
    await pilot.pause()
    assert page._transcript.show_turn_duration is False


async def test_the_line_sits_above_the_composer_not_in_the_scrollback(tui_app) -> None:
    """The live line is a slot of its own, directly above the input bar.

    Appended to the transcript it scrolled away with the answer, so a turn that
    had printed anything stopped saying it was working and its ``Tip:`` rows
    were never read. The order of the compose tree is the contract: the slot
    comes after the conversation and before the composer.
    """
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    ids = [widget.id for widget in page.query_one("#session-body", Vertical).children]
    # The queued prompts have their own slot above the spinner (COMP-28), so the
    # live line is one below the queue, and both are above the composer.
    assert ids.index("queued-line") == ids.index("conversation") + 1
    assert ids.index("running-line") == ids.index("queued-line") + 1
    assert ids.index("session-composer") > ids.index("running-line")


async def test_an_idle_page_draws_nothing_in_the_slot(tui_app) -> None:
    """Zero height when no turn runs, so the composer does not move."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._end_turn()
    page._paint_running_line(80)
    await pilot.pause()
    assert _slot(page) == ""


async def test_a_running_turn_paints_the_slot_even_with_a_long_answer(tui_app) -> None:
    """The transcript's own rows are irrelevant to the slot: that is the point."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    page._start_turn(seed="hi")
    page._paint_running_line(80)
    await pilot.pause()
    assert any(mark in _slot(page) for mark in RUNNING_MARKS)


def _slot(page) -> str:
    """Only the slot above the composer, so a transcript row cannot satisfy a test."""
    from textual.widgets import Static

    content = page.query_one("#running-line", Static).render()
    return content.plain if hasattr(content, "plain") else str(content)
