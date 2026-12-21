"""A collapsed tool run says what the turn *did*, not how often it called out.

Claude Code's transcript reports ``Thought for 13s``, then the calls; the
collapse line the reference shows for a run is a description of the work. The
old line was a bare count (``+ 1 command``), which told a user nothing about
whether the agent read, wrote or ran anything — the three things that differ in
consequence.

The vocabulary and order are the reference's own
(``claude-code-parity/docs/cc-parity/research/tool-groups.md`` §5): a shell call
is a *shell command*, the reasoning span leads, the parts are joined with
``", "``, only the first part is capitalised, and the row has no closing period
(no stored capture of this row ends with one).
"""

from __future__ import annotations

from agt.tui.transcript import Transcript, summary_row


def _rows(transcript: Transcript, width: int = 100) -> list[str]:
    return [row.plain for row in transcript.render(width)]


def test_a_finished_group_has_no_glyph_only_a_two_column_blank():
    """The rule that separates a settled summary from a live call.

    tool-groups.md §5 spells the drawn line out: running groups carry the tool
    bullet (blinking), and a done one uses ``e(g,{minWidth:2})`` — "Done: no
    glyph, a 2-column blank". Live Claude Code v2.1.337 agrees (captures/
    live-2026-12-07, 100x32): the settled row is ``  Read 1 file`` and
    ``  Ran 1 shell command``, two spaces and no ``●``, so it lines up under the
    ``●`` tool rows while reading as a *summary* rather than another call.

    agt drew ``● `` here, which put a finished row in the same visual class as
    a tool call still in flight — the one thing the glyph is for.
    """
    row = summary_row(commands=1).plain
    assert row.startswith("  Ran"), row
    assert not row.startswith("●"), row
    # The blank is exactly two columns, so the text sits under a ``● `` row.
    assert row[2] == "R"


def test_a_running_group_is_not_drawn_as_a_summary():
    """The other half of the rule: a call in flight keeps its own row."""
    transcript = Transcript()
    transcript.add_tool("bash", "sleep 8 && echo ok", running=True)
    assert not any("Ran 1 shell command" in row for row in _rows(transcript))


def test_a_run_names_what_it_did_in_words():
    transcript = Transcript()
    transcript.add_tool("bash", "make test")
    transcript.add_tool("read_file", "src/agt/cli.py")
    transcript.add_tool("read_file", "src/agt/config/models.py")
    transcript.add_tool("write_file", "notes.md")
    lines = [line for line in _rows(transcript) if line.startswith("  ")]
    assert lines, _rows(transcript)
    summary = lines[0]
    # The reference's order puts the shell clause last, so it is the one that
    # reads lowercase when there is anything before it.
    assert summary.startswith("  Read 2 files")
    assert not summary.endswith(".")
    assert "wrote 1 file" in summary
    assert "ran 1 shell command" in summary


def test_a_shell_call_is_named_a_shell_command():
    """``Ran 1 command`` claimed a generic command where the reference names it."""
    assert summary_row(commands=1).plain == "  Ran 1 shell command (ctrl+o to expand)"
    assert summary_row(commands=6).plain == "  Ran 6 shell commands (ctrl+o to expand)"


def test_a_delegated_call_is_named_an_agent_not_a_shell_command():
    """A ``Task`` call runs no shell command.

    Measured in the TUI on 2026-12-07: delegating to a subagent drew
    ``Ran 1 shell command``, which misreports the one thing a collapsed run is
    read for. The child's own prompt and answer were correct; only the summary
    lied.
    """
    assert summary_row(agents=1).plain == "  Ran 1 agent (ctrl+o to expand)"
    assert summary_row(agents=2).plain == "  Ran 2 agents (ctrl+o to expand)"
    transcript = Transcript()
    transcript.add_tool("Task", "what is 2+2")
    rows = [row.plain for row in transcript.render(80)]
    assert any(row.strip() == "Ran 1 agent (ctrl+o to expand)" for row in rows), rows
    assert not any("shell command" in row for row in rows), rows


def test_each_part_is_pluralised_on_its_own():
    transcript = Transcript()
    transcript.add_tool("bash", "true")
    transcript.add_tool("bash", "false")
    transcript.add_tool("read_file", "one.py")
    transcript.add_tool("edit_file", "two.py")
    transcript.add_tool("edit_file", "three.py")
    summary = next(line for line in _rows(transcript) if line.startswith("  "))
    assert summary.startswith("  Read 1 file")
    assert not summary.endswith(".")
    assert "wrote 2 files" in summary
    assert "ran 2 shell commands" in summary


def test_a_duration_leads_the_line_the_way_the_reference_writes_it():
    """``Thought for 7s, ran 1 shell command`` — the reference's own example."""
    row = summary_row(commands=1, seconds=7).plain
    assert row == "  Thought for 7s, ran 1 shell command (ctrl+o to expand)"


def test_the_shell_clause_is_last_and_the_first_clause_is_capitalised():
    """Order and case from the research table, not from the call order."""
    row = summary_row(commands=2, reads=3, writes=1, seconds=8).plain
    assert row == (
        "  Thought for 8s, read 3 files, wrote 1 file, ran 2 shell commands"
        " (ctrl+o to expand)"
    )


def test_a_zero_count_is_dropped_rather_than_printed():
    row = summary_row(commands=1).plain
    assert row == "  Ran 1 shell command (ctrl+o to expand)"


def test_the_expand_hint_is_dropped_when_there_is_nothing_to_expand():
    """The hint names Ctrl+O, so it is drawn only where that key expands a run."""
    assert summary_row(commands=1, expandable=False).plain == "  Ran 1 shell command"
    assert summary_row().plain == "  ", "an empty run has no hint either"


def test_a_thoughts_count_does_not_repeat_the_duration():
    """``Thought for 8s, 8 thoughts`` would say it twice."""
    row = summary_row(commands=1, thoughts=8, seconds=8).plain
    assert "Thought for 8s" in row
    assert "thoughts" not in row


def test_a_call_still_running_is_not_counted_as_done():
    """The row is past tense; a call in flight is the live tail's business.

    The live 2026-12-07 run drew ``  Ran 1 shell command`` above
    ``● Bash(sleep 8 && echo ok)`` with the command still running, which said
    the work was over while it was not.
    """
    transcript = Transcript()
    transcript.add_tool("bash", "sleep 8 && echo ok", running=True)
    rows = [row.plain for row in transcript.render(100)]
    assert not any("Ran 1 shell command" in row for row in rows), rows


def test_the_call_is_counted_once_it_finishes():
    transcript = Transcript()
    transcript.add_tool("bash", "sleep 8 && echo ok", running=True)
    entry = transcript.entries[-1]
    entry.running = False
    entry.duration_ms = 8000
    rows = [row.plain for row in transcript.render(100)]
    assert any("Ran 1 shell command" in row for row in rows), rows
