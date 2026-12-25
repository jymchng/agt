"""TUI tests using Textual's testing facilities (PRD 25.5)."""

from __future__ import annotations

from agt.ipc.client import RuntimeClient
from agt.providers.fake import ScriptStep, scripted_provider
from tests.fixtures.conftest import wait_for


async def test_app_connects_and_shows_home(tui_app):
    app, _pilot = tui_app
    await wait_for(lambda: _settled(app), timeout=10)
    assert app.screen is not None
    assert app.navigator is not None


def _settled(app) -> bool:
    return app.navigator is not None and len(app.screen_stack) >= 1


async def test_navigation_to_all_pages(tui_app):
    app, pilot = tui_app
    for page in ("sessions", "agents", "tasks", "workspace", "approvals", "activity", "settings", "home"):
        await app.navigator.navigate(page)
        await pilot.pause()
        assert app.screen.page_name == page, f"navigation to {page} failed"


async def test_back_navigation(tui_app):
    app, pilot = tui_app
    await app.navigator.navigate("sessions")
    await pilot.pause()
    assert app.screen.page_name == "sessions"
    await app.navigator.back()
    await pilot.pause()
    assert app.screen.page_name == "home"


async def test_the_exit_line_names_the_way_back(tui_app):
    """LAUNCH-13/CMD-03: detaching leaves one line naming the resume command."""
    app, _pilot = tui_app
    app.current_session_id = "ses_0123456789abcdef"
    app.turn_running = lambda: False
    assert app.exit_line() == "Resume this session with: agt --resume ses_0123456789abcdef"
    # A turn that survives the detach is called out; the daemon keeps running it.
    app.turn_running = lambda: True
    assert app.exit_line().endswith("(still running)")
    # No session, no line: there is nothing to resume.
    app.current_session_id = None
    assert app.exit_line() == ""


async def test_sessions_page_lists_created_session(tui_app, runtime):
    app, pilot = tui_app
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "visible-session"})
    await client.close()

    await app.navigator.navigate("sessions")
    await pilot.pause()
    await _refresh_screen(app, pilot)
    from textual.widgets import DataTable

    table = app.screen.query_one("#sessions-table", DataTable)
    await wait_for(lambda: table.row_count >= 1, timeout=10)
    assert created["session"]["id"] in {str(k.value) for k in table.rows}


async def _refresh_screen(app, pilot) -> None:
    if hasattr(app.screen, "refresh_data"):
        await app.screen.refresh_data()
    await pilot.pause()


async def test_session_page_composer_submit_sends_message(tui_app, runtime):
    """A typed prompt must reach the agent *and* come back as a visible reply.

    This used to assert on ``session.messages`` — the ``conversations`` table —
    which the inbox route wrote and the turn engine does not. So the test passed
    while a user typing ``hi`` saw nothing at all: the answer was never on the
    page. It now asserts what the user sees, through the route the page reads.
    """
    app, pilot = tui_app
    runtime.turn_engine.provider_factory = lambda _config: scripted_provider(
        [[ScriptStep("text", text="hello from the agent")]]
    )
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "composer-session"})
    session_id = created["session"]["id"]
    detail = await client.request("session.get", {"session_id": session_id})
    root = detail["agents"][0]["id"]
    await wait_for(
        lambda: _agent_ready_for(client, root, ("idle", "running")), timeout=25
    )
    await client.close()

    await app.navigator.navigate("session", session_id=session_id)
    await pilot.pause()
    from agt.tui.components.composer import Composer

    composer = app.screen.query_one("#session-composer", Composer)
    area = composer.query_one("#composer-input")
    area.text = "@main hello from the tui"
    composer.submit()
    await pilot.pause()
    # The turn runs for real against the scripted model; the reply must then be
    # reachable the way the page reads it, and land in the page's transcript.
    await wait_for(
        lambda: _answer_recorded(runtime, session_id, "hello from the agent", root),
        timeout=25,
    )
    await wait_for(lambda: _reply_on_screen(app, "hello from the agent"), timeout=15)


async def _agent_ready_for(client: RuntimeClient, agent_id: str, statuses) -> bool:
    detail = await client.request("agent.get", {"agent_id": agent_id})
    return detail["agent"]["status"] in statuses


async def _answer_recorded(runtime, session_id: str, needle: str, agent_id: str = "") -> bool:
    """``items.list`` holds the answer — the store the transcript is built from."""
    _ = agent_id
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        items = await client.request("items.list", {"session_id": session_id})
    finally:
        await client.close()
    return any(needle in str(item.get("content") or "") for item in items["items"])


def _reply_on_screen(app, needle: str) -> bool:
    """The page's transcript renders the answer as text, not just as data."""
    rows = app.screen._transcript.render(100)
    return any(needle in row.plain for row in rows)


async def test_command_palette_opens_and_closes(tui_app):
    app, pilot = tui_app
    app.action_palette()
    await pilot.pause()
    from agt.tui.components.command_palette import CommandPalette

    assert isinstance(app.screen, CommandPalette)
    app.screen.action_close()
    await pilot.pause()
    assert not isinstance(app.screen, CommandPalette)


async def test_slash_command_navigation(tui_app):
    app, pilot = tui_app
    await app.run_slash_command("/approvals")
    await pilot.pause()
    assert app.screen.page_name == "approvals"


async def test_runtime_event_updates_store(tui_app, runtime):
    app, _pilot = tui_app
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "evented"})
    await client.close()
    await wait_for(
        lambda: created["session"]["id"] in app.state.sessions
        or bool(app.state.activity), timeout=10
    )
    assert len(app.state.activity) >= 1


async def test_terminal_resize(tui_app):
    app, pilot = tui_app
    await pilot.resize_terminal(80, 24)
    await pilot.pause()
    assert app.size == (80, 24)
    # Pages remain functional after resize.
    await app.navigator.navigate("sessions")
    await pilot.pause()
    assert app.screen.page_name == "sessions"


async def test_session_page_shows_only_the_conversation(tui_app, runtime):
    """The page carries the transcript and the composer, nothing else.

    The summary line ("◆ active · 1 agent · 0 tasks · root main") and the
    "── agents ──" table were removed on request: the agents have their own page
    (g), so repeating them above the prompt was clutter. This test keeps them
    from creeping back, since the widgets were the only thing rendering them.
    """
    app, pilot = tui_app
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "bare-session"})
    session_id = created["session"]["id"]
    await client.close()

    await app.navigator.navigate("session", session_id=session_id)
    await pilot.pause()

    ids = {widget.id for widget in app.screen.walk_children()}
    assert "session-summary" not in ids, "the summary line was removed on request"
    assert "session-agents" not in ids, "the agents table was removed on request"
    assert "session-agents-head" not in ids
    assert "conversation" in ids and "session-composer" in ids

    screen = "\n".join(
        "".join(strip.text for strip in line)
        for line in app.screen._compositor.render_strips()
    )
    for gone in ("◆ active", "0 tasks", "── agents"):
        assert gone not in screen, f"{gone!r} should no longer be on the session page"


async def test_launch_trust_prompt_accepts_workspace(tui_app, runtime, tmp_path, monkeypatch):
    from agt.tui.components.workspace_trust import WorkspaceTrustDialog

    workspace = tmp_path / "trusted-on-launch"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    app, _pilot = tui_app
    async def accept(dialog):
        assert isinstance(dialog, WorkspaceTrustDialog)
        assert dialog.path == str(workspace.resolve())
        return True
    app.push_screen_wait = accept
    page, params = await app._landing_page()
    assert page == "session"
    assert await runtime.trust.is_trusted(str(workspace))
    assert params["session_id"]


async def test_launch_trust_prompt_declines_without_session(tui_app, runtime, tmp_path, monkeypatch):
    from agt.tui.components.workspace_trust import WorkspaceTrustDialog

    workspace = tmp_path / "declined-on-launch"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    app, _pilot = tui_app
    async def decline(dialog):
        assert isinstance(dialog, WorkspaceTrustDialog)
        return False
    app.push_screen_wait = decline
    before = len((await runtime.sessions.list()) or [])
    page, params = await app._landing_page()
    assert page == app.default_page and params == {}
    assert len((await runtime.sessions.list()) or []) == before
    assert not await runtime.trust.is_trusted(str(workspace))
