"""A collapsed tool run says what the turn *did*, not how often it called out.

Claude Code's transcript reports ``Thought for 13s``, then the calls; the
collapse line the reference shows for a run is a description of the work. The
old line was a bare count (``+ 1 command``), which told a user nothing about
whether the agent read, wrote or ran anything — the three things that differ in
consequence.
"""

from __future__ import annotations

from agt.tui.transcript import Transcript, summary_row


def _rows(transcript: Transcript, width: int = 100) -> list[str]:
    return [row.plain for row in transcript.render(width)]


def test_a_run_names_what_it_did_in_words():
    transcript = Transcript()
    transcript.add_tool("bash", "make test")
    transcript.add_tool("read_file", "src/agt/cli.py")
    transcript.add_tool("read_file", "src/agt/config/models.py")
    transcript.add_tool("write_file", "notes.md")
    lines = [line for line in _rows(transcript) if line.startswith("● ")]
    assert lines, _rows(transcript)
    summary = lines[0]
    assert summary.startswith("● Ran 1 command")
    assert summary.endswith(".")
    assert "read 2 files" in summary
    assert "wrote 1 file" in summary


def test_each_part_is_pluralised_on_its_own():
    transcript = Transcript()
    transcript.add_tool("bash", "true")
    transcript.add_tool("bash", "false")
    transcript.add_tool("read_file", "one.py")
    transcript.add_tool("edit_file", "two.py")
    transcript.add_tool("edit_file", "three.py")
    summary = next(line for line in _rows(transcript) if line.startswith("● "))
    assert summary.startswith("● Ran 2 commands") and summary.endswith(".")
    assert "read 1 file" in summary
    assert "wrote 2 files" in summary


def test_a_duration_leads_the_line_the_way_the_reference_writes_it():
    row = summary_row(commands=2, reads=3, writes=1, seconds=8).plain
    assert row.startswith("● Ran 2 commands") and row.endswith(".")
    assert row.index("Ran 2 commands") < row.index("Thought for 8s")
    assert "read 3 files" in row and "wrote 1 file" in row


def test_a_zero_count_is_dropped_rather_than_printed():
    row = summary_row(commands=1).plain
    assert row == "● Ran 1 command."


def test_a_thoughts_count_does_not_repeat_the_duration():
    """``Thought for 8s, 8 thoughts`` would say it twice."""
    row = summary_row(commands=1, thoughts=8, seconds=8).plain
    assert "Thought for 8s" in row
    assert "thoughts" not in row
