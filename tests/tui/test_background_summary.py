"""End-to-end check of the coordinator plumbing for BG-01's turn-summary tail."""

from __future__ import annotations

from agt.tui.items import fill_transcript
from agt.tui.transcript import Transcript


def _items(shells: int, monitors: int = 0) -> list[dict]:
    return [
        {"id": "i1", "kind": "user", "content": "run it in the background", "turn_id": "t1", "payload": {}},
        {
            "id": "i2",
            "kind": "assistant",
            "content": "Started it.",
            "role": "assistant",
            "turn_id": "t1",
            "agent_id": "a1",
            "payload": {"model": "gpt-6-luna", "usage": {"output_tokens": 13}},
        },
        {
            "id": "i3",
            "kind": "turn_summary",
            "content": "",
            "turn_id": "t1",
            "created_at": "2026-12-04T12:58:00Z",
            "payload": {
                "duration_ms": 2000,
                "stop_reason": "end_turn",
                "output_tokens": 13,
                "still_running": shells + monitors,
                "shells_still_running": shells,
                "monitors_still_running": monitors,
            },
        },
    ]


def test_the_closing_line_names_a_shell_still_running() -> None:
    transcript = Transcript()
    fill_transcript(transcript, _items(1), agents={"a1": {"name": "root"}})
    rows = transcript.render(100)
    text = "\n".join(row.plain for row in rows)
    assert "1 shell still running" in text


def test_nothing_running_leaves_the_line_alone() -> None:
    transcript = Transcript()
    fill_transcript(transcript, _items(0), agents={"a1": {"name": "root"}})
    text = "\n".join(row.plain for row in transcript.render(100))
    assert "shell" not in text
