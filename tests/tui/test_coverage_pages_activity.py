"""Activity page: the event table, its clock column, filter and failure paths.

The page is a thin view over ``events.history``, so the tests append real events
to the runtime's store and read the table back. The defensive branches (a page
not composed yet, a daemon that cannot answer) are exercised too: they are what
keeps a torn-down page from crashing.
"""

from __future__ import annotations

import pytest

from agt.events.models import EventEnvelope


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


async def _append(runtime, event_type: str, **kwargs) -> EventEnvelope:
    envelope = EventEnvelope(event_type=event_type, **kwargs)
    return await runtime.events_store.append(envelope)


async def _clear_events(runtime) -> None:
    """The runtime logs its own start-up events; start each case from zero."""
    await runtime.db.execute("DELETE FROM events")


def _cell_text(table, row: int, column: int) -> str:
    cell = table.get_row_at(row)[column]
    return getattr(cell, "plain", str(cell))


# ── the clock column ────────────────────────────────────────────────────────


def test_the_clock_reads_hh_mm_from_an_iso_timestamp() -> None:
    from agt.tui.pages.activity import ActivityPage

    assert ActivityPage._clock("2024-05-01T09:41:07.000Z") == "09:41"
    assert ActivityPage._clock("2024-05-01 09:41:07") == "09:41"


def test_the_clock_is_blank_for_anything_that_is_not_a_timestamp() -> None:
    from agt.tui.pages.activity import ActivityPage

    assert ActivityPage._clock(None) == ""
    assert ActivityPage._clock("") == ""
    assert ActivityPage._clock("09:41") == ""
    assert ActivityPage._clock("2024-05-01") == ""


# ── the table ──────────────────────────────────────────────────────────────


async def test_the_page_lists_events_newest_first(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    await _clear_events(runtime)
    await _append(runtime, "agent.message", agent_id="a1", payload={"text": "older"})
    await _append(runtime, "tool.execution.started", agent_id="a1", payload={"tool": "Bash"})
    await app.navigator.navigate("activity")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    table = app.screen.query_one("#activity-table", DataTable)
    assert table.row_count == 2
    # ``ascending=False`` in the request: the newest event is the first row.
    assert _cell_text(table, 0, 1) == "tool.execution.started"
    assert _cell_text(table, 1, 1) == "agent.message"
    assert app.screen.page_note == "2 total"


async def test_the_empty_state_shows_until_an_event_exists(tui, runtime):
    from textual.widgets import DataTable, Static

    app, pilot = tui
    await _clear_events(runtime)
    await app.navigator.navigate("activity")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    table = app.screen.query_one("#activity-table", DataTable)
    assert table.row_count == 0
    assert "no events yet" in str(app.screen.query_one("#activity-empty", Static).render())


async def test_the_empty_state_is_cleared_once_events_arrive(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    await _append(runtime, "session.created", payload={})
    await app.navigator.navigate("activity")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    assert str(app.screen.query_one("#activity-empty", Static).render()) == ""


async def test_the_filter_narrows_the_table_on_submit(tui, runtime):
    from textual.widgets import DataTable, Input

    app, pilot = tui
    await _clear_events(runtime)
    await _append(runtime, "agent.message", payload={})
    await _append(runtime, "tool.execution.started", payload={})
    await app.navigator.navigate("activity")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    entry = app.screen.query_one("#activity-filter", Input)
    entry.value = "agent.message"
    event = Input.Submitted(entry, entry.value)
    app.screen.on_input_submitted(event)
    await pilot.pause()
    table = app.screen.query_one("#activity-table", DataTable)
    assert table.row_count == 0 or _cell_text(table, 0, 1) == "agent.message"
    # Give the worker a moment, then read the narrowed table.
    for _ in range(5):
        await pilot.pause()
    if table.row_count:
        assert all(_cell_text(table, index, 1) == "agent.message" for index in range(table.row_count))


async def test_an_unreachable_runtime_is_reported_not_raised(tui, runtime, monkeypatch):
    app, pilot = tui
    await app.navigator.navigate("activity")
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.refresh_data()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "runtime unreachable" in notice.message


async def test_a_runtime_event_applies_and_refreshes(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    await app.navigator.navigate("activity")
    await pilot.pause()
    stored = await _append(runtime, "agent.message", payload={})
    await app.screen.on_runtime_event(
        {
            "event_type": stored.event_type,
            "session_id": None,
            "agent_id": None,
            "payload": stored.payload,
            "seq": stored.seq,
        }
    )
    await pilot.pause()
    table = app.screen.query_one("#activity-table", DataTable)
    assert table.row_count >= 1


async def test_the_refresh_action_asks_for_the_events_again(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    await app.navigator.navigate("activity")
    await pilot.pause()
    await _append(runtime, "agent.message", payload={})
    app.screen.action_refresh()
    for _ in range(6):
        await pilot.pause()
    table = app.screen.query_one("#activity-table", DataTable)
    assert table.row_count >= 1


async def test_a_page_that_is_not_composed_yet_does_not_raise():
    """The helpers are called from refresh paths that can outlive the widgets."""
    from agt.tui.pages.activity import ActivityPage

    page = ActivityPage(None, {})
    page._redraw_hint()
    page._show_empty(True)
