"""A transcript rebuilt from the item log must keep its tool rows.

The live stream adds rows as tool events arrive, then the turn ends and the page
refetches the items to pick up the durable answer. That rebuild used to clear the
transcript and re-add only the *spoken* items, so every tool row vanished one
refetch after it appeared — and with it the `+ ran 1 command` summary, which is
how the user noticed ("the collapsed tool-run line is missing").
"""

from __future__ import annotations

from agt.tui.items import calls_between, fill_transcript, tool_results_by_id
from agt.tui.transcript import Transcript

ITEMS = [
    {"id": "1", "kind": "user", "role": "user", "content": "run sleep 3", "payload": {}, "seq": 7},
    {
        "id": "2",
        "kind": "tool_use",
        "role": "assistant",
        "content": "Bash",
        "payload": {"tool": "Bash", "input": {"command": "sleep 3"}, "tool_use_id": "t1"},
        "seq": 8,
    },
    {
        "id": "3",
        "kind": "tool_result",
        "role": "tool",
        "content": "(no output)",
        "payload": {"tool": "Bash", "tool_use_id": "t1", "is_error": False},
        "seq": 9,
    },
    {
        "id": "4",
        "kind": "assistant",
        "role": "assistant",
        "content": "Done.",
        "payload": {"model": "m", "usage": {"output_tokens": 3}},
        "seq": 10,
    },
    {
        "id": "5",
        "kind": "turn_summary",
        "content": "",
        "payload": {"duration_ms": 47715},
        "turn_id": "T",
        "seq": 11,
    },
]


def _built(items=None, **kwargs) -> list[str]:
    transcript = Transcript()
    fill_transcript(transcript, items or ITEMS, agents={}, mode="manual", **kwargs)
    return [row.plain for row in transcript.render(80)]


def test_a_rebuild_keeps_the_tool_row() -> None:
    rows = _built()
    # Claude Code's collapsed run wears no bullet: the measured capture reads
    # ``  Ran 1 shell command`` (two leading spaces), not ``● Ran 1 …``. The
    # point of this test is that the row survives the rebuild, so it names the
    # words and forbids the glyph the reference does not draw.
    assert any(row.strip().startswith("Ran 1 shell command") for row in rows), rows
    assert not any(row.startswith("● Ran 1 shell command") for row in rows), rows


def test_the_answer_and_the_duration_survive_the_rebuild() -> None:
    rows = "".join(_built())
    assert "Done." in rows
    assert "✻" in rows and "47715" not in rows


def test_the_result_decides_success_and_the_input_decides_the_summary() -> None:
    transcript = Transcript()
    transcript.collapse_tools = False
    fill_transcript(transcript, ITEMS, agents={}, mode="manual")
    tools = [entry for entry in transcript.entries if entry.kind == "tool"]
    assert len(tools) == 1
    assert tools[0].tool == "Bash"
    assert tools[0].args == "sleep 3"
    assert tools[0].ok is True


def test_a_failed_result_draws_a_failed_row() -> None:
    items = [dict(ITEMS[0]), dict(ITEMS[1]), dict(ITEMS[2])]
    items[2]["payload"] = {"tool": "Bash", "tool_use_id": "t1", "is_error": True}
    items[2]["content"] = "exit 1"
    transcript = Transcript()
    fill_transcript(transcript, items, agents={}, mode="manual")
    tools = [entry for entry in transcript.entries if entry.kind == "tool"]
    assert tools and tools[0].ok is False
    assert tools[0].output == "exit 1"


def test_tool_rows_are_drawn_between_the_prompt_and_its_answer() -> None:
    transcript = Transcript()
    fill_transcript(transcript, ITEMS, agents={}, mode="manual")
    kinds = [entry.kind for entry in transcript.entries]
    assert kinds.index("user") < kinds.index("tool") < kinds.index("agent")


def test_focus_view_still_hides_them_after_a_rebuild() -> None:
    transcript = Transcript()
    transcript.focus_view = True
    fill_transcript(transcript, ITEMS, agents={}, mode="manual")
    rows = "".join(row.plain for row in transcript.render(80))
    assert "ran 1 command" not in rows
    assert "Done." in rows


def test_calls_between_windows_by_seq() -> None:
    calls = calls_between(ITEMS, 7, 10)
    assert [call["id"] for call in calls] == ["2"]
    assert calls_between(ITEMS, 10, 12) == []


def test_results_are_indexed_by_use_id() -> None:
    assert set(tool_results_by_id(ITEMS)) == {"t1"}
