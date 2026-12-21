"""App lifecycle entry points: landing, resuming by name, and the stale-daemon warning.

These are the paths that run before the first page is on screen, so they are
driven directly on a running app rather than through a launch: the landing page
with an accepted and a declined trust dialog, resuming a named session (and the
three ways it can fail), the resume picker, and the warning a daemon that
predates the TUI earns.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


async def _session(runtime, name="lifecycle") -> str:
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": name})
        return created["session"]["id"]
    finally:
        await client.close()


# ── the landing page ───────────────────────────────────────────────────


async def test_the_landing_page_opens_a_new_session(tui, tmp_path, monkeypatch):
    app, _pilot = tui
    fresh = tmp_path / "landing"
    fresh.mkdir()
    monkeypatch.chdir(fresh)

    async def accept(_dialog):
        return True

    app.push_screen_wait = accept
    page, params = await app._landing_page()
    assert page == "session"
    assert params["session_id"]


async def test_the_landing_page_stays_home_when_trust_is_declined(tui, tmp_path, monkeypatch):
    app, _pilot = tui
    fresh = tmp_path / "declined"
    fresh.mkdir()
    monkeypatch.chdir(fresh)

    async def decline(_dialog):
        return False

    app.push_screen_wait = decline
    page, params = await app._landing_page()
    assert (page, params) == (app.default_page, {})
    assert "not trusted" in app.state.notice.message


async def test_the_landing_page_falls_back_on_any_other_failure(tui, monkeypatch):
    app, _pilot = tui

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    page, params = await app._landing_page()
    assert (page, params) == (app.default_page, {})


# ── resuming a named session ──────────────────────────────────────────


async def test_resuming_by_name_opens_the_session(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "named resume")
    await app._resume_named("named resume")
    await pilot.pause()
    assert app.screen.page_name == "session"
    assert app.screen.session_id == session_id


async def test_resuming_by_id_prefix_opens_the_one_match(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "prefix resume")
    await app._resume_named(session_id[:12])
    await pilot.pause()
    assert app.screen.session_id == session_id


async def test_resuming_an_unknown_name_warns_and_stays(tui, runtime):
    app, _pilot = tui
    await _session(runtime, "only session")
    before = app.screen
    await app._resume_named("no such session")
    assert app.screen is before
    assert "no session matching" in app.state.notice.message


async def test_a_failed_session_list_is_reported(tui, monkeypatch):
    app, _pilot = tui

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app._resume_named("anything")
    assert "could not list sessions" in app.state.notice.message


async def test_the_resume_picker_callback_opens_or_cancels(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "picker callback")
    await app._resume_chosen({"session_id": session_id})
    await pilot.pause()
    assert app.screen.session_id == session_id

    await app.navigator.navigate("home")
    await pilot.pause()
    await app._resume_chosen(None)
    assert "Resume cancelled" in app.state.notice.message


async def test_the_resume_picker_is_pushed(tui):
    from agt.tui.components.resume_picker import ResumePicker

    app, pilot = tui
    app._open_resume_picker()
    await pilot.pause()
    assert isinstance(app.screen, ResumePicker)
    app.pop_screen()
    await pilot.pause()


# ── the stale-daemon warning ──────────────────────────────────────────


async def test_an_old_daemon_is_named_with_the_fix(tui):
    app, _pilot = tui
    app.state.notice = None
    app.runtime.methods = set()
    app._warn_if_stale_daemon()
    assert "older than the TUI" in app.state.notice.message
    assert "agt stop && agt daemon" in app.state.notice.message


async def test_a_current_daemon_warns_about_nothing(tui):
    app, _pilot = tui
    app.state.notice = None
    app.runtime.methods = {"session.mode", "runtime.capabilities"}
    app._warn_if_stale_daemon()
    assert app.state.notice is None


async def test_a_daemon_that_did_not_report_warns_about_nothing(tui):
    app, _pilot = tui
    app.state.notice = None
    app.runtime.methods = None
    app._warn_if_stale_daemon()
    assert app.state.notice is None
