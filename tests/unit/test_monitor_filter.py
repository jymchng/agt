"""The monitor line filter (STANCE-04).

The row exists because an unfiltered monitor costs a model turn per burst. So
the tests that matter are the ones about *not* spending a turn: an unmatched
burst must produce no event, no item and no ``turn.submit``, and a burst with one
matching line must deliver only that line. Filtering after delivery would still
be a filter, and still be useless.
"""

from __future__ import annotations

import pytest

from agt.monitors.filter import compile_filter, matches

# ── the matcher ─────────────────────────────────────────────────────────────


def test_a_plain_pattern_is_a_substring() -> None:
    """``ERROR`` written by a person means the word, not a regular expression."""
    line_filter = compile_filter("ERROR")
    assert matches(line_filter, "build: ERROR: bad escape") is True
    assert matches(line_filter, "build: fine") is False


def test_a_regex_pattern_is_a_regular_expression() -> None:
    line_filter = compile_filter(r"error:\s+\w+", is_regex=True)
    assert matches(line_filter, "error:    bad") is True
    assert matches(line_filter, "error:") is False


def test_a_regex_that_does_not_compile_is_a_visible_error() -> None:
    """Silently treating it as a substring would hide the typo forever."""
    with pytest.raises(Exception, match=r"unbalanced|missing"):
        compile_filter("error: (", is_regex=True)


def test_no_pattern_means_no_filter() -> None:
    assert compile_filter(None) is None
    assert matches(None, "anything at all") is True


def test_an_empty_pattern_means_no_filter() -> None:
    """A filter of "" matches everything; claiming to filter would be a lie."""
    assert compile_filter("") is None
    assert compile_filter("   ") is None


def test_the_filter_records_which_reading_was_meant() -> None:
    """``ERROR`` and ``error:\\s+\\w+`` are not distinguishable after the fact."""
    plain = compile_filter("ERROR")
    regex = compile_filter("ERROR", is_regex=True)
    assert plain is not None and plain.is_regex is False
    assert regex is not None and regex.is_regex is True


def test_two_filters_of_the_same_pattern_are_equal() -> None:
    assert compile_filter("x") == compile_filter("x")
    assert compile_filter("x") != compile_filter("x", is_regex=True)


def test_an_empty_line_passes_only_a_filter_that_matches_it() -> None:
    assert matches(compile_filter("x"), "") is False
    assert matches(compile_filter(r"^$", is_regex=True), "") is True


# ── the manager: no turn for an unmatched burst ─────────────────────────────


class _Recorder:
    """What a monitor would emit, recorded instead."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.items: list[tuple] = []
        self.turns: list[str] = []

    async def emit(self, name: str, **payload) -> None:
        self.events.append({"name": name, **payload})

    async def append(self, *args, **kwargs) -> None:
        self.items.append((args, kwargs))

    async def submit(self, session_id, prompt, **kwargs) -> None:
        self.turns.append(prompt)


def _manager(recorder: _Recorder, record: dict):
    """A :class:`MonitorManager` whose runtime is the recorder."""
    from agt.monitors.manager import MonitorManager

    class Database:
        async def execute(self, *args, **kwargs):
            return None

    class Runtime:
        dispatcher = recorder
        items = recorder
        db = Database()

        class turn_engine:
            submit = staticmethod(recorder.submit)

    manager = MonitorManager(Runtime())
    manager.get = lambda monitor_id: _return(record)  # type: ignore[method-assign]
    return manager


async def _return(value):
    return value


@pytest.mark.asyncio
async def test_an_unmatched_burst_spends_no_turn() -> None:
    """The whole point of the row: silence costs nothing."""
    recorder = _Recorder()
    manager = _manager(recorder, {"session_id": "s1", "description": "watch", "pattern": "ERROR", "pattern_is_regex": 0})
    await manager._deliver("mon_1", ["all fine", "still fine"])
    assert recorder.events == []
    assert recorder.items == []
    assert recorder.turns == []


@pytest.mark.asyncio
async def test_only_the_matching_lines_are_delivered() -> None:
    """A burst with one match costs one turn, and carries only what matched."""
    recorder = _Recorder()
    manager = _manager(recorder, {"session_id": "s1", "description": "watch", "pattern": "ERROR", "pattern_is_regex": 0})
    await manager._deliver("mon_1", ["fine", "ERROR: boom", "fine again"])
    assert recorder.events
    assert recorder.events[0]["lines"] == ["ERROR: boom"]
    assert len(recorder.turns) == 1
    assert "ERROR: boom" in recorder.turns[0]
    assert "fine" not in recorder.turns[0]


@pytest.mark.asyncio
async def test_no_pattern_delivers_everything_as_before() -> None:
    """A monitor without a filter must behave exactly as it did."""
    recorder = _Recorder()
    manager = _manager(recorder, {"session_id": "s1", "description": "watch", "pattern": None, "pattern_is_regex": 0})
    await manager._deliver("mon_1", ["one", "two"])
    assert recorder.events[0]["lines"] == ["one", "two"]


@pytest.mark.asyncio
async def test_a_regex_filter_is_read_from_the_stored_flag() -> None:
    """The stored flag decides, so a restart filters the same way."""
    recorder = _Recorder()
    manager = _manager(
        recorder,
        {"session_id": "s1", "description": "watch", "pattern": r"^ERR", "pattern_is_regex": 1},
    )
    await manager._deliver("mon_1", ["ERR here", "an ERR later"])
    assert recorder.events[0]["lines"] == ["ERR here"]
