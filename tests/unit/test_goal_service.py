"""The goal evaluator's pure parts: verdict parsing and transcript budgeting."""

from __future__ import annotations

from agt.goals.service import (
    TRANSCRIPT_BUDGET,
    TRANSCRIPT_ITEM_CHARS,
    _parse_verdict,
    _seconds_since,
    _transcript_excerpt,
)


def test_a_plain_json_verdict_is_read():
    verdict = _parse_verdict('{"met": true, "reason": "the file exists", "next": ""}')
    assert verdict == {"met": True, "reason": "the file exists", "next": ""}


def test_a_fenced_verdict_is_read():
    verdict = _parse_verdict(
        '```json\n{"met": false, "reason": "missing", "next": "create it"}\n```'
    )
    assert verdict["met"] is False
    assert verdict["next"] == "create it"


def test_a_chatty_verdict_is_read():
    verdict = _parse_verdict(
        'Looking at the transcript, I judge: {"met": true, "reason": "done"} — thanks.'
    )
    assert verdict["met"] is True
    assert verdict["reason"] == "done"


def test_an_unparseable_answer_is_not_met_and_is_flagged():
    """A judge that rambles must not be read as agreement, nor spin silently."""
    verdict = _parse_verdict("I think it is probably fine?")
    assert verdict["met"] is False
    assert verdict["unparsed"] is True
    assert "probably fine" in verdict["reason"]


def test_json_without_met_is_unparseable():
    verdict = _parse_verdict('{"reason": "no field"}')
    assert verdict["unparsed"] is True


def test_the_transcript_excerpt_keeps_the_newest_items_within_budget():
    items = [
        {"kind": "user", "content": f"item-{index}-" + "x" * 500} for index in range(200)
    ]
    excerpt = _transcript_excerpt(items)
    assert len(excerpt) <= TRANSCRIPT_BUDGET + 100
    assert excerpt.endswith("item-199-" + "x" * 500)
    assert "item-0-" not in excerpt, "old items should be dropped first"


def test_one_huge_item_cannot_crowd_out_the_rest():
    items = [
        {"kind": "tool_result", "content": "y" * 100_000},
        {"kind": "user", "content": "the short prompt"},
    ]
    excerpt = _transcript_excerpt(items)
    assert len(excerpt) <= TRANSCRIPT_BUDGET
    assert "y" * (TRANSCRIPT_ITEM_CHARS + 1) not in excerpt
    assert "the short prompt" in excerpt


def test_an_empty_transcript_is_empty():
    assert _transcript_excerpt([]) == ""


def test_seconds_since_reads_the_daemon_timestamp():
    assert _seconds_since("") == 0.0
    assert _seconds_since("not a date") == 0.0
    assert _seconds_since("2999-01-01T00:00:00.000Z") == 0.0
    assert _seconds_since("2000-01-01T00:00:00.000Z") > 0
