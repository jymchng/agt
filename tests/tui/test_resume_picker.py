"""The ``/resume`` picker (SESS-03 / CMD-04), pure rows and the real screen."""

from __future__ import annotations

import shutil
from datetime import UTC, datetime

from textual.widgets import Input

from agt.tui.components.resume_picker import ResumePicker, session_metadata
from agt.tui.formatters import human_size, relative_time
from tests.fixtures.conftest import wait_for


def test_relative_time_uses_the_largest_unit():
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)

    def at(seconds: int) -> str:
        stamp = datetime.fromtimestamp(now.timestamp() - seconds, tz=UTC).isoformat()
        return relative_time(stamp, now=now)

    assert at(0) == "just now"
    assert at(15) == "15 seconds ago"
    assert at(60) == "1 minute ago"
    assert at(120) == "2 minutes ago"
    assert at(3_600) == "1 hour ago"
    assert at(90_000) == "1 day ago"
    assert relative_time("") == ""
    assert relative_time("not a date") == "", "an unreadable stamp is omitted, not guessed"


def test_human_size_matches_the_reference_units():
    assert human_size(812) == "812B"
    assert human_size(23_100) == "23.1KB"
    assert human_size(1_200_000) == "1.2MB"
    assert human_size(0) == "0B"


def test_metadata_joins_only_the_fields_the_daemon_supplied():
    row = {
        "last_activity_at": "2026-12-21T11:59:45+00:00",
        "branch": "main",
        "size_bytes": 23_100,
        "model": "gpt-6-luna",
        "live": {"turn_running": False, "agents": 0, "attached_clients": 0},
        "last_outcome": {"status": "completed"},
        "goal": {"state": "active"},
    }
    line = session_metadata(row)
    assert "main" in line
    assert "23.1KB" in line
    assert "gpt-6-luna" in line
    assert "idle" in line
    assert "last: done" in line
    assert "goal: active" in line
    # Nothing supplied: one honest word, no dangling separators.
    assert session_metadata({}) == "idle"
    assert "·" not in session_metadata({})


async def _open(app, pilot, *, callback=None, **kwargs) -> ResumePicker:
    picker = ResumePicker(app.runtime, **kwargs)
    app.push_screen(picker, callback=callback)
    for _ in range(6):
        await pilot.pause()
    return picker


async def test_the_picker_lists_sessions_by_recency(tui_app, runtime):
    app, pilot = tui_app
    first = await runtime.sessions.create("older")
    second = await runtime.sessions.create("newer")
    await runtime.db.execute(
        "UPDATE sessions SET updated_at = ? WHERE id = ?",
        ("2026-12-21T09:00:00+00:00", first["id"]),
    )
    await runtime.db.execute(
        "UPDATE sessions SET updated_at = ? WHERE id = ?",
        ("2026-12-21T11:00:00+00:00", second["id"]),
    )
    picker = await _open(app, pilot)
    await wait_for(lambda: len(picker.filtered) >= 2, timeout=10)
    ids = [row["id"] for row in picker.filtered]
    assert ids.index(second["id"]) < ids.index(first["id"]), ids
    body = str(picker.query_one("#resume-list").render())
    assert "newer" in body


async def test_typing_filters_and_escape_closes(tui_app, runtime):
    app, pilot = tui_app
    await runtime.sessions.create("keep me")
    await runtime.sessions.create("drop me")
    picker = await _open(app, pilot)
    await wait_for(lambda: len(picker.filtered) >= 2, timeout=10)
    search = picker.query_one("#resume-search", Input)
    search.value = "keep"
    for _ in range(4):
        await pilot.pause()
    assert [row["name"] for row in picker.filtered] == ["keep me"]
    await pilot.press("escape")
    for _ in range(4):
        await pilot.pause()
    assert app.screen is not picker


async def test_enter_resumes_the_selected_session(tui_app, runtime):
    app, pilot = tui_app
    created = await runtime.sessions.create("resume me")
    done: list = []
    picker = await _open(app, pilot, callback=done.append)
    await wait_for(lambda: any(row["id"] == created["id"] for row in picker.filtered), timeout=10)
    picker.index = next(
        index for index, row in enumerate(picker.filtered) if row["id"] == created["id"]
    )
    await pilot.press("enter")
    for _ in range(8):
        await pilot.pause()
    assert done and done[0]["session_id"] == created["id"]


async def test_resume_refuses_a_session_whose_workspace_is_gone(tui_app, runtime, tmp_path):
    app, pilot = tui_app
    workspace_dir = tmp_path / "vanishing"
    workspace_dir.mkdir()
    workspace = await runtime.workspaces.register(workspace_dir)
    created = await runtime.sessions.create("lost home", workspace_id=workspace["id"])
    done: list = []
    picker = await _open(app, pilot, callback=done.append)
    await wait_for(lambda: any(row["id"] == created["id"] for row in picker.filtered), timeout=10)
    picker.index = next(
        index for index, row in enumerate(picker.filtered) if row["id"] == created["id"]
    )
    shutil.rmtree(workspace_dir)
    await pilot.press("enter")
    for _ in range(8):
        await pilot.pause()
    assert done == [], "a resume into a missing workspace must not leave the picker"
    assert app.screen is picker
    assert "workspace is gone" in str(picker.query_one("#resume-notice").render())


async def test_ctrl_b_scopes_to_the_current_project(tui_app, runtime, tmp_path):
    app, pilot = tui_app
    here = tmp_path / "here"
    there = tmp_path / "there"
    here.mkdir()
    there.mkdir()
    mine = await runtime.workspaces.register(here)
    other = await runtime.workspaces.register(there)
    in_project = await runtime.sessions.create("in project", workspace_id=mine["id"])
    away = await runtime.sessions.create("away", workspace_id=other["id"])
    picker = await _open(app, pilot, current_workspace_id=mine["id"])
    await wait_for(lambda: len(picker.rows) >= 2, timeout=10)
    ids = [row["id"] for row in picker.filtered]
    assert in_project["id"] in ids and away["id"] not in ids
    await pilot.press("ctrl+a")
    for _ in range(4):
        await pilot.pause()
    ids = [row["id"] for row in picker.filtered]
    assert in_project["id"] in ids and away["id"] in ids


async def test_space_previews_the_selected_session(tui_app, runtime):
    app, pilot = tui_app
    created = await runtime.sessions.create("preview me", prompt="the first question")
    await runtime.db.execute(
        "INSERT INTO conversations (id, session_id, role, content, created_at)"
        " VALUES (?, ?, ?, ?, ?)",
        ("pi-1", created["id"], "user", "the first question",
         "2026-12-21T10:00:00+00:00"),
    )
    picker = await _open(app, pilot)
    await wait_for(lambda: any(row["id"] == created["id"] for row in picker.filtered), timeout=10)
    picker.index = next(
        index for index, row in enumerate(picker.filtered) if row["id"] == created["id"]
    )
    await pilot.press("space")
    for _ in range(8):
        await pilot.pause()
    assert picker.preview_open is True, "space did not reach the picker"
    assert picker._preview_cache, "the messages were never read"
    await wait_for(lambda: "the first question" in str(picker.query_one("#resume-preview").render()), timeout=10)
    # Space again closes it; a space in a query is a space, not the key.
    await pilot.press("space")
    for _ in range(3):
        await pilot.pause()
    assert str(picker.query_one("#resume-preview").render()) == ""


async def test_ctrl_r_renames_the_selected_session(tui_app, runtime):
    app, pilot = tui_app
    created = await runtime.sessions.create("old name")
    picker = await _open(app, pilot)
    await wait_for(lambda: any(row["id"] == created["id"] for row in picker.filtered), timeout=10)
    picker.index = next(
        index for index, row in enumerate(picker.filtered) if row["id"] == created["id"]
    )
    await pilot.press("ctrl+r")
    for _ in range(2):
        await pilot.pause()
    search = picker.query_one("#resume-search", Input)
    search.value = "new name"
    await pilot.press("enter")
    for _ in range(8):
        await pilot.pause()
    row = await runtime.sessions.get(created["id"])
    assert row["name"] == "new name"


async def test_the_launch_flag_opens_the_picker(tui_app):
    """``agt -r`` with no value: the picker is the first thing on screen."""
    app, pilot = tui_app
    app._open_resume_picker()
    for _ in range(6):
        await pilot.pause()
    assert isinstance(app.screen, ResumePicker)


async def test_the_launch_flag_resolves_a_named_session(tui_app, runtime):
    """``agt -r <name>``: same resolution order as ``/resume <name>``."""
    app, pilot = tui_app
    created = await runtime.sessions.create("named at launch")
    await app._resume_named("named at launch")
    for _ in range(6):
        await pilot.pause()
    assert app.screen.page_name == "session"
    assert app.screen.session_id == created["id"]
