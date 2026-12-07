"""Reasoning rows: ``∴ summary`` and ``Thought for Ns`` (REND-11, REND-12).

The daemon already recorded the thinking text; what was missing was any row for
it, so a turn that reasoned showed a count in a collapsed summary and nothing in
the detailed view. These tests pin both halves of the reference's split — the
``∴ <summary>`` rows in the detailed transcript and the ``Thought for Ns`` clause
in the collapsed run's grouped line — and, the part a renderer gets wrong, that
the reasoning is drawn *where it happened* rather than beside the answer.
"""

from __future__ import annotations

from agt.config.models import Motion
from agt.tui import motion
from agt.tui.items import fill_transcript, thinking_items
from agt.tui.transcript import Transcript, reasoning_rows

# ── the renderer ────────────────────────────────────────────────────────────


def test_a_reasoning_row_is_the_summary_under_a_therefore_mark() -> None:
    motion.set_motion(Motion.FULL)
    rows = reasoning_rows("the user wants a greeting", width=70)
    assert len(rows) == 1
    assert rows[0].plain.lstrip().startswith("∴ ")
    assert "the user wants a greeting" in rows[0].plain


def test_the_summary_is_one_line_however_the_thinking_wrapped() -> None:
    """Thinking arrives as deltas, so the text is full of newlines."""
    rows = reasoning_rows("first line\nsecond line\n\nthird", width=70)
    assert len(rows) == 1
    assert "\n" not in rows[0].plain
    assert "first line second line third" in rows[0].plain


def test_a_long_summary_is_cut_to_the_measure_not_wrapped() -> None:
    rows = reasoning_rows("w " * 200, width=40)
    assert len(rows) == 1, "a reasoning summary is one row, never a paragraph"
    assert len(rows[0].plain) <= 40


def test_empty_reasoning_draws_nothing_at_all() -> None:
    assert reasoning_rows("", width=70) == []
    assert reasoning_rows("   \n  ", width=70) == []


def test_the_reasoning_row_is_dimmed_so_it_does_not_compete_with_the_answer() -> None:
    from agt.tui.theme import style

    row = reasoning_rows("a thought", width=70)[0]
    assert row.spans, "the row carries a style, not bare text"
    assert row.spans[0].style == style("subtle")


def test_the_ascii_glyph_set_has_its_own_reasoning_mark() -> None:
    from agt.tui.theme import ASCII_GLYPHS, UNICODE_GLYPHS

    assert UNICODE_GLYPHS.reason == "∴"
    assert ASCII_GLYPHS.reason != ASCII_GLYPHS.bullet, "it must not read as a tool row"


# ── the detailed transcript: `∴` rows, no duration (REND-11) ─────────────────


def test_the_detailed_transcript_draws_the_reasoning_summary() -> None:
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.add_reasoning("thinking about the request")
    body = "\n".join(row.plain for row in transcript.render(70))
    assert "∴ thinking about the request" in body


def test_the_detailed_transcript_does_not_repeat_the_duration() -> None:
    """``Thought for 3s`` leads the collapsed run's line; the detail has ``∴``.

    Claude Code's detailed capture (``12-transcript-view-ctrl-o.txt``) shows the
    ``∴`` summaries and no per-reasoning duration, so drawing one here would put
    the same fact on the screen twice.
    """
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.add_reasoning("thinking about the request", seconds=3.0)
    body = "\n".join(row.plain for row in transcript.render(70))
    assert "∴ thinking about the request" in body
    assert "Thought for" not in body


# ── the collapsed view: the span folds into the grouped line (REND-12) ───────


def test_the_collapsed_run_reports_the_reasoning_span() -> None:
    transcript = Transcript()
    transcript.add_user("hi")
    transcript.add_reasoning("worked it out", seconds=8.0)
    transcript.add_tool("read_file", "a.py")
    body = "\n".join(row.plain for row in transcript.render(80))
    # The thought span comes *first*, then the counts: every reference capture
    # that shows both reads in that order (``Thought for 8s, read 1 file`` —
    # ``captures/tui/09-auto-mode-classifier-unavailable.txt``,
    # ``captures/tui/36-subagent-transcript-view.txt``, …). The 2026-12-07
    # side-by-side against Claude Code corrected an older agt ordering that put
    # the counts first.
    assert "Thought for 8s, read 1 file" in body
    assert "∴" not in body, "the detailed rows stay out of the collapsed view"


def test_consecutive_reasoning_spans_add_up() -> None:
    """Two rounds of thinking before the answer are one span on the run's line."""
    transcript = Transcript()
    transcript.add_user("hi")
    transcript.add_reasoning("first", seconds=2.0)
    transcript.add_reasoning("second", seconds=3.0)
    body = "\n".join(row.plain for row in transcript.render(80))
    assert "Thought for 5s" in body


def test_reasoning_without_a_measured_span_still_counts() -> None:
    """No duration is *omitted*, never shown as ``Thought for 0s``."""
    transcript = Transcript()
    transcript.add_user("hi")
    transcript.add_reasoning("unmeasured")
    body = "\n".join(row.plain for row in transcript.render(80))
    assert "1 thought" in body
    assert "Thought for" not in body


# ── the item log ────────────────────────────────────────────────────────────


def test_only_thinking_items_with_text_are_reasoning() -> None:
    items = [
        {"kind": "thinking", "content": "real", "seq": 1},
        {"kind": "thinking", "content": "", "seq": 2},
        {"kind": "thinking", "content": "   \n ", "seq": 3},
        {"kind": "assistant", "content": "not reasoning", "seq": 4},
    ]
    assert [item["content"] for item in thinking_items(items)] == ["real"]


def test_reasoning_is_drawn_where_it_happened() -> None:
    """Before the answer it led to, not after it.

    The item log interleaves reasoning with speech, and drawing every reasoning
    row at the end would tell a reader the model reasoned *after* it answered.
    """
    items = [
        {"kind": "user", "seq": 1, "role": "user", "content": "hi", "payload": {}},
        {"kind": "thinking", "seq": 2, "content": "first thought", "payload": {}},
        {"kind": "assistant", "seq": 3, "role": "assistant", "content": "one", "payload": {}},
        {"kind": "thinking", "seq": 4, "content": "second thought", "payload": {}},
        {"kind": "assistant", "seq": 5, "role": "assistant", "content": "two", "payload": {}},
    ]
    transcript = Transcript()
    transcript.collapse_tools = False
    fill_transcript(transcript, items)
    body = "\n".join(row.plain for row in transcript.render(70))
    assert body.index("first thought") < body.index("● one")
    assert body.index("● one") < body.index("second thought") < body.index("● two")


def test_a_rebuilt_reasoning_row_reports_the_recorded_span() -> None:
    """The duration is the daemon's measurement, not a count of rows."""
    items = [
        {"kind": "user", "seq": 1, "role": "user", "content": "hi", "payload": {}},
        {
            "kind": "thinking",
            "seq": 2,
            "content": "a thought",
            "payload": {"duration_ms": 7_400},
        },
        {"kind": "assistant", "seq": 3, "role": "assistant", "content": "done", "payload": {}},
    ]
    transcript = Transcript()
    fill_transcript(transcript, items)
    body = "\n".join(row.plain for row in transcript.render(70))
    assert "Thought for 7s" in body


def test_a_reasoning_item_with_no_duration_says_nothing_about_time() -> None:
    items = [
        {"kind": "user", "seq": 1, "role": "user", "content": "hi", "payload": {}},
        {"kind": "thinking", "seq": 2, "content": "a thought", "payload": {}},
        {"kind": "assistant", "seq": 3, "role": "assistant", "content": "done", "payload": {}},
    ]
    transcript = Transcript()
    fill_transcript(transcript, items)
    body = "\n".join(row.plain for row in transcript.render(70))
    assert "1 thought" in body
    assert "Thought for" not in body


def test_an_unmeasured_reasoning_item_is_still_drawn() -> None:
    """A rebuild keeps the summary; the duration is the optional part."""
    items = [
        {"kind": "user", "seq": 1, "role": "user", "content": "hi", "payload": {}},
        {"kind": "thinking", "seq": 2, "content": "a thought", "payload": {}},
        {"kind": "assistant", "seq": 3, "role": "assistant", "content": "done", "payload": {}},
    ]
    transcript = Transcript()
    transcript.collapse_tools = False
    fill_transcript(transcript, items)
    body = "\n".join(row.plain for row in transcript.render(70))
    assert "∴ a thought" in body


def test_the_focus_view_keeps_reasoning_out_of_the_conversation() -> None:
    """Focus view is prompts and answers; reasoning is detail (TERM-10)."""
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.focus_view = True
    transcript.add_user("hi")
    transcript.add_reasoning("a thought")
    transcript.add_agent("hello")
    body = "\n".join(row.plain for row in transcript.render(70))
    assert "a thought" not in body
    assert "hello" in body
