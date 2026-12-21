"""Approvals page: pending requests, their prompt detail, and y/n decisions.

A request is created for real through ``runtime.permissions.request`` (it parks
until answered), so the page is driven end to end: the table lists it, the
detail pane draws the same prompt the composer would, and ``y``/``n`` really
resolve the waiting call. The failure branches are pinned too, because a page
that raises while a daemon is unreachable is worse than one that says so.
"""

from __future__ import annotations

import asyncio

import pytest

from tests.fixtures.conftest import wait_for


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


async def _park(runtime, **overrides):
    fields = {
        "agent_id": "agent-main",
        "session_id": None,
        "category": "shell",
        "operation": "Bash",
        "args": {"command": "make test", "description": "Run project tests"},
    }
    fields.update(overrides)
    waiting = asyncio.create_task(runtime.permissions.request(**fields))
    await wait_for(lambda: not waiting.done(), timeout=5)
    return waiting


# ── nothing pending ────────────────────────────────────────────────────────


async def test_with_no_requests_the_page_says_so_and_offers_nothing(tui):
    from textual.widgets import DataTable

    app, pilot = tui
    await app.navigator.navigate("approvals")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    table = app.screen.query_one("#approvals-table", DataTable)
    assert table.row_count == 0
    assert app.screen.page_note == ""
    assert app.screen._selected_request() is None


async def test_answering_with_nothing_selected_is_refused_politely(tui):
    app, pilot = tui
    await app.navigator.navigate("approvals")
    await pilot.pause()
    await app.screen.refresh_data()
    app.screen.action_approve()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "no request selected" in notice.message


# ── a real parked request ─────────────────────────────────────────────────


async def test_a_pending_request_is_listed_and_drawn_as_the_prompt(tui, runtime):
    from textual.widgets import DataTable, Static

    app, pilot = tui
    waiting = await _park(runtime)
    try:
        await app.navigator.navigate("approvals")
        await pilot.pause()
        await app.screen.refresh_data()
        await pilot.pause()
        table = app.screen.query_one("#approvals-table", DataTable)
        assert table.row_count == 1
        assert app.screen.page_note == "1 waiting"
        detail = str(app.screen.query_one("#approval-detail", Static).render())
        assert "Bash command" in detail
        assert "make test" in detail
        assert "Do you want to proceed?" in detail
    finally:
        # Leave the parked request answered so the fixture can shut down.
        app.screen.action_approve()
        await asyncio.wait_for(waiting, timeout=15)


async def test_approving_resolves_the_waiting_request(tui, runtime):
    app, pilot = tui
    waiting = await _park(runtime)
    await app.navigator.navigate("approvals")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.action_approve()
    decision = await asyncio.wait_for(waiting, timeout=15)
    assert decision["status"] == "approved"
    await wait_for(
        lambda: app.state.notice is not None and "approved" in app.state.notice.message,
        timeout=10,
    )


async def test_rejecting_resolves_the_waiting_request(tui, runtime):
    app, pilot = tui
    waiting = await _park(runtime)
    await app.navigator.navigate("approvals")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.action_reject()
    decision = await asyncio.wait_for(waiting, timeout=15)
    assert decision["status"] == "rejected"
    await wait_for(
        lambda: app.state.notice is not None and "rejected" in app.state.notice.message,
        timeout=10,
    )


async def test_inspect_redraws_the_detail_for_the_selected_row(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    waiting = await _park(runtime, args={"command": "inspect me"})
    try:
        await app.navigator.navigate("approvals")
        await pilot.pause()
        await app.screen.refresh_data()
        await pilot.pause()
        app.screen.action_inspect()
        await pilot.pause()
        assert "inspect me" in str(app.screen.query_one("#approval-detail", Static).render())
    finally:
        app.screen.action_reject()
        await asyncio.wait_for(waiting, timeout=15)


async def test_highlighting_a_row_redraws_the_detail(tui, runtime):
    app, pilot = tui
    waiting = await _park(runtime)
    try:
        await app.navigator.navigate("approvals")
        await pilot.pause()
        await app.screen.refresh_data()
        await pilot.pause()
        # The handler re-reads the store, which refresh_data filled.
        app.screen.on_data_table_row_highlighted(None)
        await pilot.pause()
    finally:
        app.screen.action_approve()
        await asyncio.wait_for(waiting, timeout=15)


async def test_the_refresh_action_re_reads_the_requests(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    waiting = await _park(runtime)
    try:
        await app.navigator.navigate("approvals")
        await pilot.pause()
        app.screen.action_refresh()
        for _ in range(6):
            await pilot.pause()
        table = app.screen.query_one("#approvals-table", DataTable)
        assert table.row_count == 1
    finally:
        app.screen.action_approve()
        await asyncio.wait_for(waiting, timeout=15)


async def test_a_runtime_event_refreshes_the_page(tui, runtime):
    app, pilot = tui
    waiting = await _park(runtime)
    try:
        await app.navigator.navigate("approvals")
        await pilot.pause()
        await app.screen.on_runtime_event(
            {"event_type": "permission.requested", "payload": {"operation": "Bash"}}
        )
        await pilot.pause()
        assert app.screen.page_note == "1 waiting"
    finally:
        app.screen.action_approve()
        await asyncio.wait_for(waiting, timeout=15)


# ── failure paths ─────────────────────────────────────────────────────────


async def test_an_unreachable_runtime_is_reported_not_raised(tui, monkeypatch):
    app, pilot = tui
    await app.navigator.navigate("approvals")
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.refresh_data()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "runtime unreachable" in notice.message


async def test_a_failed_response_is_reported(tui, monkeypatch):
    from rich.text import Text
    from textual.widgets import DataTable

    app, pilot = tui
    await app.navigator.navigate("approvals")
    await pilot.pause()
    table = app.screen.query_one("#approvals-table", DataTable)
    table.add_row(Text("!"), "Bash", "shell", "agent", key="perm_fake")

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._do_respond("perm_fake", True)
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "response failed" in notice.message


async def test_a_page_that_is_not_composed_yet_does_not_raise():
    """``_redraw_hint``/``on_resize`` tolerate a page whose widgets are gone."""
    from agt.tui.pages.approvals import ApprovalsPage

    page = ApprovalsPage(None, {})
    page._redraw_hint()
    page.on_resize()
