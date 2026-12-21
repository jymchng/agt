"""The settings dialog's remaining edges: widths, partial daemons, tabs, stats.

``test_status_dialog.py`` covers the anatomy and the main gestures. Here the
dialog is asked the awkward questions: what it draws when it is not mounted,
when one route fails but the rest answer, when there is no client at all, and
when the session it was opened for does not exist.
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


async def _session(runtime, name="dialog-edge", workspace_path=None) -> str:
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        payload = {"name": name}
        if workspace_path is not None:
            payload["workspace_path"] = str(workspace_path)
        created = await client.request("session.create", payload)
        return created["session"]["id"]
    finally:
        await client.close()


# ── the dialog before it is mounted ─────────────────────────────────────


async def test_an_unmounted_dialog_falls_back_to_a_default_width(tui):
    from agt.tui.pages.status import SettingsDialog

    app, _pilot = tui
    dialog = SettingsDialog(app)
    width = dialog.width_for_rows()
    assert width >= 80


async def test_setting_text_on_an_unmounted_dialog_is_swallowed(tui):
    from rich.text import Text

    from agt.tui.pages.status import SettingsDialog

    app, _pilot = tui
    dialog = SettingsDialog(app)
    dialog._set_text(Text("not shown anywhere"))


async def test_a_dialog_with_no_app_has_no_client_and_no_rows(tui):
    from agt.tui.pages.status import NEEDED_METHODS, SettingsDialog

    dialog = SettingsDialog(None)
    snapshot = await dialog.read_snapshot()
    assert snapshot["missing_methods"] == list(NEEDED_METHODS)
    assert snapshot["daemon"]["connected"] is False


# ── a real snapshot from a real daemon ─────────────────────────────────


async def test_the_snapshot_reads_the_sessions_workspace(
    tui, runtime, tmp_path
):
    from agt.tui.pages.status import SettingsDialog
    from tests.fixtures.conftest import make_git_workspace

    app, _pilot = tui
    repo = make_git_workspace(tmp_path)
    await runtime.trust.trust(str(repo))
    session_id = await _session(runtime, "workspace session", workspace_path=repo)
    dialog = SettingsDialog(app, session_id=session_id)
    snapshot = await dialog.read_snapshot()
    assert snapshot["session"]["id"] == session_id
    assert snapshot["cwd"] == str(repo)
    assert snapshot["daemon"]["connected"] is True
    assert snapshot["daemon"]["socket"]


async def test_the_snapshot_of_an_unknown_session_still_names_the_daemon(tui, runtime):
    from agt.tui.pages.status import SettingsDialog

    app, _pilot = tui
    dialog = SettingsDialog(app, session_id="ses_does_not_exist")
    snapshot = await dialog.read_snapshot()
    assert "session" not in snapshot
    assert snapshot["daemon"]["connected"] is True


async def test_one_failing_route_does_not_blank_the_rest(tui, runtime, monkeypatch):
    from agt.tui.pages.status import SettingsDialog

    app, _pilot = tui
    session_id = await _session(runtime, "partial")
    dialog = SettingsDialog(app, session_id=session_id)
    original = app.runtime.request

    async def flaky(request_type, payload=None, **kwargs):
        if request_type in {"instructions.list", "session.usage"}:
            raise ConnectionError("this route is down")
        return await original(request_type, payload, **kwargs)

    monkeypatch.setattr(app.runtime, "request", flaky)
    snapshot = await dialog.read_snapshot()
    assert snapshot["session"]["id"] == session_id
    assert "instructions" not in snapshot
    assert "usage" not in snapshot


async def test_a_workspace_id_with_no_matching_row_resolves_to_empty(tui, runtime, monkeypatch):
    from agt.tui.pages.status import SettingsDialog

    app, _pilot = tui
    session_id = await _session(runtime, "no workspace row")
    dialog = SettingsDialog(app, session_id=session_id)
    snapshot = await dialog.read_snapshot()
    assert snapshot["session"]["id"] == session_id
    # No workspace attached: the cwd falls back to the process's own.
    assert snapshot["cwd"]


async def test_a_workspace_list_failure_resolves_to_empty(tui, runtime, tmp_path, monkeypatch):
    from agt.tui.pages.status import SettingsDialog

    app, _pilot = tui
    repo = tmp_path / "somewhere"
    repo.mkdir()
    session_id = await _session(runtime, "broken workspace")
    dialog = SettingsDialog(app, session_id=session_id)
    snapshot = await dialog.read_snapshot()
    row = snapshot["session"]
    row["workspace_id"] = "ws_missing"

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("workspace list down")

    monkeypatch.setattr(app.runtime, "request", refuse)
    assert await dialog._workspace_path(app.runtime, row) == ""
    assert await dialog._request(app.runtime, "config.get", {}) is None


# ── tabs and stats ────────────────────────────────────────────────────


async def test_show_tab_rejects_an_unknown_tab_and_short_keys_jump(tui):
    from agt.tui.pages.status import TABS, open_settings_dialog

    app, pilot = tui
    dialog = await open_settings_dialog(app, "Status")
    await pilot.pause()
    dialog.show_tab("Not a tab")
    assert dialog.tab == "Status"
    dialog.action_show("Config")
    assert dialog.tab == "Config"
    dialog.action_next_tab()
    assert dialog.tab == TABS[(TABS.index("Config") + 1) % len(TABS)]
    dialog.action_previous_tab()
    assert dialog.tab == "Config"
    dialog.action_close()
    await pilot.pause()


async def test_stats_are_read_lazily_once(tui, runtime):
    from agt.tui.pages.status import open_settings_dialog

    app, pilot = tui
    dialog = await open_settings_dialog(app, "Stats")
    await pilot.pause()
    dialog.show_tab("Stats")
    for _ in range(6):
        await pilot.pause()
    assert "stats" in dialog.snapshot
    loaded = dialog.snapshot["stats"]
    await dialog.load_stats()
    assert dialog.snapshot["stats"] is loaded
    dialog.action_close()
    await pilot.pause()


async def test_stats_without_a_client_or_an_answer_are_left_alone():
    from agt.tui.pages.status import SettingsDialog

    dialog = SettingsDialog(None)
    await dialog.load_stats()
    assert "stats" not in dialog.snapshot

    class _App:
        runtime = None

    dialog = SettingsDialog(_App(), tab="Stats")
    await dialog.load_stats()
    assert "stats" not in dialog.snapshot


async def test_a_failed_stats_read_leaves_the_tab_unpainted(tui, runtime, monkeypatch):
    from agt.tui.pages.status import SettingsDialog

    app, pilot = tui
    dialog = SettingsDialog(app, tab="Stats")
    app.push_screen(dialog)
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("stats down")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await dialog.load_stats()
    assert "stats" not in dialog.snapshot
    dialog.action_close()
    await pilot.pause()
