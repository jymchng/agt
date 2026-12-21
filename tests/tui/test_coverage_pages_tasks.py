"""Tasks list and task detail pages: rows, markers, actions and empty states.

The tasks are created through the real runtime (``runtime.tasks``), so the two
pages read the same rows a user would see. The defensive branches are driven
too: an unreachable daemon, a page that has no widgets yet, and a task id the
runtime does not know (which must still paint a heading).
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


async def _session(runtime, name="tasks-page") -> str:
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": name})
        return created["session"]["id"]
    finally:
        await client.close()


# ── the tasks list ────────────────────────────────────────────────────────


async def test_rows_show_each_task_with_its_status_and_progress(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    session_id = await _session(runtime)
    done = await runtime.tasks.create(session_id=session_id, title="finished one")
    await runtime.tasks.complete(done["id"], result="ok")
    failed = await runtime.tasks.create(session_id=session_id, title="broken one")
    await runtime.tasks.fail(failed["id"], "boom")
    await runtime.tasks.create(session_id=session_id, title="waiting one")

    await app.navigator.navigate("tasks", session_id=session_id)
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    table = app.screen.query_one("#tasks-table", DataTable)
    assert table.row_count == 3
    assert app.screen.page_note == "3 total"
    statuses = {str(table.get_row_at(index)[3]) for index in range(3)}
    assert any("completed" in status for status in statuses)
    assert any("failed" in status for status in statuses)


async def test_the_empty_list_points_at_the_create_key(tui):
    from textual.widgets import Static

    app, pilot = tui
    await app.navigator.navigate("tasks")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    hint = str(app.screen.query_one("#tasks-hint", Static).render())
    assert "no tasks yet" in hint
    assert "c" in hint


async def test_the_progress_bar_is_eight_cells_and_clamps(tui):
    app, pilot = tui
    await app.navigator.navigate("tasks")
    await pilot.pause()
    page = app.screen
    full = page._progress_bar(100)
    half = page._progress_bar(50)
    over = page._progress_bar(500)
    broken = page._progress_bar("not a number")
    assert full.cell_len == 8
    assert half.plain.count("━") == 4
    assert over.plain == full.plain
    assert broken.plain.count("━") == 0


async def test_the_marker_follows_the_status_token(tui):
    app, pilot = tui
    await app.navigator.navigate("tasks")
    await pilot.pause()
    page = app.screen
    from agt.tui.theme import glyphs

    assert page._marker("danger") == glyphs().fail
    assert page._marker("success") == glyphs().bullet
    assert page._marker("info") == glyphs().bullet
    assert page._marker("muted") == glyphs().info


async def test_creating_a_task_needs_a_session_first(tui):
    app, pilot = tui
    await app.navigator.navigate("tasks")
    await pilot.pause()
    app.screen.action_create_task()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "open a session first" in notice.message


async def test_creating_a_task_from_a_session_scoped_list(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    session_id = await _session(runtime)
    await app.navigator.navigate("tasks", session_id=session_id)
    await pilot.pause()
    app.screen.action_create_task()
    await wait_for(
        lambda: app.state.notice is not None and "task created" in app.state.notice.message,
        timeout=10,
    )
    await wait_for(
        lambda: app.screen.query_one("#tasks-table", DataTable).row_count == 1,
        timeout=10,
    )


async def test_opening_the_cursored_task_navigates_to_it(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime)
    await runtime.tasks.create(session_id=session_id, title="open me")
    await app.navigator.navigate("tasks", session_id=session_id)
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    assert app.screen._cursor_task_id()
    app.screen.action_open_task()
    await wait_for(lambda: getattr(app.screen, "page_name", "") == "task", timeout=10)
    assert app.screen.task_id


async def test_a_row_selected_event_opens_its_task(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime)
    task = await runtime.tasks.create(session_id=session_id, title="row selected")
    await app.navigator.navigate("tasks", session_id=session_id)
    await pilot.pause()

    class _Event:
        row_key = type("Key", (), {"value": task["id"]})()

    app.screen.on_data_table_row_selected(_Event())
    await wait_for(lambda: getattr(app.screen, "page_name", "") == "task", timeout=10)


async def test_the_refresh_action_re_reads_the_list(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    session_id = await _session(runtime)
    await app.navigator.navigate("tasks", session_id=session_id)
    await pilot.pause()
    await runtime.tasks.create(session_id=session_id, title="after mount")
    app.screen.action_refresh()
    await wait_for(
        lambda: app.screen.query_one("#tasks-table", DataTable).row_count == 1,
        timeout=10,
    )
    # Let the worker that filled the table finish before the app tears down.
    for _ in range(3):
        await pilot.pause()


async def test_an_unreachable_runtime_is_reported(tui, monkeypatch):
    app, pilot = tui
    await app.navigator.navigate("tasks")
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.refresh_data()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "runtime unreachable" in notice.message


async def test_a_runtime_event_refreshes_the_list(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    session_id = await _session(runtime)
    await app.navigator.navigate("tasks", session_id=session_id)
    await pilot.pause()
    await runtime.tasks.create(session_id=session_id, title="from event")
    await app.screen.on_runtime_event({"event_type": "task.created", "payload": {}})
    await pilot.pause()
    assert app.screen.query_one("#tasks-table", DataTable).row_count == 1


async def test_an_uncomposed_tasks_page_does_not_raise():
    from agt.tui.pages.tasks import TasksPage

    page = TasksPage(None, {})
    assert page._cursor_task_id() is None
    page._set_hint(__import__("rich.text", fromlist=["Text"]).Text("x"))
    page._redraw_hint(False)


# ── the task detail ──────────────────────────────────────────────────────


async def test_the_detail_names_the_task_and_its_facts(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    session_id = await _session(runtime)
    task = await runtime.tasks.create(
        session_id=session_id, title="detail me", depends_on=[]
    )
    await app.navigator.navigate("task", task_id=task["id"])
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    title = str(app.screen.query_one("#task-title", Static).render())
    detail = str(app.screen.query_one("#task-detail", Static).render())
    timeline = str(app.screen.query_one("#task-timeline", Static).render())
    assert "detail me" in title
    assert "ready" in title or "pending" in title
    assert "agent" in detail
    assert "progress" in detail
    assert "created" in timeline


async def test_an_unknown_task_still_paints_a_heading(tui):
    from textual.widgets import Static

    app, pilot = tui
    await app.navigator.navigate("task", task_id="task_does_not_exist")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    title = str(app.screen.query_one("#task-title", Static).render())
    assert "task not found" in title
    assert "task_does_not_exist" in title
    assert str(app.screen.query_one("#task-detail", Static).render()) == ""


async def test_a_depends_on_string_is_drawn_as_given(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    session_id = await _session(runtime)
    task = await runtime.tasks.create(session_id=session_id, title="string deps")
    # The column is JSON, so a bare string can come back as a string (not a list).
    await runtime.db.execute(
        "UPDATE tasks SET depends_on = ? WHERE id = ?", ('"task_a"', task["id"])
    )
    await app.navigator.navigate("task", task_id=task["id"])
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    detail = str(app.screen.query_one("#task-detail", Static).render())
    assert "task_a" in detail


async def test_cancelling_from_the_detail_page_cancels_the_task(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime)
    task = await runtime.tasks.create(session_id=session_id, title="cancel me")
    await app.navigator.navigate("task", task_id=task["id"])
    await pilot.pause()
    app.screen.action_cancel()
    await wait_for(lambda: _task_status(runtime, task["id"], "cancelled"), timeout=10)


async def _ignore(_envelope: dict) -> None:
    return None


async def _task_status(runtime, task_id: str, status: str) -> bool:
    row = await runtime.tasks.get(task_id)
    return row["status"] == status


async def test_a_failed_cancel_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime)
    task = await runtime.tasks.create(session_id=session_id, title="never cancels")
    await app.navigator.navigate("task", task_id=task["id"])
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    # The daemon's event stream would also try to refresh the page through the
    # same broken client; this test is about the cancel path's own report.
    monkeypatch.setattr(app.screen, "on_runtime_event", _ignore)
    await app.screen._cancel()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None and "cancel failed" in notice.message


async def test_a_matching_runtime_event_refreshes_the_task(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime)
    task = await runtime.tasks.create(session_id=session_id, title="event task")
    await app.navigator.navigate("task", task_id=task["id"])
    await pilot.pause()
    refreshed: list[bool] = []

    async def note_refresh() -> None:
        refreshed.append(True)

    monkeypatch.setattr(app.screen, "refresh_data", note_refresh)
    await app.screen.on_runtime_event(
        {"event_type": "task.updated", "payload": {"task_id": task["id"]}}
    )
    assert refreshed == [True]
    # Another task's event is ignored.
    await app.screen.on_runtime_event(
        {"event_type": "task.updated", "payload": {"task_id": "other"}}
    )
    assert refreshed == [True]


async def test_an_uncomposed_task_page_does_not_raise():
    from agt.tui.pages.task import TaskPage

    page = TaskPage(None, {"task_id": "t1"})
    assert isinstance(page._width(), int)
    page._set("#task-title", __import__("rich.text", fromlist=["Text"]).Text("x"))
    page._show_missing()
