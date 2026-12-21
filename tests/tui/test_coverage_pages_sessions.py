"""Sessions page: the table, the name filter, lifecycle actions and creation.

Every session is made through the runtime, and the lifecycle keys are asserted
on the daemon's own rows (terminated, archived, resumed, deleted) rather than on
the page's optimism. Creation goes through the workspace-trust dialog when the
directory is not trusted, which is the branch that decides whether a session is
made at all.
"""

from __future__ import annotations

import pytest

from tests.fixtures.conftest import wait_for


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


async def _session(runtime, name="page-session") -> str:
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": name})
        return created["session"]["id"]
    finally:
        await client.close()


async def _has_status(runtime, session_id: str, wanted: str) -> bool:
    row = await runtime.sessions.get(session_id)
    return row["status"] == wanted


async def _not_status(runtime, session_id: str, unwanted: str) -> bool:
    row = await runtime.sessions.get(session_id)
    return row["status"] != unwanted


# ── the table ────────────────────────────────────────────────────────────


async def test_the_table_lists_a_session_with_its_live_agent_count(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    session_id = await _session(runtime, "listed")
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    table = app.screen.query_one("#sessions-table", DataTable)
    assert table.row_count == 1
    assert app.screen.page_note == "1 total"
    row = table.get_row_at(0)
    assert str(row[1]) == "listed"
    # The id column is the session's own, middle-truncated by the page.
    assert session_id[-6:] in str(row[4])


async def test_the_name_filter_narrows_the_table_and_says_how_many(tui, runtime):
    from textual.widgets import DataTable, Input, Static

    app, pilot = tui
    await _session(runtime, "keep-me")
    await _session(runtime, "drop-me")
    await app.navigator.navigate("sessions")
    await pilot.pause()
    entry = app.screen.query_one("#sessions-filter", Input)
    entry.value = "keep"
    await app.screen.refresh_data()
    await pilot.pause()
    table = app.screen.query_one("#sessions-table", DataTable)
    assert table.row_count == 1
    hint = str(app.screen.query_one("#sessions-hint", Static).render())
    assert "1 of 2 shown" in hint


async def test_typing_in_the_filter_refreshes_through_its_handler(tui, runtime):
    from textual.widgets import DataTable, Input

    app, pilot = tui
    await _session(runtime, "alpha")
    await _session(runtime, "beta")
    await app.navigator.navigate("sessions")
    await pilot.pause()
    entry = app.screen.query_one("#sessions-filter", Input)
    entry.value = "beta"
    app.screen.on_input_changed(Input.Changed(entry, "beta"))
    await wait_for(
        lambda: app.screen.query_one("#sessions-table", DataTable).row_count == 1,
        timeout=10,
    )


async def test_selecting_a_row_opens_the_session(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "open me")
    await app.navigator.navigate("sessions")
    await pilot.pause()

    class _Event:
        row_key = type("Key", (), {"value": session_id})()

    app.screen.on_data_table_row_selected(_Event())
    await wait_for(lambda: getattr(app.screen, "page_name", "") == "session", timeout=10)
    assert app.screen.session_id == session_id


# ── lifecycle ───────────────────────────────────────────────────────────


async def test_terminate_stops_the_selected_session(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "lifecycle")
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    app.screen.action_terminate()
    await wait_for(lambda: _has_status(runtime, session_id, "terminated"), timeout=15)


async def test_archive_then_resume_brings_the_session_back(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "resume me")
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    app.screen.action_archive()
    await wait_for(lambda: _has_status(runtime, session_id, "archived"), timeout=15)

    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.action_resume()
    await wait_for(lambda: _has_status(runtime, session_id, "active"), timeout=15)


async def test_delete_removes_the_selected_session(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "delete me")
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.action_delete()
    await wait_for(lambda: _gone(runtime, session_id), timeout=15)


async def _gone(runtime, session_id: str) -> bool:
    try:
        await runtime.sessions.get(session_id)
    except Exception:
        return True
    return False


async def test_a_lifecycle_key_with_no_selection_is_refused(tui):
    app, pilot = tui
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.action_terminate()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "no session selected" in notice.message


async def test_a_failed_lifecycle_action_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    await _session(runtime, "never dies")
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._do_lifecycle("session.terminate", "whatever", {})
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "session.terminate failed" in notice.message


# ── creation ────────────────────────────────────────────────────────────


async def test_new_session_trusts_the_workspace_and_opens_it(tui, runtime, tmp_path, monkeypatch):
    from agt.tui.components.workspace_trust import WorkspaceTrustDialog

    app, pilot = tui
    fresh = tmp_path / "fresh-workspace"
    fresh.mkdir()
    monkeypatch.chdir(fresh)
    prompted = []

    async def accept(dialog):
        assert isinstance(dialog, WorkspaceTrustDialog)
        prompted.append(dialog.path)
        return True

    app.push_screen_wait = accept
    await app.navigator.navigate("sessions")
    await pilot.pause()
    app.screen.action_new_session()
    await wait_for(lambda: getattr(app.screen, "page_name", "") == "session", timeout=20)
    assert prompted == [str(fresh.resolve())]
    assert await runtime.trust.is_trusted(str(fresh))


async def test_new_session_declined_leaves_no_session(tui, runtime, tmp_path, monkeypatch):
    app, pilot = tui
    fresh = tmp_path / "untrusted-workspace"
    fresh.mkdir()
    monkeypatch.chdir(fresh)

    async def decline(_dialog):
        return False

    app.push_screen_wait = decline
    await app.navigator.navigate("sessions")
    await pilot.pause()
    before = len(await runtime.sessions.list())
    app.screen.action_new_session()
    await wait_for(
        lambda: app.state.notice is not None
        and "workspace not trusted" in app.state.notice.message,
        timeout=20,
    )
    assert len(await runtime.sessions.list()) == before
    assert not await runtime.trust.is_trusted(str(fresh))


# ── refresh, events and uncomposed pages ────────────────────────────────


async def test_the_refresh_action_re_reads_the_sessions(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await _session(runtime, "after mount")
    app.screen.action_refresh()
    await wait_for(
        lambda: app.screen.query_one("#sessions-table", DataTable).row_count == 1,
        timeout=10,
    )


async def test_an_unreachable_runtime_is_reported(tui, monkeypatch):
    app, pilot = tui
    await app.navigator.navigate("sessions")
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.refresh_data()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "runtime unreachable" in notice.message


async def test_a_runtime_event_refreshes_the_table(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await _session(runtime, "from event")
    await app.screen.on_runtime_event({"event_type": "session.created", "payload": {}})
    await pilot.pause()
    assert app.screen.query_one("#sessions-table", DataTable).row_count == 1


async def test_the_pluraliser_counts_agents():
    from agt.tui.pages.sessions import _plural

    assert _plural(1, "agent") == "1 agent"
    assert _plural(2, "agent") == "2 agents"


async def test_an_uncomposed_sessions_page_does_not_raise():
    from agt.tui.pages.sessions import SessionsPage

    page = SessionsPage(None, {})
    page._redraw_hint(0, 0)
