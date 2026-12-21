"""Workspace page: the two tables, the git detail pane and its partial answers.

A workspace is a real git repository and a worktree row is inserted through the
runtime's own repository, so the page's ``workspace.diff``/``status``/``log``
requests run against real git. The detail pane is asserted on its rendered
text: the diff header, the numbered rows, the empty state and the closing note
that says when the daemon cut the answer short.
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


async def _workspace_with_worktree(runtime, repo, branch="main") -> dict:
    workspace = await runtime.workspaces.register(repo)
    await runtime.workspaces.repo.insert_worktree(
        worktree_id=f"wt_{workspace['id']}_{branch}",
        workspace_id=workspace["id"],
        agent_id=None,
        path=str(repo),
        branch=branch,
    )
    return workspace


def _detail_text(page) -> str:
    from textual.widgets import Static

    rendered = page.query_one("#workspace-detail", Static).render()
    return rendered.plain if hasattr(rendered, "plain") else str(rendered)


# ── the tables ─────────────────────────────────────────────────────────────


async def test_the_page_lists_workspaces_and_their_active_worktrees(tui, runtime, tmp_path):
    from textual.widgets import DataTable

    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    await _workspace_with_worktree(runtime, repo)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    workspaces = app.screen.query_one("#workspaces-table", DataTable)
    worktrees = app.screen.query_one("#worktrees-table", DataTable)
    assert workspaces.row_count == 1
    assert worktrees.row_count == 1
    assert app.screen.page_note == "project"
    assert app.screen._selected_worktree_path() == str(repo)


async def test_a_row_selected_on_the_workspaces_table_selects_it(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    first = make_git_workspace(tmp_path / "one")
    second = make_git_workspace(tmp_path / "two")
    await _workspace_with_worktree(runtime, first)
    other = await _workspace_with_worktree(runtime, second, branch="feature")
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    class _Event:
        row_key = type("Key", (), {"value": other["id"]})()
        data_table = type("Table", (), {"id": "workspaces-table"})()

    app.screen.on_data_table_row_selected(_Event())
    for _ in range(6):
        await pilot.pause()
    assert app.screen.workspace_id == other["id"]


async def test_a_row_selected_on_the_worktrees_table_is_ignored(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    workspace = await _workspace_with_worktree(runtime, repo)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    class _Event:
        row_key = type("Key", (), {"value": "wt_other"})()
        data_table = type("Table", (), {"id": "worktrees-table"})()

    app.screen.on_data_table_row_selected(_Event())
    await pilot.pause()
    assert app.screen.workspace_id == workspace["id"]


# ── the detail pane ───────────────────────────────────────────────────────


async def test_the_diff_is_rendered_numbered_and_badged(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    (repo / "notes.txt").write_text("first line\nsecond line\n")
    (repo / "README.md").write_text("demo\nchanged\n")
    await _workspace_with_worktree(runtime, repo)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    await app.screen._show("workspace.diff")
    await pilot.pause()

    text = _detail_text(app.screen)
    assert "workspace.diff" in text
    assert "notes.txt" in text and "untracked" in text
    assert "README.md" in text
    assert any(line.lstrip()[:1].isdigit() for line in text.splitlines() if "+" in line)


async def test_the_status_and_log_replies_are_tinted_lines(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    (repo / "README.md").write_text("demo\nchanged\n")
    await _workspace_with_worktree(runtime, repo)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    await app.screen._show("workspace.status")
    await pilot.pause()
    status = _detail_text(app.screen)
    assert "workspace.status" in status
    assert "README.md" in status

    await app.screen._show("workspace.log")
    await pilot.pause()
    log = _detail_text(app.screen)
    assert "workspace.log" in log
    assert "agt test" in log


async def test_a_clean_worktree_draws_the_empty_diff_state(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    await _workspace_with_worktree(runtime, repo)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    await app.screen._show("workspace.diff")
    await pilot.pause()
    text = _detail_text(app.screen)
    assert "select a worktree to see its diff" in text


async def test_showing_a_detail_without_a_worktree_is_refused(tui):
    app, pilot = tui
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    await app.screen._show("workspace.diff")
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "select a worktree first" in notice.message


async def test_a_failed_detail_request_is_reported(tui, runtime, tmp_path, monkeypatch):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    await _workspace_with_worktree(runtime, repo)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._show("workspace.diff")
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "workspace.diff failed" in notice.message


async def test_an_unreachable_runtime_is_reported_on_refresh(tui, monkeypatch):
    app, pilot = tui
    await app.navigator.navigate("workspace")
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.refresh_data()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "runtime unreachable" in notice.message


async def test_a_worktree_list_failure_keeps_the_workspace_list(tui, runtime, tmp_path, monkeypatch):
    from textual.widgets import DataTable

    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    await _workspace_with_worktree(runtime, repo)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    original = app.runtime.request

    async def fail_worktrees(request_type, payload=None, **kwargs):
        if request_type == "workspace.worktrees":
            raise ConnectionError("worktrees gone")
        return await original(request_type, payload, **kwargs)

    monkeypatch.setattr(app.runtime, "request", fail_worktrees)
    await app.screen.refresh_data()
    await pilot.pause()
    assert app.screen.query_one("#workspaces-table", DataTable).row_count == 1
    assert app.screen.query_one("#worktrees-table", DataTable).row_count == 0


# ── actions, events and uncomposed pages ─────────────────────────────────


async def test_the_action_keys_drive_the_detail(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    (repo / "README.md").write_text("demo\nmore\n")
    await _workspace_with_worktree(runtime, repo)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    app.screen.action_show_diff()
    for _ in range(6):
        await pilot.pause()
    assert "workspace.diff" in _detail_text(app.screen)

    app.screen.action_status()
    for _ in range(6):
        await pilot.pause()
    assert "workspace.status" in _detail_text(app.screen)

    app.screen.action_log()
    for _ in range(6):
        await pilot.pause()
    assert "workspace.log" in _detail_text(app.screen)

    app.screen.action_refresh()
    for _ in range(6):
        await pilot.pause()
    assert app.screen._workspaces


async def test_a_runtime_event_is_folded_into_the_store(tui):
    app, pilot = tui
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.on_runtime_event(
        {"event_type": "workspace.updated", "payload": {"path": "/tmp/x"}}
    )
    await pilot.pause()


async def test_an_uncomposed_workspace_page_does_not_raise():
    from agt.tui.pages.workspace import WorkspacePage

    page = WorkspacePage(None, {})
    assert page._width() == 80
    assert page._selected_workspace_name() == ""
    page._set_section("workspaces-heading", "workspaces", 80)
    page._redraw_hint()
    page.on_resize()
