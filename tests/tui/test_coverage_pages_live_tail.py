"""Live-tail edges: flag parsing, a missing timeout, and empty registry answers.

``test_live_tail.py`` covers the window's grammar and the event flow. These are
the small branches it leaves: a model-supplied flag in its string/number forms,
a timeout that is not a number, feeding a non-line, checking membership, an
event with a non-dict payload, and rendering a tail that has already finished.
"""

from __future__ import annotations


def test_a_model_supplied_flag_is_read_like_the_runtime_reads_it() -> None:
    from agt.tui.live_tail import _truthy

    for value in (True, "true", " yes ", "1", "on", 1, 2.5):
        assert _truthy(value) is True, value
    for value in (False, "false", "no", 0, 0.0, None, object()):
        assert _truthy(value) is False, value


def test_a_timeout_that_is_not_a_number_falls_back_to_the_default() -> None:
    from agt.tui.live_tail import DEFAULT_TIMEOUT, _timeout_of

    assert _timeout_of({}) == DEFAULT_TIMEOUT
    assert _timeout_of({"timeout": "soon"}) == DEFAULT_TIMEOUT
    assert _timeout_of({"timeout": -5}) == 0.0
    assert _timeout_of({"timeout": "30"}) == 30.0


def test_feeding_a_non_line_is_ignored() -> None:
    from agt.tui.live_tail import LiveTail

    tail = LiveTail()
    assert tail.feed(None) is False
    assert tail.lines == []
    assert tail.feed("a line") is True
    assert tail.lines == ["a line"]


def test_the_registry_answers_membership() -> None:
    from agt.tui.live_tail import LiveTails

    tails = LiveTails()
    tails.start("exec_1", tool="Bash", command="make")
    assert "exec_1" in tails
    assert "exec_2" not in tails


def test_an_event_with_a_non_dict_payload_is_ignored() -> None:
    from agt.tui.live_tail import LiveTails

    tails = LiveTails()
    assert tails.absorb({"event_type": "tool.execution.output", "payload": "text"}) is False
    assert tails.absorb("not an envelope") is False


def test_a_backgrounded_call_opens_no_tail() -> None:
    """BG-01: the call returned at once; a live window would outlive it."""
    from agt.tui.live_tail import LiveTails

    tails = LiveTails()
    started = {
        "event_type": "tool.execution.started",
        "payload": {
            "execution_id": "exec_bg",
            "tool": "Bash",
            "args": {"command": "sleep 100", "run_in_background": True},
        },
    }
    assert tails.absorb(started) is False
    assert "exec_bg" not in tails


def test_a_finished_tail_renders_no_block() -> None:
    from agt.tui.live_tail import LiveTails

    tails = LiveTails()
    tail = tails.start("exec_1")
    tail.finish()
    assert tails.render(80) == []
    assert len(tails) == 1
    assert tails.active is False
    tails.clear()
    assert len(tails) == 0
