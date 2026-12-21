"""Claude Code's ``⎿`` vocabulary (REND-06).

The reference strings are taken from
``claude-code-parity/docs/cc-parity/captures/tui/16-edit-write-bash-results.txt``
and ``19-*``/``20-*`` for the running and background states: ``● Update(calc.py)``
over ``⎿  Added 4 lines`` and a numbered diff, ``● Write(scratch.txt)`` over
``⎿  Wrote 3 lines to scratch.txt``, ``● Bash(make test)`` over the command's own
output, ``⎿  Error: Exit code 2`` for a failure, ``⎿  Waiting…`` while a request
is open, ``⎿  Running… (9s · timeout 30s)`` while a timed command runs,
``⎿  Running in the background (↓ to manage)`` and ``⎿  Not run · rejected``.

Every string here is asserted literally: the point of the row is that it says
what Claude Code says, so a test that accepted a synonym would not test it.
"""

from __future__ import annotations

import pytest

from agt.tui.tool_result import (
    RESULT_GAP,
    RESULT_INDENT,
    background_line,
    error_line,
    plural_lines,
    rejected_line,
    result_summary,
    running_line,
    waiting_line,
)
from agt.tui.transcript import tool_row

# ── the six states ───────────────────────────────────────────────────────────


def test_write_says_wrote_n_lines_to_the_file() -> None:
    """Capture 16: ``⎿  Wrote 3 lines to scratch.txt``."""
    line = result_summary(
        "Write",
        output="Wrote 3 lines to scratch.txt",
        after="one\ntwo\nthree\n",
        path="scratch.txt",
    )
    assert line == "Wrote 3 lines to scratch.txt"


def test_write_of_an_existing_file_says_updated() -> None:
    line = result_summary("Write", output="Updated 2 lines to notes.md", path="notes.md")
    assert line == "Updated 2 lines to notes.md"


def test_an_edit_says_added_n_lines() -> None:
    """Capture 16: ``● Update(calc.py)`` over ``⎿  Added 4 lines``."""
    before = "a = 1\nb = 2\n"
    after = "a = 1\ndef mod(a, b):\n    return a % b\n\n\nb = 2\n"
    assert result_summary("Edit", before=before, after=after, path="calc.py") == "Added 4 lines"


def test_an_edit_with_no_added_lines_still_names_the_file() -> None:
    """A removal adds nothing, so counting lines would say ``Added 0 lines``."""
    line = result_summary("Edit", before="a\nb\n", after="a\n", path="calc.py")
    assert line == "Updated calc.py"


def test_a_shell_call_shows_the_first_line_of_its_output() -> None:
    """Capture 16: ``● Bash(make test)`` over ``⎿  python3 calc.py``."""
    assert result_summary("Bash", output="python3 calc.py\n5 4 16 3.0\n") == "python3 calc.py"


def test_a_silent_command_says_so() -> None:
    assert result_summary("Bash", output="") == "(no output)"
    assert result_summary("Bash", output="(no output)") == "(no output)"


def test_a_failure_is_prefixed_with_error() -> None:
    """Capture 16: ``⎿  Error: Exit code 2``."""
    assert error_line("Exit code 2") == "Error: Exit code 2"
    assert result_summary("Bash", ok=False, output="Exit code 2") == "Error: Exit code 2"


def test_a_failure_that_already_reads_as_an_error_is_not_prefixed_twice() -> None:
    assert error_line("Error: exit code 1") == "Error: exit code 1"


def test_a_failure_with_no_output_still_says_something() -> None:
    assert error_line("") == "Error: the tool failed"


def test_a_read_call_has_nothing_to_summarise() -> None:
    """``● Read`` wears no ``⎿`` row in the reference: no state, no line."""
    rows = tool_row("Read", "src/a.py", duration_ms=12, width=70)
    assert len(rows) == 1
    assert rows[0].plain.startswith("● Read src/a.py")


def test_waiting_says_waiting() -> None:
    assert waiting_line() == "Waiting…"


def test_a_timed_command_says_its_clock_and_its_timeout() -> None:
    """Capture 06: ``⎿  Running… (9s · timeout 30s)``."""
    assert running_line(seconds=9, timeout=30) == "Running… (9s · timeout 30s)"


def test_a_running_command_with_no_deadline_is_just_running() -> None:
    assert running_line() == "Running…"
    assert running_line(seconds=0) == "Running… (0s)"


def test_background_says_where_to_find_it() -> None:
    assert background_line() == "Running in the background (↓ to manage)"


def test_rejected_says_not_run() -> None:
    assert rejected_line() == "Not run · rejected"


def test_rejected_keeps_the_reason_the_daemon_gave() -> None:
    """Capture: ``⎿  Not run · auto mode's check had no usable answer``."""
    assert rejected_line("auto mode's check had no usable answer") == (
        "Not run · auto mode's check had no usable answer"
    )


def test_one_line_is_singular() -> None:
    assert plural_lines(1) == "1 line"
    assert plural_lines(0) == "0 lines"
    assert plural_lines(4) == "4 lines"


# ── the rendered block ───────────────────────────────────────────────────────


def test_the_result_row_is_indented_and_led_by_the_elbow() -> None:
    """Capture 16's gutter, byte for byte: two columns, ``⎿``, one space."""
    from agt.tui.theme import glyphs

    rows = tool_row("Write", "scratch.txt", output="Wrote 3 lines to scratch.txt", width=70)
    assert rows[0].plain == "● Write(scratch.txt)"
    assert rows[1].plain == f"{RESULT_INDENT}{glyphs().elbow}{RESULT_GAP}Wrote 3 lines to scratch.txt"


def test_an_update_draws_a_numbered_diff_with_three_lines_of_context() -> None:
    """Capture 16: ``16 +def mod(a, b):`` with three lines either side."""
    before = "\n".join(f"line {n}" for n in range(1, 11)) + "\n"
    after = "\n".join(
        ["line 1", "line 2", "line 3", "added one", "added two", *[f"line {n}" for n in range(4, 11)]]
    ) + "\n"
    rows = [row.plain for row in tool_row("Edit", "calc.py", before=before, after=after, width=80)]
    assert rows[0].startswith("● Update(calc.py)")
    assert rows[1] == f"{RESULT_INDENT}⎿ Added 2 lines"
    diff = rows[2:]
    # Three lines of context before the change, the change itself, then context.
    # Claude Code's columns, measured 2026-12-07: the number is right-aligned in
    # its field, then one space, then the text (an unmarked line has no marker
    # cell, so nothing sits between the space and the text).
    assert diff[0] == "       1 line 1"
    assert diff[1].endswith("2 line 2")
    assert diff[2].endswith("3 line 3")
    assert diff[3].endswith("4 +added one")
    assert diff[4].endswith("5 +added two")
    assert diff[5].endswith("6 line 4")
    assert all(row.startswith(" " * 5) for row in diff)


def test_a_write_with_no_before_draws_every_line_it_wrote() -> None:
    rows = [
        row.plain
        for row in tool_row("Write", "scratch.txt", after="a\nb\n", output="Wrote 2 lines", width=70)
    ]
    assert rows[1] == f"{RESULT_INDENT}⎿ Wrote 2 lines"
    # ``'       1 a'``: five columns of gutter, the number in its field, a
    # space, then the line -- the live 2026-12-07 ``Write`` capture.
    assert rows[2] == "       1 a"
    assert rows[3] == "       2 b"


def test_a_long_diff_is_cut_with_an_elision() -> None:
    """One edit must not fill the screen: the cap says how much is left."""
    after = "\n".join(f"line {n}" for n in range(1, 30)) + "\n"
    rows = [row.plain for row in tool_row("Write", "big.txt", after=after, width=70)]
    assert any(row.endswith("… +19 lines") for row in rows), rows
    # Ten lines of content, then the elision: the live capture of a 15-line
    # Write showed ten and ``     … +5 lines``.
    assert len(rows) <= 2 + 10 + 1


def test_running_row_carries_the_clock_and_the_timeout() -> None:
    # A running call has no duration yet (REND-18), so the clock comes from the
    # timeout and the elapsed span the page passes in.
    rows = tool_row("Bash", "make slow", running=True, timeout=30, width=70)
    assert rows[0].plain.startswith("● Bash(make slow)")
    assert rows[1].plain.startswith(f"{RESULT_INDENT}⎿ Running… (")
    assert rows[1].plain == f"{RESULT_INDENT}⎿ Running… (timeout 30s)"


def test_a_waiting_row_says_waiting_not_running() -> None:
    """Both look alike on screen and mean opposite things (REND-18)."""
    rows = tool_row("Bash", "rm -rf build", running=True, awaiting=True, width=70)
    assert rows[1].plain == f"{RESULT_INDENT}⎿ Waiting…"


def test_a_backgrounded_row_says_where_to_manage_it() -> None:
    rows = tool_row("Bash", "serve", background=True, width=70)
    assert rows[1].plain == f"{RESULT_INDENT}⎿ Running in the background (↓ to manage)"


def test_a_rejected_row_says_not_run_and_shows_no_output() -> None:
    """Drawing the output of a call that never ran would invent work."""
    rows = tool_row("Bash", "rm -rf build", ok=False, rejected=True, rejection_reason="", output="boom", width=70)
    assert [row.plain for row in rows] == [
        "✗ Bash(rm -rf build)",
        f"{RESULT_INDENT}⎿ Not run · rejected",
    ]


def test_which_tools_bracket_their_argument() -> None:
    """A command or a changed path is bracketed; a read path is not."""
    assert tool_row("Bash", "make test", width=40)[0].plain == "● Bash(make test)"
    assert tool_row("Edit", "calc.py", width=40)[0].plain == "● Update(calc.py)"
    assert tool_row("Write", "scratch.txt", width=40)[0].plain == "● Write(scratch.txt)"
    assert tool_row("Read", "src/a.py", width=40)[0].plain == "● Read src/a.py"
    assert tool_row("Grep", "TODO", width=40)[0].plain == "● Search TODO"


@pytest.mark.parametrize(
    ("tool", "verb"),
    [("edit", "Update"), ("edit_file", "Update"), ("write_file", "Write"), ("bash", "Bash")],
)
def test_the_daemons_own_tool_names_reach_the_same_verbs(tool: str, verb: str) -> None:
    """The daemon's names (``edit_file``) and Claude Code's (``Edit``) must agree."""
    assert tool_row(tool, "x.py", width=40)[0].plain.startswith(f"● {verb}")


# ── Claude Code's own tools: Monitor, Skill, CronCreate, Task (REND-16) ─────


def test_a_monitor_row_names_the_task_it_started() -> None:
    """The documented row (``claude-code-monitor.md`` U1): the id, then the deadline."""
    rows = [row.plain for row in tool_row("Monitor", "watch the build", task_id="mon_ab12", timeout=60, width=80)]
    assert rows == [
        "● Monitor(watch the build)",
        f"{RESULT_INDENT}⎿ Monitor started · task mon_ab12 · timeout 1m",
    ]


def test_a_monitor_with_no_deadline_says_only_what_it_knows() -> None:
    rows = [row.plain for row in tool_row("Monitor", "watch", task_id="mon_9", width=70)]
    assert rows[1] == f"{RESULT_INDENT}⎿ Monitor started · task mon_9"


def test_a_monitors_own_result_text_wins_over_the_composed_one() -> None:
    """The daemon's sentence is the truth; the row must not paraphrase it."""
    from agt.tui.tool_result import monitor_line

    said = "Monitor started · task mon_7 · exit 0"
    assert monitor_line(said) == said


def test_a_skill_row_says_loaded() -> None:
    rows = [row.plain for row in tool_row("Skill", "pdf", output="Loaded skill", width=70)]
    assert rows == ["● Skill(pdf)", f"{RESULT_INDENT}⎿ Loaded skill"]


def test_a_cron_row_names_the_entry_it_scheduled() -> None:
    rows = [row.plain for row in tool_row("CronCreate", "*/5 * * * *: check the deploy", output="Scheduled cron_1", width=90)]
    assert rows[0] == "● CronCreate(*/5 * * * *: check the deploy)"
    assert rows[1] == f"{RESULT_INDENT}⎿ Scheduled cron_1"


def test_a_background_subagent_row_says_where_to_manage_it() -> None:
    """Claude Code draws no empty result row for a task that is still running."""
    from agt.tui.tool_result import task_line

    assert task_line("", status="running") == "Backgrounded agent (↓ to manage · ctrl+o to expand)"
    assert task_line("the answer") == "the answer"


def test_a_deadline_is_written_the_way_claude_code_writes_it() -> None:
    from agt.tui.tool_result import monitor_line

    assert monitor_line(task_id="m", timeout=60).endswith("timeout 1m")
    assert monitor_line(task_id="m", timeout=30).endswith("timeout 30s")
    assert monitor_line(task_id="m", timeout=90).endswith("timeout 90s")
    assert "timeout" not in monitor_line(task_id="m")


def test_the_new_tools_are_bracketed_like_claude_code() -> None:
    for tool, word in (
        ("Monitor", "Monitor"),
        ("Skill", "Skill"),
        ("CronCreate", "CronCreate"),
        ("Task", "Task"),
    ):
        assert tool_row(tool, "arg", width=60)[0].plain == f"● {word}(arg)"


def test_first_line_cut_uses_terminal_cells_for_cjk():
    from rich.cells import cell_len

    from agt.tui.tool_result import first_line_cut

    result = first_line_cut("界界界界界", width=7)
    assert result == "界界界…"
    assert cell_len(result) <= 7


def test_first_line_cut_keeps_emoji_graphemes_whole():
    from agt.tui.tool_result import first_line_cut

    family = "👨‍👩‍👧‍👦"
    assert first_line_cut(f"x{family}yz", width=3) == "x…"


def test_a_truncated_shell_result_says_how_much_is_missing_and_the_key() -> None:
    """REND-07: ``… +N lines (ctrl+o to expand)``, as the reference draws it.

    The cap is six rows; without the elision row a reader sees six lines and
    has no way to know the command printed more.
    """
    output = "\n".join(f"row {n}" for n in range(1, 13))
    rows = [row.plain for row in tool_row("Bash", "seq 12", output=output, width=70)]
    assert any(
        row.strip().startswith("… +") and row.endswith("(ctrl+o to expand)") for row in rows
    ), rows
    elision = next(row for row in rows if "ctrl+o to expand" in row)
    # Twelve lines, the first quoted by the lead row and six drawn: five left.
    assert "+5 lines" in elision
