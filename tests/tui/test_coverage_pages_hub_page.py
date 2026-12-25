"""Hub page: grouping on screen, peek, cursor keys, dispatch and attention keys.

The model is covered by ``test_hub.py``; this file drives the *page* against the
real runtime. Rows come from real sessions, the dispatch starts a real session,
and the stop/pin keys are asserted on the daemon's rows. The paint helpers are
also checked on a page with no widgets, where each one has to return quietly.
"""

from __future__ import annotations

import time

import pytest

from tests.fixtures.conftest import wait_for


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


async def _session(runtime, name="hub-page") -> str:
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": name})
        return created["session"]["id"]
    finally:
        await client.close()


class _Key:
    def __init__(self, key: str) -> None:
        self.key = key
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


# ── ages and state mapping ────────────────────────────────────────────────


def test_an_age_reads_unix_seconds_milliseconds_and_iso_strings() -> None:
    from agt.tui.pages.hub import _age_seconds

    assert _age_seconds(None) == 0.0
    assert _age_seconds("") == 0.0
    now = time.time()
    assert 0 <= _age_seconds(now - 5) < 10
    assert 0 <= _age_seconds((now - 5) * 1000) < 10
    from datetime import UTC, datetime

    iso = datetime.fromtimestamp(now - 5, UTC).isoformat().replace("+00:00", "Z")
    assert 0 <= _age_seconds(iso) < 10
    assert _age_seconds("not a date") == 0.0


async def test_a_session_row_maps_each_runtime_status(tui):
    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()
    page = app.screen
    assert page._to_session({"id": "s", "status": "running"}).state == "working"
    assert page._to_session({"id": "s", "status": "idle"}).state == "completed"
    assert page._to_session({"id": "s", "status": "terminated"}).state == "stopped"
    assert page._to_session({"id": "s", "status": "failed"}).state == "failed"
    assert page._to_session({"id": "s", "status": "nonsense"}).state == "completed"
    assert page._to_session({"id": "s", "status": "running", "needs_input": True}).state == "needs_input"
    assert page._to_session({"id": "s", "status": "running", "pull_request": "42"}).state == "review"


# ── paint ────────────────────────────────────────────────────────────────


async def test_the_page_paints_counts_headers_and_rows(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    await _session(runtime, "painted")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    counts = str(app.screen.query_one("#hub-counts", Static).render())
    listing = str(app.screen.query_one("#hub-list", Static).render())
    assert "1" in counts
    assert "painted" in listing
    assert "Working" in listing or "Completed" in listing


async def test_the_empty_hub_explains_how_to_start(tui):
    from textual.widgets import Static

    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    listing = str(app.screen.query_one("#hub-list", Static).render())
    assert "Nothing is running" in listing
    assert "Describe a task below" in listing


async def test_peek_shows_the_selected_session_and_toggles_off(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    await _session(runtime, "peekable")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    peek = app.screen.query_one("#hub-peek", Static)
    assert peek.styles.display == "none"
    app.screen.action_peek()
    await pilot.pause()
    assert peek.styles.display == "block"
    text = str(peek.render())
    assert "peekable" in text
    assert "enter attach" in text
    app.screen.action_peek()
    await pilot.pause()
    assert peek.styles.display == "none"


async def test_the_hint_names_waiting_sessions_then_falls_back(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    await _session(runtime, "waiting-on-you")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    # Force one row into "needs input" and repaint the hint.
    page = app.screen
    page.hub.sessions[0].state = "needs_input"
    page._paint_hint()
    hint = str(page.query_one("#hub-hint", Static).render())
    assert "need you" in hint
    # Fresh page within the grace window: the arrow hint is shown instead.
    page._started = time.time()
    page.hub.sessions[0].state = "completed"
    page._paint_hint()
    assert "for agents" in str(page.query_one("#hub-hint", Static).render())


# ── cursor keys ─────────────────────────────────────────────────────────


async def test_arrow_keys_move_the_cursor_and_home_end_jump(tui, runtime):
    app, pilot = tui
    await _session(runtime, "one")
    await _session(runtime, "two")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    page = app.screen
    first = page.hub.selected
    event = _Key("down")
    page.on_key(event)
    assert event.stopped
    assert page.hub.selected != first
    page.on_key(_Key("end"))
    end = page.hub.selected
    page.on_key(_Key("home"))
    assert page.hub.selected != end
    # A key that is not a cursor key is left for the input.
    other = _Key("a")
    page.on_key(other)
    assert not other.stopped


# ── dispatch ────────────────────────────────────────────────────────────


async def test_a_short_task_is_refused_before_a_session_is_made(tui, runtime):
    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()
    before = len(await runtime.sessions.list())
    await app.screen._dispatch("hi")
    assert "at least four characters" in app.state.notice.message
    assert len(await runtime.sessions.list()) == before


async def test_a_task_starts_a_session_and_submits_it(tui, runtime, tmp_path, monkeypatch):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    # The session gets a worktree of the repository it starts in: not this one's.
    repo = make_git_workspace(tmp_path)
    monkeypatch.chdir(repo)
    await runtime.trust.trust(str(repo))
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen._dispatch("implement the thing")
    sessions = await runtime.sessions.list()
    assert any(row["name"] == "implement the thing" for row in sessions)


async def test_a_shell_job_goes_to_the_process_supervisor(tui, runtime):
    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen._dispatch_shell("true")
    await pilot.pause()
    assert "shell job" in app.state.notice.message


async def test_a_shell_job_with_no_command_does_nothing(tui):
    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()
    before = app.state.notice
    await app.screen._dispatch_shell("")
    assert app.state.notice is before


async def test_an_untrusted_workspace_is_prompted_then_trusted(tui, runtime, tmp_path, monkeypatch):
    from agt.tui.components.workspace_trust import WorkspaceTrustDialog

    app, pilot = tui
    fresh = tmp_path / "hub-trust"
    fresh.mkdir()
    monkeypatch.chdir(fresh)
    await app.navigator.navigate("hub")
    await pilot.pause()
    prompted = []

    async def accept(dialog):
        assert isinstance(dialog, WorkspaceTrustDialog)
        prompted.append(dialog.path)
        return True

    app.push_screen_wait = accept
    await app.screen._dispatch("make a trusted session")
    assert prompted == [str(fresh.resolve())]
    assert await runtime.trust.is_trusted(str(fresh))


async def test_a_declined_workspace_creates_nothing(tui, runtime, tmp_path, monkeypatch):
    app, pilot = tui
    fresh = tmp_path / "hub-decline"
    fresh.mkdir()
    monkeypatch.chdir(fresh)
    await app.navigator.navigate("hub")
    await pilot.pause()

    async def decline(_dialog):
        return False

    app.push_screen_wait = decline
    before = len(await runtime.sessions.list())
    await app.screen._dispatch("make a declined session")
    assert len(await runtime.sessions.list()) == before
    assert "not trusted" in app.state.notice.message


# ── opening, pinning and stopping ───────────────────────────────────────


async def test_enter_on_a_group_header_folds_it(tui):
    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()
    page = app.screen
    page.hub.replace([])
    # Seed the model with a group so a header is selected.
    from agt.tui.hub import HubSession

    page.hub.replace([HubSession(id="s", name="s", state="working")])
    page.hub.select("group:Working")
    await page._open_selected()
    assert "Working" in page.hub.collapsed


async def test_enter_on_a_stopped_session_resumes_and_opens_it(tui, runtime):
    from agt.tui.hub import HubSession

    app, pilot = tui
    session_id = await _session(runtime, "resume from hub")
    await runtime.sessions.archive(session_id)
    await app.navigator.navigate("hub")
    await pilot.pause()
    page = app.screen
    page.hub.replace([HubSession(id=session_id, name="resume from hub", state="stopped")])
    page.hub.select(session_id)
    recorded: list[tuple] = []

    async def fake_navigate(name: str, **params) -> None:
        recorded.append((name, params))

    app.navigator.navigate = fake_navigate  # type: ignore[method-assign]
    await page._open_selected()
    assert recorded == [("session", {"session_id": session_id})]
    # The resume really reached the daemon: the session is active again.
    await wait_for(lambda: _status(runtime, session_id, "active"), timeout=15)


async def test_pinning_and_unpinning_the_selected_session(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "pin me")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    page = app.screen
    page.hub.select(session_id)
    page.action_toggle_pin()
    assert page.hub.selected_session().pinned
    page.action_toggle_pin()
    assert not page.hub.selected_session().pinned


async def test_ctrl_x_terminates_a_working_session(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "stop me")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.hub.select(session_id)
    app.screen.action_stop_or_remove()
    await wait_for(lambda: _status(runtime, session_id, "terminated"), timeout=15)


async def test_ctrl_x_archives_a_finished_session(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "archive me")
    await runtime.sessions.mark_completed(session_id)
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.hub.select(session_id)
    app.screen.action_stop_or_remove()
    await wait_for(lambda: _status(runtime, session_id, "archived"), timeout=15)


async def _status(runtime, session_id: str, wanted: str) -> bool:
    row = await runtime.sessions.get(session_id)
    return row["status"] == wanted


async def test_group_jumps_and_find_and_refresh(tui, runtime):
    from textual.widgets import Input

    app, pilot = tui
    await _session(runtime, "grouped")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    page = app.screen
    page.action_previous_group()
    page.action_next_group()
    page.action_find()
    entry = page.query_one("#hub-input", Input)
    assert entry.placeholder.startswith("find by name")
    entry.value = "grouped"
    page.on_input_changed(Input.Changed(entry, "grouped"))
    await pilot.pause()
    page.action_refresh()
    for _ in range(5):
        await pilot.pause()


async def test_enter_on_an_empty_input_opens_the_selected_row(tui, runtime):
    from textual.widgets import Input

    app, pilot = tui
    await _session(runtime, "open from input")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    entry = app.screen.query_one("#hub-input", Input)
    app.screen.on_input_submitted(Input.Submitted(entry, ""))
    await wait_for(lambda: getattr(app.screen, "page_name", "") == "session", timeout=15)


async def test_a_find_submission_is_stored_not_dispatched(tui, runtime):
    from textual.widgets import Input

    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()
    page = app.screen
    page._find = "find: "
    entry = page.query_one("#hub-input", Input)
    before = len(await runtime.sessions.list())
    page.on_input_submitted(Input.Submitted(entry, "needle"))
    await pilot.pause()
    assert page._find == "needle"
    assert len(await runtime.sessions.list()) == before


# ── failures and uncomposed pages ───────────────────────────────────────


async def test_an_unreachable_runtime_is_reported(tui, monkeypatch):
    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.refresh_data()
    await pilot.pause()
    assert "runtime unreachable" in app.state.notice.message


async def test_a_failed_dispatch_is_reported(tui, monkeypatch):
    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._dispatch("a long enough task")
    assert "dispatch failed" in app.state.notice.message


async def test_a_failed_stop_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "unstoppable")
    await app.navigator.navigate("hub")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    session = app.screen.hub
    session.select(session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._stop(app.screen.hub.selected_session())
    assert "failed" in app.state.notice.message


def test_an_uncomposed_hub_page_does_not_raise():
    from agt.tui.pages.hub import HubPage

    page = HubPage(None, {})
    page._focus_input()
    # ``_paint`` starts from ``self.size``, which a screen with no app cannot
    # answer; the pieces it calls all tolerate missing widgets on their own.
    page._paint_peek(80)
    page._paint_hint()
