"""REND-10: the live tail of a running shell command.

The visual contract is ``claude-code-parity/docs/tui/research-captures``:
``20-bash-long-running.txt`` (tail lines, then ``… +6 lines``) and
``21-queued-input.txt`` (``Running… (9s · timeout 30s)`` and the doubled-key
hint). Every assertion here is on the rendered plain text, because that is what
the user reads.
"""

from __future__ import annotations

import pytest

from agt.tui.live_tail import (
    BACKGROUND_HINT_AFTER,
    BACKGROUND_KEY,
    TAIL_LINES,
    TICK_SECONDS,
    LiveTail,
    LiveTails,
    LiveTailTicker,
    background_hint,
    format_span,
    live_rows,
    running_line,
    summary_line,
)
from agt.tui.theme import glyphs

ELBOW = glyphs().elbow
#: The reference's gutter, read off capture 16: the ``⎿`` sits two columns in
#: with one space after it, and every further output row is indented six (so a
#: two-space ``INDENT`` plus the four the lead row occupies).
INDENT = 2
LEAD = " " * (INDENT + 2) + ELBOW + " "
HANG = " " * (INDENT + 6)


def text_of(rows) -> list[str]:
    return [row.plain for row in rows]


# ── the formatter ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [
        (0, "0s"),
        (8, "8s"),
        (9.9, "9s"),
        (30, "30s"),
        (59, "59s"),
        (60, "1m"),
        (65, "1m5s"),
        (90, "1m30s"),
        (600, "10m"),
        (3_600, "1h"),
        (3_723, "1h2m3s"),
    ],
)
def test_format_span_matches_the_capture_forms(seconds: float, expected: str) -> None:
    """``8s`` / ``1m5s`` / ``10m`` / ``30s``: the two numbers in one shape."""
    assert format_span(seconds) == expected


def test_format_span_never_prints_a_negative_or_a_float() -> None:
    assert format_span(-5) == "0s"
    assert format_span(2.4) == "2s"


def test_format_span_of_an_unknown_timeout_is_empty() -> None:
    """A caller that does not know the timeout omits the segment, not ``None``."""
    assert format_span(None) == ""
    assert format_span("not a number") == ""  # type: ignore[arg-type]


# ── the two lines ────────────────────────────────────────────────────────────


def test_running_line_reproduces_the_capture() -> None:
    """``21-queued-input.txt``: ``⎿  Running… (9s · timeout 30s)``."""
    assert running_line(9, 30) == "Running… (9s · timeout 30s)"


def test_running_line_without_a_known_timeout() -> None:
    assert running_line(9, None) == "Running… (9s)"


def test_summary_line_reproduces_the_capture() -> None:
    """``20-bash-long-running.txt``: ``… +6 lines (ctrl+o to expand)`` is the
    collapsed preview (REND-07); the *live* summary names elapsed and timeout."""
    assert summary_line(6, 8, 600) == "… +6 lines (8s · timeout 10m)"


def test_summary_line_pluralises() -> None:
    assert summary_line(1, 3, 10) == "… +1 line (3s · timeout 10s)"


def test_background_hint_names_one_stroke_by_default() -> None:
    """The hint must name the key that acts: agt binds Ctrl+B once.

    The reference prints the doubled form because tmux's prefix is also Ctrl+B
    (``21-queued-input.txt``); a user who read that as two agt keystrokes was
    pressing a key that needs pressing once.
    """
    assert background_hint() == "(ctrl+b to run in background)"


def test_background_hint_can_still_spell_the_tmux_payment() -> None:
    """Claude Code prints the key twice because tmux's prefix is the same key."""
    assert background_hint(doubled=True) == "(ctrl+b ctrl+b (twice) to run in background)"


def test_background_hint_single_key_outside_tmux() -> None:
    assert background_hint(doubled=False) == "(ctrl+b to run in background)"


def test_background_hint_key_comes_from_the_registry_constant() -> None:
    """The key is a parameter, so it is spelled in one place and not per call."""
    assert BACKGROUND_KEY in background_hint()
    assert "ctrl+k" in background_hint(single_key="ctrl+k")


# ── the window ───────────────────────────────────────────────────────────────


def test_live_window_reproduces_the_reference_block() -> None:
    """Two tail lines, then the summary for the eleven that are not shown.

    The capture shows ``tick 1``/``tick 2`` under the command with ``… +6
    lines`` because it was taken after eight ticks; the same shape with eleven
    buffered lines is the same window one tick later.
    """
    lines = [f"tick {n}" for n in range(1, 12)]
    rows = text_of(live_rows(lines, elapsed=1, timeout=600, width=60, indent=INDENT))
    assert rows == [
        f"{LEAD}tick 10",
        f"{HANG}tick 11",
        f"{HANG}… +9 lines (1s · timeout 10m)",
    ]


def test_tail_shows_exactly_TAIL_LINES_rows_whatever_arrives() -> None:
    for count in (0, 1, 2, 3, 50):
        lines = [f"line {n}" for n in range(count)]
        rows = live_rows(lines, elapsed=1, timeout=10, width=40)
        # 1 row with no output; else the tail, plus a summary only when
        # something is hidden.
        expected = 1 if count == 0 else min(count, TAIL_LINES) + (1 if count > TAIL_LINES else 0)
        assert len(rows) == expected, (count, text_of(rows))


def test_a_single_line_has_no_summary_row() -> None:
    """Nothing is hidden, so nothing claims to be."""
    rows = text_of(live_rows(["hello"], elapsed=2, timeout=10, width=40, indent=INDENT))
    assert rows == [f"{LEAD}hello"]


def test_no_output_yet_reads_running() -> None:
    rows = text_of(live_rows([], elapsed=9, timeout=30, width=60, indent=INDENT))
    assert rows == [f"{LEAD}Running… (9s · timeout 30s)"]


def test_elapsed_is_the_input_so_the_tick_changes_the_text() -> None:
    """The state machine is pure: a later *elapsed* is a later number, one row."""
    first = text_of(live_rows(["a", "b", "c"], elapsed=8, timeout=600))
    later = text_of(live_rows(["a", "b", "c"], elapsed=9, timeout=600))
    assert any("… +1 line (8s · timeout 10m)" in row for row in first)
    assert any("… +1 line (9s · timeout 10m)" in row for row in later)


# ── the 15 s hint ────────────────────────────────────────────────────────────


def test_hint_appears_when_elapsed_reaches_the_threshold() -> None:
    """Exactly at :data:`BACKGROUND_HINT_AFTER` the hint is there; a hair before, not."""
    before = text_of(live_rows(["x"], elapsed=BACKGROUND_HINT_AFTER - 0.01, timeout=30))
    at = text_of(live_rows(["x"], elapsed=BACKGROUND_HINT_AFTER, timeout=30))
    assert not any("run in background" in row for row in before)
    assert any("(ctrl+b ctrl+b (twice) to run in background)" in row for row in at)


def test_hint_is_indented_under_the_row_and_after_the_summary() -> None:
    """``21-queued-input.txt`` puts the hint last, indented two columns."""
    rows = text_of(live_rows([], elapsed=20, timeout=30, width=70, indent=INDENT))
    assert rows == [
        f"{LEAD}Running… (20s · timeout 30s)",
        f"{HANG}(ctrl+b ctrl+b (twice) to run in background)",
    ]


def test_hint_threshold_is_fifteen_seconds() -> None:
    assert BACKGROUND_HINT_AFTER == 15.0


# ── text safety and width ────────────────────────────────────────────────────


def test_escape_sequences_never_reach_a_row() -> None:
    """Tool output is untrusted: an OSC title sequence must not be drawn."""
    rows = text_of(live_rows(["\x1b]0;owned\x07hello", "a\tb"], elapsed=1, timeout=10))
    joined = "\n".join(rows)
    assert "\x1b" not in joined
    assert "\x07" not in joined
    assert "hello" in joined


def test_live_rows_are_truncated_not_wrapped() -> None:
    """The window has a fixed height, so a long line loses its tail to ``…``."""
    rows = live_rows(["x" * 200], elapsed=1, timeout=10, width=20)
    assert len(rows) == 1
    assert rows[0].cell_len <= 20
    assert rows[0].plain.endswith("…")


# ── the per-call state machine ───────────────────────────────────────────────


def test_feed_sanitises_and_strips_the_newline() -> None:
    tail = LiveTail()
    assert tail.feed("\x1b[31mred\x1b[0m\n") is True
    assert tail.lines == ["red"]


def test_finish_collapses_the_live_window_to_nothing() -> None:
    """On completion the 3-line ``⎿`` preview from ``Transcript.add_tool`` takes
    over, so the live rows must disappear rather than be drawn twice."""
    tail = LiveTail(started=0.0)
    tail.feed("tick 1")
    assert tail.render(elapsed=1, width=40)
    tail.finish()
    assert tail.finished is True
    assert tail.render(elapsed=1, width=40) == []
    # A finished tail keeps buffering nothing: the event stream is closed.
    assert tail.render(elapsed=99, width=40) == []


def test_elapsed_is_measured_from_the_start_and_never_negative() -> None:
    tail = LiveTail(started=100.0)
    assert tail.elapsed(now=108.5) == pytest.approx(8.5)
    assert tail.elapsed(now=99.0) == 0.0


# ── the registry of running calls ────────────────────────────────────────────


def test_registry_starts_feeds_renders_and_forgets() -> None:
    tails = LiveTails()
    tails.start("ex1", tool="Bash", command="make slow", timeout=600)
    assert len(tails) == 1
    assert tails.active is True
    assert tails.feed("ex1", "tick 1") is True
    assert tails.feed("ex1", "tick 2") is True
    rows = text_of(tails.render(60, now=tails.get("ex1").started + 8, indent=INDENT))
    # The block is the tool header, then the window under it.
    assert rows[0].startswith("● Bash(make slow)")
    assert rows[1] == f"{LEAD}tick 1"
    assert rows[2] == f"{HANG}tick 2"
    tails.finish("ex1")
    assert len(tails) == 0
    assert tails.render(60) == []


def test_registry_drops_output_for_a_call_it_never_saw_start() -> None:
    """A reconnect can deliver an ``output`` event with no matching start: the
    registry refuses rather than inventing a start time."""
    tails = LiveTails()
    assert tails.feed("ghost", "hello") is False
    assert len(tails) == 0


def test_registry_feed_after_finish_is_refused() -> None:
    tails = LiveTails()
    tails.start("ex1")
    tails.finish("ex1")
    assert tails.feed("ex1", "late") is False


def test_registry_renders_calls_in_start_order() -> None:
    tails = LiveTails()
    tails.start("a", timeout=10).feed("first")
    tails.start("b", timeout=10).feed("second")
    rows = text_of(tails.render(40, now=tails.get("a").started, indent=INDENT, header=False))
    # One blank row keeps two concurrent tails from reading as one list.
    assert rows == [f"{LEAD}first", "", f"{LEAD}second"]


def test_registry_clear_forgets_everything() -> None:
    tails = LiveTails()
    tails.start("a")
    tails.start("b")
    tails.clear()
    assert len(tails) == 0
    assert tails.active is False


# ── the one-second ticker ────────────────────────────────────────────────────


def test_ticker_repaints_once_per_second_while_something_runs() -> None:
    repaints: list[int] = []
    ticker = LiveTailTicker(lambda: repaints.append(1), active=lambda: True)
    assert ticker.interval == TICK_SECONDS == 1.0
    assert ticker.tick() is True
    assert len(repaints) == 1


def test_ticker_does_nothing_while_idle() -> None:
    repaints: list[int] = []
    ticker = LiveTailTicker(lambda: repaints.append(1), active=lambda: False)
    assert ticker.tick() is False
    assert repaints == []


def test_ticker_attach_uses_the_owners_timer_at_the_one_cadence() -> None:
    class Owner:
        def __init__(self) -> None:
            self.calls: list[tuple[float, object]] = []

        def set_interval(self, interval, callback):
            self.calls.append((interval, callback))
            return "timer"

    owner = Owner()
    ticker = LiveTailTicker(lambda: None)
    assert ticker.attach(owner) == "timer"
    assert owner.calls[0][0] == TICK_SECONDS


def test_ticker_attach_without_a_timer_is_harmless() -> None:
    """A plain object (a unit-test host) has no ``set_interval``: no exception."""
    assert LiveTailTicker(lambda: None).attach(object()) is None


# ── the session page's one-line adapter ──────────────────────────────────────


def _envelope(event_type: str, **payload) -> dict:
    return {"event_type": event_type, "session_id": "s1", "payload": payload}


def test_absorb_opens_a_tail_from_started_and_reads_the_timeout() -> None:
    tails = LiveTails()
    assert (
        tails.absorb(
            _envelope(
                "tool.execution.started",
                execution_id="ex1",
                tool="Bash",
                args={"command": "make slow", "timeout": 600},
            )
        )
        is True
    )
    tail = tails.get("ex1")
    assert tail is not None
    assert tail.command == "make slow"
    assert tail.timeout == 600
    assert tail.tool == "Bash"


def test_absorb_opens_no_tail_for_a_call_without_a_command() -> None:
    """A ``Read`` call has no output to tail and no timeout to name."""
    tails = LiveTails()
    assert (
        tails.absorb(
            _envelope(
                "tool.execution.started",
                execution_id="ex2",
                tool="Read",
                args={"file_path": "README.md"},
            )
        )
        is False
    )
    assert len(tails) == 0


def test_absorb_defaults_the_timeout_when_the_call_named_none() -> None:
    tails = LiveTails()
    tails.absorb(
        _envelope("tool.execution.started", execution_id="ex1", tool="Bash", args={"command": "sleep 30"})
    )
    assert tails.get("ex1").timeout == 120.0


def test_absorb_feeds_output_and_closes_on_completion() -> None:
    """The full cycle the page runs: start → output → completed (preview takes over)."""
    tails = LiveTails()
    tails.absorb(
        _envelope("tool.execution.started", execution_id="ex1", tool="Bash", args={"command": "make slow"})
    )
    assert tails.absorb(_envelope("tool.execution.output", execution_id="ex1", output="tick 1")) is True
    assert tails.absorb(_envelope("tool.execution.output", execution_id="ex1", output="\x1b[2Jtick 2")) is True
    assert tails.get("ex1").lines == ["tick 1", "tick 2"]
    assert tails.absorb(_envelope("tool.execution.completed", execution_id="ex1")) is True
    assert len(tails) == 0
    assert tails.render(40) == []


def test_absorb_closes_on_failure_and_cancellation() -> None:
    for event_type in ("tool.execution.failed", "tool.execution.cancelled"):
        tails = LiveTails()
        tails.absorb(
            _envelope("tool.execution.started", execution_id="ex1", tool="Bash", args={"command": "sleep 5"})
        )
        assert tails.absorb(_envelope(event_type, execution_id="ex1")) is True
        assert len(tails) == 0


def test_absorb_ignores_events_it_does_not_own() -> None:
    tails = LiveTails()
    for envelope in (
        _envelope("message.created", execution_id="ex1"),
        _envelope("tool.execution.output"),  # no execution_id
        {"event_type": "tool.execution.output", "payload": None},
        "not an envelope",  # type: ignore[arg-type]
        {},
    ):
        assert tails.absorb(envelope) is False  # type: ignore[arg-type]


def test_render_puts_the_tool_header_above_the_window() -> None:
    """The block reads ``● Bash(make slow)`` then the hanging tail — the shape the
    reference capture shows, and the row the collapse will keep."""
    tails = LiveTails()
    tails.absorb(
        _envelope(
            "tool.execution.started",
            execution_id="ex1",
            tool="Bash",
            args={"command": "make slow", "timeout": 600},
        )
    )
    tails.feed("ex1", "tick 1")
    rows = text_of(tails.render(60, indent=INDENT, now=tails.get("ex1").started + 8))
    assert rows[0].startswith(f"{glyphs().bullet} Bash(make slow)")
    assert rows[1] == f"{LEAD}tick 1"


def test_render_of_two_calls_separates_the_blocks_with_one_blank_row() -> None:
    tails = LiveTails()
    tails.absorb(_envelope("tool.execution.started", execution_id="a", tool="Bash", args={"command": "one"}))
    tails.absorb(_envelope("tool.execution.started", execution_id="b", tool="Bash", args={"command": "two"}))
    rows = text_of(tails.render(40, now=tails.get("a").started, indent=INDENT))
    assert rows == [
        f"{glyphs().bullet} Bash(one)",
        f"{LEAD}Running… (0s · timeout 2m)",
        "",
        f"{glyphs().bullet} Bash(two)",
        f"{LEAD}Running… (0s · timeout 2m)",
    ]


def test_render_without_a_tool_name_has_no_header() -> None:
    tails = LiveTails()
    tails.start("ex1", timeout=10)
    rows = text_of(tails.render(40, now=tails.get("ex1").started, indent=INDENT))
    assert rows == [f"{LEAD}Running… (0s · timeout 10s)"]


def test_on_completion_the_only_thing_left_is_the_three_line_preview() -> None:
    """REND-07's preview replaces the live window exactly once.

    The daemon's completed event carries only the head of the output
    (``_head_lines``, 3 lines), so the row the user is left with is
    ``● Bash(cmd)`` plus at most three ``⎿`` rows — never the whole stream
    twice over.
    """
    from agt.tui.transcript import Transcript

    tails = LiveTails()
    tails.absorb(
        _envelope("tool.execution.started", execution_id="ex1", tool="Bash", args={"command": "make slow"})
    )
    for line in ("tick 1", "tick 2", "tick 3", "tick 4", "tick 5"):
        tails.feed("ex1", line)
    live = tails.render(60)
    assert len(live) >= 2

    # Completion: the tail forgets the call, and add_tool draws the preview.
    tails.absorb(_envelope("tool.execution.completed", execution_id="ex1"))
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.add_tool("Bash", "make slow", output="tick 3\ntick 4\ntick 5")
    rows = [row.plain for row in transcript.render(60)]
    assert len(rows) == 4  # one header + three output rows
    assert rows[0].startswith("● Bash(make slow)")
    # The preview hangs the three lines under the elbow marker REND-07 draws.
    # Capture 16's gutter exactly: two columns, the elbow, a space; the rest of
    # the block indented six.
    assert rows[1] == f"  {glyphs().elbow} tick 3"
    assert [row.strip() for row in rows[2:]] == ["tick 4", "tick 5"]
    assert rows[2].startswith("      ")
    assert tails.render(60) == []
