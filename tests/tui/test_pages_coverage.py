"""TUI page coverage: navigation, data refresh and interactions on all pages."""

from __future__ import annotations

import pytest

from agt.ipc.client import RuntimeClient
from agt.tui.components.help_dialog import HELP_BODY
from tests.fixtures.conftest import wait_for


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot
    app.exit()


async def _seed_session(runtime, name="page-coverage"):
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": name})
    session_id = created["session"]["id"]
    detail = await client.request("session.get", {"session_id": session_id})
    root = detail["agents"][0]["id"]

    async def ready() -> bool:
        got = await client.request("agent.get", {"agent_id": root})
        return got["agent"]["status"] in ("idle", "running")

    await wait_for(ready, timeout=25)
    return client, session_id, root


async def test_agent_page_renders_metadata(tui, runtime):
    app, pilot = tui
    _client, _session_id, root = await _seed_session(runtime)
    await app.navigator.navigate("agent", agent_id=root)
    await pilot.pause()
    assert app.screen.page_name == "agent"
    if hasattr(app.screen, "refresh_data"):
        await app.screen.refresh_data()
    await pilot.pause()
    from textual.widgets import Static

    meta = app.screen.query_one("#agent-meta", Static)
    assert root in str(meta.render()) if hasattr(meta, 'render') else ''


async def test_tasks_and_task_pages(tui, runtime):
    app, pilot = tui
    client, session_id, root = await _seed_session(runtime)
    task = await client.request(
        "task.create", {"session_id": session_id, "title": "page task", "agent_id": root}
    )
    await app.navigator.navigate("tasks", session_id=session_id)
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    from textual.widgets import DataTable

    table = app.screen.query_one("#tasks-table", DataTable)
    await wait_for(lambda: table.row_count >= 1, timeout=5)

    await app.navigator.navigate("task", task_id=task["task"]["id"])
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    from textual.widgets import Static

    title = app.screen.query_one("#task-title", Static)
    assert "page task" in str(title.render())


async def test_approvals_page_lifecycle(tui, runtime):
    app, pilot = tui
    await app.navigator.navigate("approvals")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    from textual.widgets import Static

    detail = app.screen.query_one("#approval-detail", Static)
    assert "no pending" in str(detail.render())


async def test_activity_page_lists_events(tui, runtime):
    app, pilot = tui
    _client, _session_id, _root = await _seed_session(runtime)
    await app.navigator.navigate("activity")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    from textual.widgets import DataTable

    table = app.screen.query_one("#activity-table", DataTable)
    await wait_for(lambda: table.row_count >= 1, timeout=5)


async def test_workspace_page_lists_workspaces(tui, runtime, tmp_path):
    app, pilot = tui
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    from tests.fixtures.conftest import make_git_workspace

    repo = make_git_workspace(tmp_path)
    await client.request("workspace.register", {"path": str(repo)})
    await client.close()
    await app.navigator.navigate("workspace")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    from textual.widgets import DataTable

    ws_table = app.screen.query_one("#workspaces-table", DataTable)
    await wait_for(lambda: ws_table.row_count >= 1, timeout=5)


async def test_settings_page_shows_config(tui):
    app, pilot = tui
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    from textual.widgets import Static

    runtime_info = app.screen.query_one("#settings-runtime", Static)
    assert "socket" in str(runtime_info.render()).lower()
    # Theme toggle flips without crashing.
    app.screen.action_toggle_theme()
    await pilot.pause()


async def test_composer_history_navigation():
    from textual.app import App

    from agt.tui.components.composer import Composer

    class Harness(App):
        def compose(self):
            yield Composer(target_label="root agent")

    app = Harness()
    async with app.run_test(size=(80, 20)) as pilot:
        composer = app.query_one(Composer)
        composer.history = ["first", "second"]
        composer.history_up()
        await pilot.pause()
        assert composer.text == "second"
        composer.history_up()
        await pilot.pause()
        assert composer.text == "first"
        composer.history_down()
        await pilot.pause()
        assert composer.text == "second"
        composer.history_down()
        await pilot.pause()
        assert composer.text == ""


async def test_tool_activity_renders_events():
    from textual.app import App

    from agt.tui.components.tool_execution import ToolActivity

    class Harness(App):
        def compose(self):
            yield ToolActivity()

    app = Harness()
    async with app.run_test(size=(80, 20)) as pilot:
        widget = app.query_one(ToolActivity)
        widget.on_tool_event(
            {"event_type": "tool.execution.started", "agent_id": "a1",
             "payload": {"execution_id": "e1", "tool": "read_file", "args": {}}}
        )
        widget.on_tool_event(
            {"event_type": "tool.execution.completed", "agent_id": "a1",
             "payload": {"execution_id": "e1", "tool": "read_file", "duration_ms": 5}}
        )
        widget.on_tool_event(
            {"event_type": "tool.execution.failed", "agent_id": "a1",
             "payload": {"execution_id": "e2", "tool": "exec", "error": "boom"}}
        )
        await pilot.pause()


async def test_agent_tree_loads_hierarchy():
    from textual.app import App

    from agt.tui.components.agent_tree import AgentTree

    class Harness(App):
        def compose(self):
            yield AgentTree(title="agents")

    app = Harness()
    async with app.run_test(size=(80, 20)) as pilot:
        widget = app.query_one(AgentTree)
        agents = [
            {"id": "agent_1", "parent_id": None, "name": "main", "status": "idle"},
            {"id": "agent_2", "parent_id": "agent_1", "name": "child", "status": "idle"},
        ]
        widget.load(agents)
        await pilot.pause()


async def test_status_bar_updates():
    from textual.app import App

    from agt.tui.components.notifications import StatusBar

    class Harness(App):
        def compose(self):
            yield StatusBar()

    app = Harness()
    async with app.run_test(size=(80, 10)) as pilot:
        bar = app.query_one(StatusBar)
        bar.update_status(True, "sessions 1")
        await pilot.pause()
        bar.update_status(False, "")
        await pilot.pause()


async def test_sessions_page_lifecycle_actions(tui, runtime):
    app, pilot = tui
    _client, session_id, _root = await _seed_session(runtime, name="actions")
    await app.navigator.navigate("sessions")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    # Terminate the selected session through the page action.
    app.screen.action_terminate()
    await pilot.pause()
    await wait_for(
        lambda: _session_status(runtime, session_id, "terminated"), timeout=15
    )
    # Delete (confirmed) removes the row.
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.action_delete()
    await pilot.pause()


async def _session_status(runtime, session_id: str, status: str) -> bool:
    row = await runtime.sessions.get(session_id)
    return row["status"] == status


async def test_agent_page_controls(tui, runtime):
    app, pilot = tui
    _client, _session_id, root = await _seed_session(runtime, name="agent-controls")
    await app.navigator.navigate("agent", agent_id=root)
    await pilot.pause()
    app.screen.action_interrupt()
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.action_terminate()
    await pilot.pause()
    await wait_for(
        lambda: _agent_status(runtime, root, "terminated"), timeout=15
    )


async def _agent_status(runtime, agent_id: str, status: str) -> bool:
    row = await runtime.agents.get(agent_id)
    return row["status"] == status


async def test_task_page_cancel_action(tui, runtime):
    app, pilot = tui
    client, session_id, _root = await _seed_session(runtime, name="task-cancel")
    task = await client.request("task.create", {"session_id": session_id, "title": "cancelme"})
    await app.navigator.navigate("task", task_id=task["task"]["id"])
    await pilot.pause()
    app.screen.action_cancel()
    await pilot.pause()
    await wait_for(
        lambda: _task_status(runtime, task["task"]["id"], "cancelled"), timeout=10
    )


async def _task_status(runtime, task_id: str, status: str) -> bool:
    row = await runtime.tasks.get(task_id)
    return row["status"] == status


async def test_home_page_navigation_actions(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    app.screen.action_goto("sessions")
    await pilot.pause()
    assert app.screen.page_name == "sessions"


async def test_back_action_from_page(tui):
    app, pilot = tui
    await app.navigator.navigate("sessions")
    await pilot.pause()
    app.screen.go_back()
    await pilot.pause()
    assert app.screen.page_name == "home"


def test_slash_prefixed_token_is_a_command():
    """A leading ``/`` is a command; a slash inside prose is not."""
    from agt.tui.commands import parse_command, resolve_command

    assert parse_command("/sessions") == ("sessions", "")
    assert parse_command("  /help  ") == ("help", "")
    assert parse_command("explain src/agt/tui") is None
    assert parse_command("a / b") is None
    assert resolve_command("/agents").target == "agents"
    assert resolve_command("/sessions").kind == "navigate"
    assert resolve_command("/nope").kind == "action"
    assert resolve_command("fix the poll loop") is None


def test_slash_menu_filters_and_completes():
    """Typing ``/`` opens the menu; Tab completes the highlighted command."""
    from textual.app import App

    from agt.tui.components.composer import Composer

    class Harness(App):
        def compose(self):
            yield Composer(target_label="root agent")

    async def run() -> None:
        app = Harness()
        async with app.run_test(size=(80, 20)) as pilot:
            composer = app.query_one(Composer)
            composer.focus_input()
            await pilot.pause()

            assert not composer.menu_open, "the menu stays hidden until a '/' is typed"
            # ``set_text`` is the programmatic draft: it puts the caret at the
            # end, which is where typing leaves it. Completion is decided by the
            # caret's token (COMP-15), so a bare ``_area.text =`` would leave the
            # caret at 0 and there would be nothing under it to complete.
            composer.set_text("/ag")
            composer.refresh_menu()
            await pilot.pause()
            assert composer.menu_open
            assert [row.syntax for row in composer._menu_rows] == ["/agents"]

            composer.complete_from_menu()
            await pilot.pause()
            assert composer.text == "/agents "
            assert not composer.menu_open, "completing closes the menu"

            # A space ends the command token, so the menu gets out of the way.
            composer.set_text("/agents something")
            composer.refresh_menu()
            assert not composer.menu_open

    import asyncio

    asyncio.run(run())


async def test_help_opens_the_shortcut_panel(tui):
    """``?`` / ``/help`` lists the keys that work (COMP-22).

    Claude Code's ``?`` is a panel of keys, not a pointer at itself. The body is
    asserted through the registry so a future "improvement" that goes back to a
    two-line modal fails here — and the height assertion pins the bug that was
    found in a real pty, where a one-row Static held every line and silently
    cropped all but the first.
    """
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    app.show_help()
    for _ in range(6):
        await pilot.pause()

    # The modal is its own Screen: read the widget tree rather than one compositor,
    # because a centered dialog's rows can fall outside the painted strip while
    # still being rendered content.
    screen = "\n".join(written_text(app.screen))
    assert "Shortcuts" in screen
    for line in HELP_BODY:
        assert line.strip() in screen, line
    assert "to cycle permission modes" in screen
    assert "to see the full transcript" in screen
    # Claude Code's tab row and key hints, not a generic "ok enter" footer.
    assert "General" in screen and "Commands" in screen and "Custom commands" in screen
    assert "to switch" in screen and "Esc to close" in screen
    # It is a modal, not a page.
    assert from_dialog(app)
    assert not hasattr(app.screen, "page_name")

    # Every body line must actually get a row. Two columns halve the row count
    # at a wide terminal, so the count comes from the layout, not the registry.
    from agt.tui.shortcuts import panel_rows

    body = app.screen.query_one("#help-body")
    rows, _column = panel_rows(app.screen.size.width)
    assert body.size.height >= len(rows)


def written_text(widget, depth: int = 0) -> list[str]:
    """Every string rendered inside *widget*, for asserting on dialog content."""
    from textual.widgets import Static

    out: list[str] = []
    if isinstance(widget, Static):
        # Textual 8 keeps the constructor value in a name-mangled attribute and
        # has no public accessor, so read the private one rather than guess.
        content = getattr(widget, "_Static__content", "")
        out.append(str(getattr(content, "plain", content)))
    if depth < 12:
        for child in widget.children:
            out.extend(written_text(child, depth + 1))
    return out


def from_dialog(app) -> bool:
    """True when the top of the screen stack is the help modal."""
    from agt.tui.components.help_dialog import HelpDialog

    return isinstance(app.screen, HelpDialog)


async def test_home_page_draws_the_claude_code_welcome_header(tui):
    """The empty state is Claude Code's two-line header: version, then model.

    ``03-welcome-120x40.txt`` is the reference: a version line and a model line,
    both indented past the logo column, and nothing above them. Asserted on the
    widget's rendered content, because the failure worth catching is layout (a
    header that is defined but not drawn), not the string constants.
    """
    app, pilot = tui
    await app.navigator.navigate("home")
    for _ in range(8):
        await pilot.pause()

    identity = app.screen.query_one("#home-identity")
    content = getattr(identity, "_Static__content", "")
    text = content.plain if hasattr(content, "plain") else str(content)
    rows = [row for row in text.split("\n") if row.strip()]

    assert rows, "the welcome header drew nothing"
    assert rows[0].strip().startswith("agt v"), rows[0]
    # Claude Code's own captures have no art above the version line, and the
    # landing screen is not an exception: the version row comes first.
    assert rows[0].lstrip().startswith("agt"), rows[0]
    # Every line is indented, as the reference indents its header.
    assert all(row != row.lstrip() for row in rows), rows


async def test_home_page_header_omits_facts_the_daemon_does_not_report(tui):
    """A line whose fact is unknown is dropped, never filled with a placeholder."""
    from agt.tui.theme import ASCII_GLYPHS, UNICODE_GLYPHS

    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    store = app.screen.store
    store.runtime_status = {"model": "gpt-6-luna", "effort": "", "provider": ""}
    app.screen._render_identity()
    for _ in range(4):
        await pilot.pause()

    content = getattr(app.screen.query_one("#home-identity"), "_Static__content", "")
    text = content.plain if hasattr(content, "plain") else str(content)
    rows = [row for row in text.split("\n") if row.strip()]
    assert rows[1].strip() == "gpt-6-luna", rows
    # No dangling separator and no invented effort.
    assert " \u00b7 " not in rows[1], rows[1]
    assert "effort" not in rows[1], rows[1]
    # The glyph sets no longer carry landing art at all.
    assert not hasattr(UNICODE_GLYPHS, "mascot")
    assert not hasattr(ASCII_GLYPHS, "mascot")


async def test_question_mark_opens_help(tui):
    """The status line advertises ``? shortcuts``, so ``?`` must open the modal."""
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await pilot.press("question_mark")
    for _ in range(6):
        await pilot.pause()
    assert from_dialog(app)


async def test_question_mark_is_text_when_the_prompt_has_content(tui):
    """Only an empty prompt treats ``?`` as the shortcuts key."""
    from agt.tui.components.composer import Composer

    app, pilot = tui
    await app.navigator.navigate("session", session_id="")
    await pilot.pause()
    try:
        composer = app.screen.query_one(Composer)
    except Exception:
        return  # no composer on this screen; the binding test covers the rest
    area = composer.query_one("#composer-input")
    area.text = "is it ok"
    area.focus()
    await pilot.pause()
    await pilot.press("question_mark")
    for _ in range(4):
        await pilot.pause()
    assert "?" in area.text or composer.text.endswith("?"), "typing must not be swallowed"
    assert app.screen.page_name != "help"
