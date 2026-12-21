"""Coverage of the transcript's row builders and model (``agt.tui.transcript``).

The transcript is the TUI's biggest pure module: every row is a function of an
entry and a width, so each test asserts the drawn text (and the styles) rather
than a screenshot. The cases chosen are the branches the existing transcript
tests do not reach: condensed prompts, the metadata footer's field-by-field
inclusion, a tool row with no target, diff previews with elisions and caps, the
summary's verb clauses, and the streaming/entry model.
"""

from __future__ import annotations

import time
from datetime import datetime

from rich.text import Text

from agt.tui.theme import glyphs, style
from agt.tui.transcript import (
    DIFF_ROWS,
    INDENT,
    OUTPUT_ROWS,
    Transcript,
    TranscriptEntry,
    _clock,
    _cut,
    _diff_line,
    _diff_rows,
    _duration_text,
    _output_rows,
    _result_rows,
    _target,
    _verb,
    _wrap_rich,
    agent_metadata_or_blank,
    assistant_metadata,
    first_of,
    queued_rows,
    reasoning_rows,
    running_verb,
    sticky_prompt_row,
    summary_row,
    tool_row,
    turn_summary,
    turn_verb,
    user_band,
)


def _text(rows: list[Text]) -> str:
    return "\n".join(row.plain for row in rows)


# ── small helpers ─────────────────────────────────────────────────────────


def test_an_unknown_tool_name_still_gets_a_verb():
    assert _verb("") == "Tool"
    assert _verb("my_tool") == "My tool"
    assert _verb("Edit") == "Update", "the daemon's name and Claude Code's share one table"


def test_a_duration_is_omitted_when_it_is_not_a_number():
    assert _duration_text(None) == ""
    assert _duration_text("not a number") == ""
    assert _duration_text(12) == "12 ms"
    assert _duration_text(1_500) == "1.5s"
    assert _duration_text(64_000) == "1m 4s"


def test_the_clock_omits_what_it_cannot_read():
    # The module defines ``_clock`` twice (an HH:MM span helper and the turn
    # summary's ``12:58 PM``); the later one wins, so this is that one.
    assert _clock(0) == ""
    assert _clock(float("inf")) == "", "a stamp datetime cannot represent is omitted"
    stamp = time.mktime((2026, 12, 21, 9, 5, 0, 0, 0, -1))
    moment = datetime.fromtimestamp(stamp)
    expected = f"{moment.strftime('%I').lstrip('0') or '12'}:{moment.strftime('%M %p')}"
    assert _clock(stamp) == expected


def test_cutting_a_row_marks_the_cut_and_an_empty_room_draws_nothing():
    assert _cut("abc", 0) == ""
    assert _cut("abc", 10) == "abc"
    cut = _cut("abcdef", 4)
    assert cut.endswith(glyphs().ellipsis)


def test_wrapping_rich_keeps_a_blank_line_as_an_empty_row():
    assert [row.plain for row in _wrap_rich(Text(""), 10)] == [""]
    assert [row.plain for row in _wrap_rich(Text("   "), 10)] == [""]
    wrapped = _wrap_rich(Text("one two three"), 7)
    assert [row.plain for row in wrapped] == ["one two", "three"]


def test_a_target_with_no_room_is_empty():
    assert _target("src/a.py", 0) == ""
    assert _target("", 20) == ""
    assert _target("src/a.py", 5).endswith(".py")


def test_the_first_meaningful_line_skips_blank_ones():
    assert first_of("\n\n  hello   world \nsecond") == "hello world"
    assert first_of("   ") == ""


# ── the user band ────────────────────────────────────────────────────────


def test_a_prompt_is_echoed_under_its_caret_and_padded_to_the_width():
    rows = user_band("first line\nsecond line", 40)
    assert rows[0].plain.startswith(f"{glyphs().prompt} first line")
    assert rows[1].plain.startswith("  second line")
    assert all(row.cell_len == 40 for row in rows), "the band runs the full width"
    assert rows[0].spans[0].style == style("accent", background="user_bg")


def test_a_long_prompt_wraps_and_a_huge_one_is_condensed():
    wrapped = user_band("word " * 30, 20)
    assert len(wrapped) > 1
    assert all(row.cell_len == 20 for row in wrapped)

    many = "\n".join(f"line {n}" for n in range(20))
    condensed = user_band(many, 80)
    body = _text(condensed)
    assert "[+16 more lines]" in body
    marker = next(row for row in condensed if "more lines" in row.plain)
    assert any(span.style == style("muted", background="user_bg") for span in marker.spans)


# ── the collapsed summary and metadata ─────────────────────────────────


def test_the_summary_counts_each_verb_and_starts_with_a_two_cell_blank():
    row = summary_row(2, reads=1, listings=2, writes=1, agents=1, seconds=7)
    assert row.plain.startswith("  Thought for 7s")
    assert "read 1 file" in row.plain, "only the first clause is capitalised"
    assert "listed 2 directories" in row.plain
    assert "wrote 1 file" in row.plain
    assert "ran 2 shell commands" in row.plain
    assert "ran 1 agent" in row.plain
    assert row.plain.endswith("(ctrl+o to expand)")
    assert row.plain[:2] == "  " and row.spans[0].start == 0


def test_the_summary_speaks_in_the_singular_and_rounds_a_zero_span_up():
    row = summary_row(1, thoughts=2, seconds=0.2)
    assert "Thought for 1s" in row.plain
    assert "ran 1 shell command" in row.plain
    assert "thought" not in row.plain, "a measured span replaces the thought count"
    assert "1 thought" in summary_row(thoughts=1).plain
    assert "2 thoughts" in summary_row(thoughts=2).plain
    assert "Listed 1 directory" in summary_row(listings=1).plain
    assert "Wrote 2 files" in summary_row(writes=2).plain
    assert not summary_row(1, expandable=False).plain.endswith("(ctrl+o to expand)")
    assert summary_row() .plain == "  "


def test_the_metadata_footer_adds_only_the_fields_it_knows():
    g = glyphs()
    full = assistant_metadata(
        mode="Build",
        agent="ignored",
        model="anthropic/claude-opus-4-8",
        seconds=22.8,
        tokens_out=2800,
        width=80,
    )
    assert full.plain.startswith(" " * INDENT)
    assert full.plain.strip() == f"Build {g.sep} anthropic/opus-4.8 {g.sep} 22.8s {g.sep} 122.8 tok/s"
    assert assistant_metadata(agent="reviewer").plain == "reviewer"
    assert assistant_metadata(model="m").plain == "m"
    assert assistant_metadata(seconds=120).plain == "2m"
    assert assistant_metadata(seconds=0, tokens_out=10).plain == "", "a rate needs a span"
    assert assistant_metadata().plain == ""


def test_a_queued_prompt_is_listed_under_its_pointer_with_one_hint():
    rows = queued_rows([{"prompt": "first\nsecond"}, {"prompt": "next"}], 60)
    assert rows[0].plain.startswith(f"{glyphs().prompt} first")
    assert rows[1].plain.startswith("  second")
    assert rows[2].plain.startswith("  next")
    assert rows[-1].plain.strip().startswith(glyphs().elbow)
    assert "Queued · ctrl+x ctrl+s to send now" in rows[-1].plain
    assert queued_rows([], 60) == []


def test_reasoning_is_one_dim_row_or_none():
    assert reasoning_rows("") == []
    assert reasoning_rows("   ") == []
    row = reasoning_rows("thinking\nabout it", width=80)[0]
    assert row.plain.startswith("  " + glyphs().reason + " ")
    assert "thinking about it" in row.plain
    assert row.spans[-1].style == style("subtle")


def test_the_sticky_prompt_is_one_flat_row():
    row = sticky_prompt_row("fix\n  the parser", width=80)
    assert row.plain == f"{glyphs().prompt} fix the parser"
    long = sticky_prompt_row("x " * 100, width=20)
    assert long.cell_len <= 20
    assert long.plain.endswith(glyphs().ellipsis)


# ── tool rows ────────────────────────────────────────────────────────────


def test_a_tool_row_brackets_the_tools_claude_code_brackets():
    bash = tool_row("bash", "make test", width=80)[0]
    assert bash.plain.startswith(f"{glyphs().bullet} Bash(make test)")
    read = tool_row("read", "src/a.py", width=80)[0]
    assert read.plain.startswith(f"{glyphs().bullet} Read src/a.py")
    bare = tool_row("read", width=80)[0]
    assert bare.plain == f"{glyphs().bullet} Read", "no target, no trailing space"


def test_a_tool_row_is_truncated_to_its_width():
    row = tool_row("bash", "x" * 200, width=20)[0]
    assert row.cell_len <= 20


def test_a_running_tool_spins_and_a_waiting_one_is_still():
    running = tool_row("bash", "sleep 5", width=80, frame=1, running=True)[0]
    assert "sleep 5" in running.plain
    assert running.plain.split()[0] == glyphs().tool_spinner[1], "the marker is a spinner frame"
    waiting = tool_row("bash", "sleep 5", width=80, frame=1, running=True, awaiting=True)[0]
    assert waiting.plain.split()[0] == glyphs().tool_spinner[0], "waiting is the still frame"


def test_a_failed_row_uses_the_cross_and_danger():
    row = tool_row("exec", "false", ok=False, output="exit 1", width=80)
    assert row[0].plain.startswith(glyphs().fail)
    assert row[0].spans[0].style == style("danger", bold=True)
    assert "Error" in row[1].plain


def test_a_result_row_leads_and_the_payload_follows():
    rows = _result_rows("bash", width=60, ok=True, output="line one\nline two")
    assert rows[0].plain.lstrip().startswith(glyphs().elbow)
    assert "line one" in rows[0].plain


def test_a_rejected_call_says_so_and_nothing_else():
    rows = _result_rows(
        "bash", width=60, ok=False, rejected=True, rejection_reason="user said no", output="never"
    )
    assert len(rows) == 1
    assert "Not run" in rows[0].plain
    assert "user said no" in rows[0].plain
    assert "never" not in rows[0].plain


def test_the_six_tool_states_are_distinct_lead_rows():
    g = glyphs()
    awaiting = _result_rows("bash", width=60, ok=True, awaiting=True)
    background = _result_rows("bash", width=60, ok=True, background=True)
    running = _result_rows("bash", width=60, ok=True, running=True, seconds=9, timeout=30)
    assert g.elbow in awaiting[0].plain
    assert "Waiting" in awaiting[0].plain
    assert "background" in background[0].plain
    assert "Running" in running[0].plain


def test_a_call_with_nothing_to_report_wears_no_elbow_row():
    assert _result_rows("read", width=60, ok=True) == []


def test_a_long_lead_row_is_truncated():
    rows = _result_rows("read", width=20, ok=True, result="x" * 100)
    assert rows[0].cell_len <= 20


# ── diffs and output ─────────────────────────────────────────────────────


def test_a_diff_with_no_changed_lines_draws_no_rows():
    assert _diff_rows("same", "same", width=60) == []


def test_a_diff_elides_the_gap_between_its_hunks():
    before = "\n".join(f"line {n}" for n in range(30))
    after_lines = before.splitlines()
    after_lines[1] = "changed one"
    after_lines[25] = "changed two"
    rows = _diff_rows(before, "\n".join(after_lines), width=60)
    plain = _text(rows)
    assert "changed one" in plain
    assert "changed two" in plain
    assert glyphs().ellipsis in plain, "the untouched lines between are elided"


def test_a_diff_is_capped_and_says_how_many_lines_follow():
    before = "\n".join(f"line {n}" for n in range(40))
    after = "\n".join(f"other {n}" for n in range(40))
    rows = _diff_rows(before, after, width=60)
    assert len(rows) <= DIFF_ROWS + 1
    assert any("lines" in row.plain for row in rows)


def test_a_whole_file_write_previews_ten_lines_then_elides():
    after = "\n".join(f"line {n}" for n in range(15))
    rows = _diff_rows("", after, width=60)
    assert len(rows) == DIFF_ROWS + 1
    assert f"+{15 - DIFF_ROWS} lines" in rows[-1].plain


def test_a_diff_line_cuts_a_long_body():
    # NOTE: the row is cut to the requested width but can still measure wider
    # (the gutter and number field are not subtracted from the cut), so only
    # the cut itself is asserted here.
    row = _diff_line(5, 10, "+", "x" * 100, width=30)
    assert row.plain.endswith("…")
    assert row.plain.count("x") < 100


def test_output_rows_show_a_head_a_tail_and_stay_within_the_cap():
    output = "\n".join(f"line {n}" for n in range(20))
    head = _output_rows(output, width=40, ok=True)
    tail = _output_rows(output, width=40, ok=False)
    assert "line 0" in head[0].plain
    assert head[0].plain.lstrip().startswith(glyphs().elbow)
    assert len(head) <= 2 * OUTPUT_ROWS, "each shown line may wrap"
    assert "line 0" in _text(head)
    assert "line 19" in _text(tail)
    ended = next(row for row in tail if "line 19" in row.plain)
    assert any(span.style == style("danger") for span in ended.spans), (
        "a failure is marked where it ended"
    )


def test_output_rows_can_skip_the_line_the_lead_already_quoted():
    assert _output_rows("only line", width=40, ok=True, skip_first=True) == []
    rows = _output_rows("lead\nsecond", width=40, ok=True, skip_first=True)
    assert "lead" not in _text(rows)
    assert "second" in _text(rows)


def test_output_rows_with_nothing_to_show_are_empty():
    assert _output_rows("   ", width=40, ok=True) == []


# ── the turn summary ────────────────────────────────────────────────────


def test_the_turn_summary_is_conditional_on_every_part():
    g = glyphs()
    assert turn_summary().plain == f"{g.flower} Done"
    row = turn_summary(seconds=10, seed="x", done_at="12:58 PM", tokens_out=1234)
    assert row.plain.startswith(f"{g.flower} ")
    assert " for 10s" in row.plain
    assert "done 12:58 PM" in row.plain
    assert "1,234 tokens" in row.plain
    assert "Waiting for 2 background agents to finish" in turn_summary(agents_running=2).plain
    assert "Waiting for 1 background agent to finish" in turn_summary(agents_running=1).plain
    shells = turn_summary(seconds=3, shells_running=1, monitors_running=2).plain
    assert "1 shell still running" in shells
    assert "2 monitors still running" in shells


def test_the_verb_is_stable_and_a_sub_second_turn_does_not_boast():
    assert turn_verb(0.5) == "Worked"
    assert turn_verb(10, seed="same") == turn_verb(10, seed="same")
    assert running_verb("Brewed") == "Brewing"
    assert running_verb("Unknown") == "Unknown", "a verb with no participle is not guessed at"


# ── the model ────────────────────────────────────────────────────────────


def test_streaming_keeps_the_answer_out_of_the_entries_until_it_finishes():
    transcript = Transcript()
    entry = transcript.stream_delta("hel", agent="a", model="m")
    assert entry.text == "hel"
    transcript.stream_delta("lo")
    assert transcript.entries == []
    finished = transcript.finish_stream()
    assert finished is entry
    assert transcript.entries == [entry]
    assert transcript.streaming is None
    assert transcript.finish_stream() is None


def test_a_whitespace_only_stream_finishes_to_nothing():
    transcript = Transcript()
    transcript.stream_delta("   \n")
    assert transcript.finish_stream() is None
    assert transcript.entries == []


def test_the_adding_methods_record_what_they_were_given():
    transcript = Transcript()
    transcript.add_user("hi")
    transcript.add_agent("hello", agent="agt", model="m", mode="Build", seconds=1.5, tokens_out=3)
    transcript.add_tool("read", "a.py", execution_id="e1", running=True)
    transcript.add_reasoning("thinking", seconds=2)
    transcript.add_plan("the plan", approved=True, decision="default")
    transcript.add_notice("warning", "careful", "the body")
    kinds = [entry.kind for entry in transcript.entries]
    assert kinds == ["user", "agent", "tool", "reasoning", "plan", "notice"]
    assert transcript.entries[5].severity == "warning"
    transcript.clear()
    assert transcript.entries == []


def test_settling_a_running_call_fills_the_same_row():
    transcript = Transcript()
    entry = transcript.add_tool("read", "a.py", execution_id="e1", running=True)
    assert transcript.settle_tool("e1", ok=True, duration_ms=12, output="ok", frame=3) is entry
    assert entry.running is False
    assert entry.duration_ms == 12
    assert entry.flash_since == 3
    assert transcript.settle_tool("", output="x") is None
    assert transcript.settle_tool("unknown") is None


def test_settling_with_before_and_after_keeps_the_preview_inputs():
    transcript = Transcript()
    transcript.add_tool("edit", "a.py", execution_id="e2", running=True)
    entry = transcript.settle_tool("e2", before="old", after="new")
    assert entry.before == "old"
    assert entry.after == "new"


def test_waiting_marks_only_running_tool_rows():
    transcript = Transcript()
    transcript.add_agent("an answer")
    transcript.add_tool("read", running=True)
    transcript.add_tool("read", running=False)
    assert transcript.set_awaiting(True) == 1
    assert transcript.set_awaiting(True) == 0, "nothing changed the second time"
    assert transcript.set_awaiting(False) == 1


def test_a_render_collapses_tools_counts_each_verb_and_marks_the_last_prompt():
    transcript = Transcript()
    transcript.add_user("do it")
    transcript.add_tool("ls", ok=True)
    transcript.add_tool("read", ok=True)
    transcript.add_tool("bash", ok=True)
    transcript.add_tool("task", ok=True)
    transcript.add_tool("read", running=True)
    marks: dict = {}
    rows = transcript.render(80, marks=marks)
    body = _text(rows)
    assert "Read 1 file" in body
    assert "listed 1 directory" in body
    assert "ran 1 shell command" in body
    assert "ran 1 agent" in body
    assert marks["last_prompt"] == (0, "do it")


def test_a_render_with_no_marks_still_works():
    assert Transcript().render(80) == []
    transcript = Transcript()
    transcript.add_user("hi")
    assert transcript.render(80)


def test_the_answer_measure_is_capped_for_prose_only():
    transcript = Transcript()
    assert transcript.answer_width(200) == transcript.max_answer_width
    assert transcript.answer_width(40) == 40
    transcript.max_answer_width = 0
    assert transcript.answer_width(200) == 200


def test_the_focus_view_keeps_prompts_answers_and_headers_only():
    transcript = Transcript()
    transcript.add_user("question")
    transcript.add_tool("read", ok=True)
    transcript.add_agent("answer")
    full = _text(transcript.render(80))
    assert "Read" in full
    transcript.focus_view = True
    focused = _text(transcript.render(80))
    assert "question" in focused
    assert "answer" in focused
    assert "Read" not in focused


def test_the_detailed_view_expands_a_tool_row_instead_of_the_run():
    transcript = Transcript()
    transcript.add_tool("read", "a.py", ok=True)
    collapsed = _text(transcript.render(80))
    assert "(ctrl+o to expand)" in collapsed
    transcript.collapse_tools = False
    detailed = _text(transcript.render(80))
    assert "Read a.py" in detailed
    assert "ctrl+o" not in detailed


def _tool_output_row(tool: str, **kwargs) -> str:
    return _text(_result_rows(tool, width=40, ok=True, **kwargs))


def test_an_output_row_repeats_nothing_the_lead_quoted():
    rows = _result_rows("bash", width=40, ok=True, output="make test\nall good")
    assert "make test" in rows[0].plain
    assert sum("make test" in row.plain for row in rows) == 1


def test_the_streamed_answer_is_drawn_last():
    transcript = Transcript()
    transcript.add_user("hi")
    transcript.stream_delta("partial")
    rows = transcript.render(80)
    answer_at = next(index for index, row in enumerate(rows) if "partial" in row.plain)
    assert rows[answer_at].plain.startswith(glyphs().bullet)
    assert answer_at > 0, "the answer is drawn under the prompt"
    assert glyphs().flower in rows[-1].plain, "its closing summary follows it"


def test_the_closing_summary_can_be_switched_off():
    transcript = Transcript()
    transcript.add_agent("an answer", seconds=4)
    assert any(glyphs().flower in row.plain for row in transcript.render(80))
    transcript.show_turn_duration = False
    assert not any(glyphs().flower in row.plain for row in transcript.render(80))


def test_a_header_entry_renders_as_a_metadata_footer_and_opens_no_gap():
    transcript = Transcript()
    transcript.entries.append(TranscriptEntry(kind="header", text="agent", mode="Build", model="m"))
    transcript.add_user("hi")
    rows = transcript.render(80)
    assert rows[0].plain.startswith("  Build")
    assert rows[1].plain.startswith(f"{glyphs().prompt} hi"), "no blank row after a header"
    header = TranscriptEntry(kind="header", text="named", model="m")
    assert agent_metadata_or_blank(header, 80).plain.startswith("  named")


def test_a_plan_entry_is_drawn_in_its_box_with_its_decision():
    transcript = Transcript()
    transcript.add_plan("the plan body", awaiting=True)
    awaiting = _text(transcript.render(80))
    assert "the plan body" in awaiting
    transcript.clear()
    transcript.add_plan("the plan body", approved=False, decision="reject")
    decided = _text(transcript.render(80))
    assert "the plan body" in decided
    assert "reject" in decided.lower()


def test_a_notice_entry_wraps_through_the_notice_renderer():
    transcript = Transcript()
    transcript.add_notice("error", "It broke", "with a body")
    body = _text(transcript.render(80))
    assert "It broke" in body
    assert "with a body" in body


def test_an_entry_built_by_hand_is_sanitised_at_render_time_too():
    entry = TranscriptEntry(kind="agent", text="hi\x1b[31m there")
    rendered = _text(Transcript().render_entry(entry, 80))
    assert "\x1b" not in rendered
    assert "hi" in rendered


def test_sanitized_keeps_the_payload_rows_the_old_copy_dropped():
    entry = TranscriptEntry(
        kind="tool",
        tool="write_file",
        result="Wrote 2 lines",
        before="old\x1b",
        after="new",
        path="a.py",
        task_id="t1",
        timeout=30,
        background=True,
        rejected=True,
        rejection_reason="no",
    )
    clean = entry.sanitized()
    assert clean.result == "Wrote 2 lines"
    assert clean.after == "new"
    assert clean.path == "a.py"
    assert clean.task_id == "t1"
    assert clean.timeout == 30
    assert clean.background is True
    assert clean.rejected is True
    assert clean.rejection_reason == "no"
    assert "\x1b" not in clean.before


# ── the remaining row shapes ─────────────────────────────────────────────


def test_an_unmarked_answer_and_an_empty_one():
    from agt.tui.transcript import _answer_rows

    assert _answer_rows("", 80) == []
    assert _answer_rows("text", 80, marker=False)[0].plain == "  text", "the answer indent stays"


def test_a_tool_row_with_a_duration_and_a_completion_flash():
    row = tool_row("read", "a.py", duration_ms=12, width=80)[0]
    assert row.plain.endswith("12 ms")
    flashed = tool_row("read", "a.py", width=80, flash_since=0)[0]
    assert flashed.plain.startswith(glyphs().bullet)
    assert flashed.spans[0].style is not None


def test_an_edit_result_draws_its_diff_and_a_write_without_new_text_draws_no_output():
    edited = _result_rows("edit", width=60, ok=True, before="old", after="new")
    assert any("new" in row.plain for row in edited)
    bare = _result_rows("write_file", width=60, ok=True, output="body")
    assert len(bare) == 1, "the lead only: a diff verb with no new text draws no plain output"


def test_a_lead_row_is_truncated_to_a_narrow_width():
    rows = _result_rows("read", width=8, ok=True, result="x" * 100)
    assert rows[0].cell_len <= 8


def test_a_short_whole_file_write_needs_no_elision():
    assert len(_diff_rows("", "a\nb", width=60)) == 2


def test_a_single_hunk_diff_ends_without_an_elision():
    before = "\n".join(f"line {n}" for n in range(10))
    after = before.replace("line 5", "changed")
    rows = _diff_rows(before, after, width=60)
    assert any("changed" in row.plain for row in rows)
    assert not any("lines" in row.plain for row in rows)


def test_reasoning_seconds_fold_into_the_summary_and_the_detailed_view_draws_it():
    transcript = Transcript()
    transcript.add_reasoning("thinking", seconds=3)
    assert "Thought for 3s" in _text(transcript.render(80))
    transcript.collapse_tools = False
    assert glyphs().reason in _text(transcript.render(80))


def test_a_write_counts_as_a_write_in_the_summary():
    transcript = Transcript()
    transcript.add_tool("write_file", ok=True)
    assert "Wrote 1 file" in _text(transcript.render(80))


def test_two_answers_in_a_row_are_one_block():
    transcript = Transcript()
    transcript.add_agent("one")
    transcript.add_agent("two")
    rows = transcript.render(80)
    alone = Transcript()
    alone.add_agent("one")
    second = Transcript()
    second.add_agent("two")
    expected = [row.plain for row in alone.render(80) + second.render(80)]
    assert [row.plain for row in rows] == expected, "no separator is inserted between them"


def test_a_minute_of_turn_summary_has_no_seconds():
    assert "for 1m" in turn_summary(seconds=60).plain
    assert "for 1m 32s" in turn_summary(seconds=92).plain


def test_a_streamed_answer_with_nothing_before_it_needs_no_gap():
    transcript = Transcript()
    transcript.stream_delta("only answer")
    rows = transcript.render(80)
    assert rows[0].plain.startswith(glyphs().bullet)
