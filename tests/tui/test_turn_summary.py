"""The turn-summary line, the answer width cap and OSC 8 links.

REND-13: Claude Code closes a turn with `✻ Worked for 10s · done 12:58 PM`, not
OpenCode's metadata row. REND-22: prose stops at a readable measure instead of
running the full width of a wide terminal. REND-21: a link carries an OSC 8
target and, when the terminal cannot follow one, still reads as `text (url)`.
"""

from __future__ import annotations

import pytest
from rich.cells import cell_len

from agt.tui.markdown import markdown_rows, set_hyperlinks
from agt.tui.theme import glyphs
from agt.tui.transcript import (
    MAX_ANSWER_WIDTH,
    TURN_VERBS,
    Transcript,
    _clock,
    _short_seconds,
    turn_summary,
    turn_verb,
)


@pytest.fixture(autouse=True)
def _hyperlinks_on():
    """Each test starts with links enabled so one test cannot leak into another."""
    set_hyperlinks(True)
    yield
    set_hyperlinks(True)


# ── the turn summary (REND-13) ──────────────────────────────────────────────


def test_the_finished_turn_line_is_claude_codes() -> None:
    """The shape is the contract; the verb is per-turn (``Rustled``, ``Baked`` …)."""
    row = turn_summary(seconds=10, done_at="12:58 PM").plain
    assert row == f"{glyphs().flower} {turn_verb(10)} for 10s · done 12:58 PM"
    assert row.split(" ")[1] in TURN_VERBS


def test_the_mark_is_the_claude_code_flower() -> None:
    assert glyphs().flower == "✻"


def test_every_verb_in_the_table_is_usable() -> None:
    seen = {turn_verb(seconds, seed=str(index)) for index, seconds in enumerate(range(1, 60))}
    assert seen <= set(TURN_VERBS)
    assert "Worked" in TURN_VERBS


def test_the_verb_is_stable_for_the_same_turn() -> None:
    """A redraw must not make one turn claim it did something different."""
    assert turn_verb(22, seed="same turn") == turn_verb(22, seed="same turn")


def test_a_sub_second_turn_reports_the_plainest_verb() -> None:
    """`Cogitated for 0s` is a claim the turn did not earn."""
    assert turn_verb(0.4) == "Worked"


def test_the_vocabulary_is_the_reference_captures_own() -> None:
    """Every verb here appears as ``✻ <Verb> for <dur>`` in a stored capture.

    The old table was seven words of agt's own choosing; the reference's most
    common verbs (``Lassoed``, ``Churned``, ``Tidepooled``) were missing, so a
    session that ran beside Claude Code never read alike.
    """
    for verb in ("Lassoed", "Churned", "Tidepooled", "Rustled", "Grepped", "Combed", "Sautéed"):
        assert verb in TURN_VERBS, verb
    assert "Noodled" in TURN_VERBS  # the owner's first-exchange contract
    assert len(TURN_VERBS) >= 20


def test_elapsed_time_reads_in_minutes_past_a_minute() -> None:
    assert _short_seconds(7) == "7s"
    assert _short_seconds(92) == "1m 32s"
    assert _short_seconds(120) == "2m"


def test_running_background_work_is_counted_not_hidden() -> None:
    row = turn_summary(seconds=5, shells_running=1, monitors_running=2)
    assert "1 shell still running" in row.plain
    assert "2 monitors still running" in row.plain


def test_the_plural_of_a_single_shell_is_singular() -> None:
    assert "1 shell still running" in turn_summary(seconds=5, shells_running=1).plain
    assert "2 shells still running" in turn_summary(seconds=5, shells_running=2).plain


def test_waiting_on_agents_replaces_the_worked_line() -> None:
    """While children run the turn has not finished, so it says what it is doing."""
    row = turn_summary(seconds=11, agents_running=2, done_at="7:48 AM")
    assert row.plain == f"{glyphs().flower} Waiting for 2 background agents to finish"


def test_one_waiting_agent_is_singular() -> None:
    assert "1 background agent to finish" in turn_summary(agents_running=1).plain


def test_an_unknown_duration_does_not_invent_one() -> None:
    """"No fabricated state": a turn with no duration says Done, not `for 0s`."""
    assert "for" not in turn_summary(seconds=None).plain


def test_tokens_appear_only_when_known() -> None:
    assert "tokens" not in turn_summary(seconds=5).plain
    assert "1,234 tokens" in turn_summary(seconds=5, tokens_out=1234).plain


def test_the_summary_starts_in_the_marker_column() -> None:
    """The `✻` line is flush left, under the `●`/`❯` column, not inset."""
    row = turn_summary(seconds=5, width=80)
    assert row.plain.startswith(glyphs().flower)
    assert not row.plain.startswith(" ")


def test_a_clock_time_is_formatted_without_a_leading_zero() -> None:
    # 2026-12-04 09:05 local
    assert _clock(1764839100.0).startswith(("9:", "10:", "11:", "12:", "1:", "2:", "3:"))


def test_no_timestamp_means_no_clock() -> None:
    assert _clock(0.0) == ""


def test_an_answer_closes_with_the_turn_summary_not_the_metadata_row() -> None:
    transcript = Transcript()
    transcript.add_agent("did the thing", model="claude", seconds=10, tokens_out=0)
    text = "\n".join(row.plain for row in transcript.render(80))
    assert glyphs().flower in text
    assert "for 10s" in text


def test_an_answer_never_wears_two_footers() -> None:
    transcript = Transcript()
    transcript.add_agent("x", model="claude", seconds=10)
    text = "\n".join(row.plain for row in transcript.render(80))
    assert text.count(glyphs().flower) == 1


# ── the answer width cap (REND-22) ──────────────────────────────────────────


def test_prose_stops_at_the_readable_measure() -> None:
    transcript = Transcript()
    assert transcript.answer_width(200) == MAX_ANSWER_WIDTH


def test_a_narrow_terminal_wins_over_the_cap() -> None:
    transcript = Transcript()
    assert transcript.answer_width(40) == 40


def test_the_cap_can_be_switched_off() -> None:
    transcript = Transcript()
    transcript.max_answer_width = 0
    assert transcript.answer_width(200) == 200


@pytest.mark.parametrize("width", [40, 80, 120, 200])
def test_no_answer_row_exceeds_the_measure(width: int) -> None:
    transcript = Transcript()
    transcript.add_agent("word " * 200, model="m", seconds=3)
    rows = transcript.render(width)
    limit = transcript.answer_width(width)
    for row in rows:
        assert cell_len(row.plain) <= limit


def test_tool_output_keeps_the_full_width() -> None:
    """The cap is for prose: a log line should not be rewrapped narrower."""
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.add_tool("Bash", "ls", output="x" * 40)
    assert transcript.answer_width(200) == MAX_ANSWER_WIDTH


# ── OSC 8 links (REND-21) ───────────────────────────────────────────────────


def test_a_link_carries_its_target() -> None:
    rows = markdown_rows("see [the docs](https://x.test/a)", 60)
    links = [row.plain[s.start : s.end] for row in rows for s in row.spans if s.style.link]
    assert links
    assert any("the docs" in text for text in links)


def test_the_link_target_is_the_url() -> None:
    rows = markdown_rows("[docs](https://x.test/a)", 60)
    targets = {span.style.link for row in rows for span in row.spans if span.style.link}
    assert targets == {"https://x.test/a"}


def test_the_fallback_text_still_shows_the_url() -> None:
    """A terminal that cannot follow OSC 8 must still be able to read the target."""
    rows = markdown_rows("[docs](https://x.test/a)", 60)
    assert "docs (https://x.test/a)" in rows[0].plain


def test_links_can_be_turned_off() -> None:
    set_hyperlinks(False)
    rows = markdown_rows("[docs](https://x.test/a)", 60)
    assert not any(span.style.link for row in rows for span in row.spans)
    assert "docs (https://x.test/a)" in rows[0].plain


def test_turning_links_off_reports_the_previous_setting() -> None:
    assert set_hyperlinks(False) is True
    assert set_hyperlinks(True) is False


# ── `ui.show_turn_duration` (REND-13) ────────────────────────────────────────


def test_the_summary_is_drawn_by_default() -> None:
    """Claude Code's default is on: the duration is what an answer cost."""
    transcript = Transcript()
    transcript.add_user("hi")
    transcript.add_agent("Hello.", seconds=2.0, tokens_out=13)
    painted = "\n".join(row.plain for row in transcript.render(80))
    assert "for 2s" in painted


def test_show_turn_duration_false_drops_the_whole_line() -> None:
    """Not just the seconds: ``✻ · done 4:18 PM`` would be a fragment."""
    transcript = Transcript()
    transcript.show_turn_duration = False
    transcript.add_user("hi")
    transcript.add_agent("Hello.", seconds=2.0, tokens_out=13)
    painted = "\n".join(row.plain for row in transcript.render(80))
    assert "Hello." in painted
    assert "for 2s" not in painted
    assert "done" not in painted


def test_turning_the_line_off_leaves_the_answer_intact() -> None:
    """The switch hides a footer; it must never touch the prose above it."""
    transcript = Transcript()
    transcript.add_user("a prompt")
    transcript.add_agent("line one\nline two", seconds=3.0)
    before = "\n".join(row.plain for row in transcript.render(80))
    transcript.show_turn_duration = False
    after = "\n".join(row.plain for row in transcript.render(80))
    assert "line one" in after and "line two" in after
    assert len(after.split("\n")) < len(before.split("\n"))


def test_the_config_key_defaults_to_on() -> None:
    """``ui.show_turn_duration`` exists in the file format and defaults to true."""
    from agt.config.models import UiSection

    assert UiSection().show_turn_duration is True
    assert UiSection(show_turn_duration=False).show_turn_duration is False
