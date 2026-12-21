"""CMD-27: the Goal dialog's words and the goal row in the transcript."""

from __future__ import annotations

from agt.tui.goal_prompt import (
    compact_count,
    duration_words,
    goal_lines,
    goal_summary,
    state_token,
    state_words,
)
from agt.tui.items import fill_transcript
from agt.tui.transcript import Transcript


def test_the_summary_omits_what_was_not_measured():
    assert goal_summary({}) == ""
    assert goal_summary({"turns": 0, "tokens": 0, "elapsed_seconds": 0}) == ""
    assert goal_summary({"turns": 1}) == "1 turn"
    assert goal_summary({"turns": 2, "tokens": 1_200, "elapsed_seconds": 65}) == (
        "1m · 2 turns · 1.2k tokens"
    )


def test_counts_are_compact():
    assert compact_count(0) == "0"
    assert compact_count(999) == "999"
    assert compact_count(1_000) == "1k"
    assert compact_count(1_500) == "1.5k"
    assert compact_count(12_345) == "12.3k"
    assert compact_count(2_000_000) == "2m"


def test_durations_use_the_largest_unit():
    assert duration_words(0) == ""
    assert duration_words(59) == "59s"
    assert duration_words(60) == "1m"
    assert duration_words(7_200) == "2h"
    assert duration_words(90_000) == "1d"


def test_each_state_has_its_own_words_and_colour():
    assert state_words("met") == "✓ Goal achieved"
    assert state_token("met") == "success"
    assert state_words("blocked") == "✗ Goal blocked"
    assert state_token("blocked") == "danger"
    assert state_words("paused") == "⏸ Goal paused"
    assert state_token("paused") == "warning"
    assert "Goal active" in state_words("active")


def test_the_dialog_rows_follow_claude_codes_order():
    lines = goal_lines(
        {"condition": "the file notes.txt exists", "state": "met"},
        {"turns": 1, "tokens": 1_000, "elapsed_seconds": 60},
    )
    texts = [text for text, _token in lines]
    assert texts[0] == "Goal"
    assert texts[1] == "1m · 1 turn · 1k tokens"
    assert texts[3] == "✓ Goal achieved"
    assert texts[4] == "  the file notes.txt exists"
    assert "/goal <condition> to set another goal" in texts
    assert texts[-1] == "Esc to close"


def test_a_goal_without_stats_still_lists_state_and_condition():
    texts = [text for text, _token in goal_lines({"condition": "x", "state": "active"})]
    assert texts == [
        "Goal",
        "",
        "◎ Goal active",
        "  x",
        "",
        "/goal <condition> to set another goal",
        "",
        "Esc to close",
    ]


def test_an_achieved_goal_item_is_drawn_as_a_notice():
    transcript = Transcript()
    fill_transcript(
        transcript,
        [
            {
                "kind": "goal",
                "content": "✔ Goal achieved: ship it",
                "payload": {
                    "condition": "ship it",
                    "verdict": {"met": True, "reason": "done"},
                    "turns": 1,
                    "tokens": 1_000,
                    "elapsed_seconds": 60,
                },
            }
        ],
    )
    notices = [entry for entry in transcript.entries if entry.kind == "notice"]
    assert len(notices) == 1
    assert "Goal achieved" in notices[0].text
    assert "(1m · 1 turn · 1k tokens)" in notices[0].text
    assert notices[0].output == "ship it"


def test_a_blocked_goal_item_is_drawn_as_a_warning():
    transcript = Transcript()
    fill_transcript(
        transcript,
        [
            {
                "kind": "goal",
                "content": "Goal not met after 10 attempts: impossible",
                "payload": {"condition": "impossible", "blocked": True},
            }
        ],
    )
    notices = [entry for entry in transcript.entries if entry.kind == "notice"]
    assert len(notices) == 1
    assert "Goal blocked" in notices[0].text
    assert notices[0].severity == "warning"


def test_a_paused_goal_shows_why():
    """A pause without its reason is a dead end; the daemon recorded why."""
    texts = [
        text
        for text, _token in goal_lines(
            {"condition": "x", "state": "paused"},
            {},
            "evaluation failed 3 times: judge unavailable",
        )
    ]
    assert "  evaluation failed 3 times: judge unavailable" in texts


def test_an_active_goal_does_not_repeat_an_old_reason():
    texts = [
        text
        for text, _token in goal_lines(
            {"condition": "x", "state": "active"}, {}, "an old verdict"
        )
    ]
    assert not any("an old verdict" in text for text in texts)
