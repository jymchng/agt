"""TERM-25: one sanitiser in front of every string the daemon sends.

The invariant is what makes the row testable: whatever the input, the output
contains no ESC, no C1 control and no bidi/zero-width character, and drawing it
a second time changes nothing.
"""

from __future__ import annotations

import pytest
from rich.cells import cell_len

from agt.tui.sanitize import (
    MAX_LINE_CELLS,
    SanitizeReport,
    expand_tabs,
    has_hidden_characters,
    sanitize,
    strip_carriage_returns,
)
from agt.tui.transcript import Transcript, TranscriptEntry

HOSTILE = [
    "plain text, nothing to do",
    "\x1b]0;pwned\x07title",  # OSC 0: rename the tab
    "\x1b]52;c;cGFzc3dvcmQ=\x07clip",  # OSC 52: write the clipboard
    "\x1b]8;;https://evil.example\x07link\x1b]8;;\x07",  # OSC 8: a hyperlink
    "\x1b[31mred\x1b[0m",  # SGR
    "\x1b[?25lhide the cursor",  # a private mode
    "\x9b31m8-bit CSI",
    "\x1bP1;2;3qDCS payload\x1b\\after",
    "\x1b_sixel\x1b\\after",
    "bell\x07here",
    "back\x08space",
    "delete\x7fhere",
    "\u202eevil\u202c",  # bidi override
    "\u200bzero\u200bwidth\ufeff",
    "\t tabs\there",
    "progress 10%\rprogress 100%\n",
    "\n".join(["line"] * 3),
]


@pytest.mark.parametrize("text", HOSTILE)
def test_nothing_dangerous_survives(text):
    clean = sanitize(text)
    assert "\x1b" not in clean
    assert "\x9b" not in clean
    assert "\x07" not in clean
    assert "\u202e" not in clean
    assert "\u200b" not in clean
    assert "\t" not in clean


@pytest.mark.parametrize("text", HOSTILE)
def test_sanitising_is_idempotent(text):
    """The transcript sanitises on the way in *and* at render time."""
    once = sanitize(text)
    assert sanitize(once) == once


def test_an_osc_title_sequence_cannot_rename_the_tab():
    assert sanitize("before\x1b]0;pwned\x07after") == "beforeafter"


def test_an_osc_clipboard_sequence_cannot_write_the_clipboard():
    assert sanitize("\x1b]52;c;cGFzc3dvcmQ=\x07done") == "done"


def test_a_string_sequence_with_a_newline_in_its_payload_is_one_sequence():
    """The payload is skipped to ``BEL``/``ST``, not to the end of the line."""
    assert sanitize("a\x1b]0;two\nlines\x07b") == "ab"


def test_an_unterminated_string_sequence_swallows_the_rest():
    """Which is what a terminal would do with it, so the rows match the screen."""
    assert sanitize("visible\x1b]0;never terminated") == "visible"


def test_a_csi_sequence_is_removed_with_its_parameters():
    assert sanitize("\x1b[1;38;5;208mX\x1b[0m") == "X"


def test_the_8bit_csi_form_is_removed_too():
    assert sanitize("\x9b1mY") == "Y"


def test_an_esc_with_intermediates_is_one_sequence():
    """``ESC ( B`` selects a character set; the ``B`` is not text."""
    assert sanitize("\x1b(Blatin") == "latin"


def test_a_trailing_escape_is_shown_as_caret_notation():
    assert sanitize("abc\x1b") == "abc^["


def test_other_control_characters_become_caret_notation():
    """A bell is *shown*, not silently honoured or silently dropped."""
    assert sanitize("ding\x07") == "ding^G"
    assert sanitize("del\x7f") == "del^?"


def test_carriage_returns_are_simulated():
    """A progress bar collapses to its final state instead of dumping frames."""
    assert strip_carriage_returns("10%\r55%\r100%\n") == "100%\n"
    assert strip_carriage_returns("a\r\nb") == "a\nb"
    assert strip_carriage_returns("no carriage return") == "no carriage return"


def test_tabs_are_expanded_to_the_next_stop():
    assert expand_tabs("a\tb") == "a       b"
    assert expand_tabs("abcd\tb") == "abcd    b"
    assert expand_tabs("a\tb", tabstop=4) == "a   b"


def test_tab_expansion_counts_cells_not_characters():
    """A wide character advances the column by two, so the stop moves with it."""
    assert expand_tabs("字\tb") == "字      b"


def test_a_zwj_is_kept_because_it_is_what_joins_an_emoji():
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    assert sanitize(family) == family


def test_bidi_overrides_are_reported_by_name():
    """The permission pane must *tell* the user, not only protect them."""
    assert has_hidden_characters("safe") is None
    assert has_hidden_characters("rm -rf \u202e/tmp") == "U+202E"


def test_one_absurd_line_is_cut_and_says_by_how_much():
    clean = sanitize("x" * (MAX_LINE_CELLS + 500))
    assert cell_len(clean) < MAX_LINE_CELLS + 40
    assert "… +500 chars" in clean


def test_a_report_counts_what_was_removed():
    report = SanitizeReport()
    sanitize("a\x1b[31mb\x07\u202e\tc", report=report)
    assert report.controls >= 2
    assert report.invisible == 1
    assert bool(report) is True
    assert bool(SanitizeReport()) is False


def test_clean_text_is_returned_unchanged():
    text = "A perfectly ordinary answer with ünïcode and 字."
    assert sanitize(text) == text


def test_empty_text_survives():
    assert sanitize("") == ""


# ── the transcript is the place it is applied ───────────────────────────────


def test_an_answer_cannot_carry_an_escape_sequence_into_a_row():
    transcript = Transcript()
    transcript.add_agent("\x1b]0;renamed\x07the answer")
    rows = transcript.render(80)
    plain = "\n".join(row.plain for row in rows)
    assert "renamed" not in plain
    assert "the answer" in plain
    assert "\x1b" not in plain


def test_a_tool_output_cannot_carry_an_escape_sequence_into_a_row():
    transcript = Transcript()
    transcript.add_tool("bash", "echo hi", output="\x1b[2Jclear\x1b]52;c;eA==\x07")
    transcript.collapse_tools = False
    plain = "\n".join(row.plain for row in transcript.render(80))
    assert "clear" in plain
    assert "\x1b" not in plain
    assert "eA==" not in plain


def test_a_prompt_echo_cannot_carry_an_escape_sequence_into_a_row():
    transcript = Transcript()
    transcript.add_user("look \x1b]0;sneaky\x07")
    plain = "\n".join(row.plain for row in transcript.render(80))
    assert "sneaky" not in plain
    assert "look" in plain


def test_a_notice_cannot_carry_an_escape_sequence_into_a_row():
    transcript = Transcript()
    transcript.add_notice("error", "Failed \x1b]0;x\x07badly")
    plain = "\n".join(row.plain for row in transcript.render(80))
    assert "Failed badly" in plain
    assert "\x1b" not in plain


def test_an_entry_built_by_hand_is_sanitised_at_render_time_too():
    """A caller may skip ``add_agent``; the row is the last line of defence."""
    transcript = Transcript()
    transcript.entries.append(TranscriptEntry(kind="agent", text="a\x1b[2Jb"))
    plain = "\n".join(row.plain for row in transcript.render(80))
    assert "\x1b" not in plain


def test_the_model_never_keeps_the_escape_sequence():
    """The history is copied, searched and exported; it is stored clean."""
    transcript = Transcript()
    transcript.add_agent("before\x1b]0;pwned\x07after")
    assert "\x1b" not in transcript.entries[0].text
    assert "pwned" not in transcript.entries[0].text
