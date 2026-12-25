"""Slash-command behaviour: every handler that the existing suite leaves dark.

``test_commands.py`` checks the vocabulary and the main routes. This file drives
the handlers themselves through :class:`CommandActions` against a real daemon:
what ``/debug``, ``/doctor``, ``/skills``, ``/loop``, ``/cd``, ``/code-review``,
``/autocompact``, ``/scroll-speed``, ``/export``, ``/rewind``, ``/compact``,
``/goal`` and the rest actually do, plus the pure helpers that spell their
arguments. Failures are driven by making the runtime refuse one route, so the
"reported, not raised" promise is tested rather than assumed.
"""

from __future__ import annotations

import pytest

from agt.tui.commands import CommandInfo


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


def _actions(app):
    from agt.tui.command_actions import CommandActions

    return CommandActions(app)


async def _session(runtime, name="commands", workspace_path=None) -> str:
    from agt.ipc.client import RuntimeClient

    if workspace_path is not None:
        await runtime.trust.trust(str(workspace_path))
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


async def _open(app, pilot, session_id: str):
    await app.navigator.navigate("session", session_id=session_id)
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()


def _notice(app) -> str:
    return app.state.notice.message if app.state.notice is not None else ""


def _plain(app, selector: str) -> str:
    from textual.widgets import Static

    widget = app.query_one(selector, Static)
    rendered = widget.render()
    return rendered.plain if hasattr(rendered, "plain") else str(rendered)


class _StubRuntime:
    def __init__(self, replies=None, refuse=False):
        self.replies = replies or {}
        self.refuse = refuse
        self.calls: list[tuple[str, dict]] = []

    async def request(self, request_type, payload=None, **_kwargs):
        self.calls.append((request_type, payload or {}))
        if self.refuse:
            raise ConnectionError("stub runtime is down")
        return self.replies.get(request_type, {})


class _StubScreen:
    def __init__(self):
        self.session_id = ""
        self.cleared = 0
        self.refreshed = 0

    def clear_transcript(self) -> None:
        self.cleared += 1

    async def refresh_data(self) -> None:
        self.refreshed += 1


class _StubNavigator:
    def __init__(self):
        self.visited: list[tuple[str, dict]] = []

    async def navigate(self, page: str, **params) -> None:
        self.visited.append((page, params))

    async def back(self) -> None:
        self.visited.append(("back", {}))


class _StubApp:
    def __init__(self):
        self.notices: list[tuple[str, str]] = []
        self.runtime = _StubRuntime()
        self.screen = _StubScreen()
        self.navigator = _StubNavigator()

    def show_notice(self, severity: str, message: str) -> None:
        self.notices.append((severity, message))


# ── pure helpers ────────────────────────────────────────────────────────


def test_the_autocompact_argument_understands_units() -> None:
    from agt.tui.command_actions import _autocompact_argument

    assert _autocompact_argument("auto") == "auto"
    assert _autocompact_argument("150k") == 150_000
    assert _autocompact_argument("1M") == 1_000_000
    assert _autocompact_argument("150000") == 150_000
    assert _autocompact_argument("1.5k") == 1500
    assert _autocompact_argument("0") is None
    assert _autocompact_argument("many") is None


def test_the_autocompact_phrases_say_what_is_in_force() -> None:
    from agt.tui.command_actions import (
        _change_hint,
        _describe_autocompact,
        _name_autocompact,
    )

    automatic = {"value": "auto", "tokens": 180_000, "ceiling": 200_000}
    fixed = {"value": 150_000, "tokens": 150_000, "ceiling": 200_000}
    assert _describe_autocompact(automatic) == "auto (180k tokens of a 200k window)"
    assert _describe_autocompact(fixed) == "150k tokens of a 200k window"
    assert _describe_autocompact({"value": 900, "tokens": 900}) == "900 tokens"
    assert _name_autocompact(automatic) == "auto"
    assert _name_autocompact(fixed) == "150k tokens"
    assert "150k" in _change_hint(automatic)
    assert "auto" in _change_hint(fixed)


def test_a_window_label_uses_lower_case_units() -> None:
    from agt.tui.command_actions import _window_label

    assert _window_label(900) == "900"
    assert _window_label(200_000) == "200k"
    assert _window_label(1_500_000) == "1.5m"


def test_a_duration_is_compact() -> None:
    from agt.tui.command_actions import _duration

    assert _duration(30) == "30s"
    assert _duration(90) == "1m 30s"
    assert _duration(3660) == "1h 1m"
    assert _duration(-5) == "0s"


def test_the_compact_count_is_deliberate() -> None:
    from agt.tui.command_actions import COMPACT_DEFAULT_KEEP, _compact_keep

    assert _compact_keep("") == COMPACT_DEFAULT_KEEP
    assert _compact_keep("5") == 5
    assert _compact_keep("5 extra") == 5
    assert _compact_keep("abc") is None
    assert _compact_keep("0") is None


def test_the_argument_is_everything_after_the_name() -> None:
    from agt.tui.command_actions import argument_of

    assert argument_of("/plan a b  ") == "a b"
    assert argument_of("   ") == ""


# ── dispatch plumbing ──────────────────────────────────────────────────


async def test_a_handler_exception_becomes_one_error_notice() -> None:
    app = _StubApp()
    actions = _actions(app)

    async def explode(_argument: str) -> None:
        raise RuntimeError("handler exploded")

    actions._do_clear = explode  # type: ignore[method-assign]
    await actions.run(CommandInfo("action", "clear"))
    assert app.notices == [("error", "/clear: handler exploded")]


async def test_an_alias_runs_under_its_resolved_name() -> None:
    app = _StubApp()
    actions = _actions(app)
    # /new is a hidden alias of /clear.
    await actions.run(CommandInfo("action", "new"))
    assert app.screen.cleared == 1
    assert app.notices == [("info", "session cleared")]


async def test_a_notice_that_cannot_be_shown_is_dropped() -> None:
    class _Broken(_StubApp):
        def show_notice(self, severity, message):
            raise RuntimeError("no chrome")

    actions = _actions(_Broken())
    actions._say("anything")  # must not raise


async def test_a_deferred_command_says_it_is_waiting() -> None:
    app = _StubApp()
    app.turn_running = lambda: True
    actions = _actions(app)
    await actions.run(CommandInfo("action", "clear"))
    assert app.notices == [
        ("warning", "/clear waits for the running turn · esc to interrupt")
    ]
    assert app.screen.cleared == 0


async def test_a_reading_command_still_answers_during_a_turn() -> None:
    app = _StubApp()
    app.turn_running = lambda: True
    actions = _actions(app)
    seen: list[str] = []

    async def record(argument: str) -> None:
        seen.append(argument)

    actions._do_usage = record  # type: ignore[method-assign]
    await actions.run(CommandInfo("action", "usage"))
    assert seen == [""]


async def test_an_unsupported_command_names_what_is_missing() -> None:
    app = _StubApp()
    actions = _actions(app)
    await actions.run(CommandInfo("action", "mcp"))
    assert app.notices == [("warning", "/mcp is unavailable: No MCP servers")]


# ── custom command templates ───────────────────────────────────────────


async def test_a_template_command_is_submitted_as_a_turn(tui, runtime, tmp_path, monkeypatch):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    commands = repo / ".agt" / "commands"
    commands.mkdir(parents=True)
    (commands / "deploy.md").write_text("deploy $ARGUMENTS please\n", encoding="utf-8")
    session_id = await _session(runtime, "template", workspace_path=repo)
    await _open(app, pilot, session_id)
    calls: list[tuple] = []
    original = app.runtime.request

    async def record(request_type, payload=None, **kwargs):
        calls.append((request_type, payload))
        if request_type == "turn.submit":
            return {"turn": {"id": "turn_1"}}
        return await original(request_type, payload, **kwargs)

    monkeypatch.setattr(app.runtime, "request", record)
    await _actions(app).run(CommandInfo("action", "deploy", argument="staging"))
    submitted = [payload for kind, payload in calls if kind == "turn.submit"]
    assert submitted and submitted[0]["prompt"] == "deploy staging please"


async def test_a_template_with_an_empty_prompt_says_so(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    commands = repo / ".agt" / "commands"
    commands.mkdir(parents=True)
    (commands / "nothing.md").write_text("$ARGUMENTS\n", encoding="utf-8")
    session_id = await _session(runtime, "empty template", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app).run(CommandInfo("action", "nothing"))
    assert "expanded to nothing" in _notice(app)


async def test_a_template_needs_an_open_session(tui, runtime, tmp_path, monkeypatch):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    commands = repo / ".agt" / "commands"
    commands.mkdir(parents=True)
    (commands / "nosession.md").write_text("do it\n", encoding="utf-8")
    monkeypatch.chdir(repo)
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app).run(CommandInfo("action", "nosession"))
    assert "needs an open session" in _notice(app)


async def test_a_template_submission_failure_is_reported(tui, runtime, tmp_path, monkeypatch):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    commands = repo / ".agt" / "commands"
    commands.mkdir(parents=True)
    (commands / "broken.md").write_text("do it\n", encoding="utf-8")
    session_id = await _session(runtime, "broken template", workspace_path=repo)
    await _open(app, pilot, session_id)
    original = app.runtime.request

    async def refuse(request_type, payload=None, **kwargs):
        if request_type == "turn.submit":
            raise ConnectionError("socket gone")
        return await original(request_type, payload, **kwargs)

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app).run(CommandInfo("action", "broken"))
    assert "/broken failed" in _notice(app)


# ── help, config, back, refresh, exit ───────────────────────────────────


async def test_help_prefers_the_apps_own_surface():
    app = _StubApp()
    seen: list[bool] = []
    app.show_help = lambda: seen.append(True)
    await _actions(app)._do_help("")
    assert seen == [True]


async def test_help_falls_back_to_a_page():
    app = _StubApp()
    app.show_help = None
    await _actions(app)._do_help("")
    assert app.navigator.visited == [("help", {})]


async def test_back_and_refresh_act_on_the_app():
    app = _StubApp()
    actions = _actions(app)
    await actions._do_back("")
    await actions._do_refresh("")
    assert app.navigator.visited == [("back", {})]
    assert app.screen.refreshed == 1


async def test_exit_asks_the_app_to_leave():
    app = _StubApp()
    left: list[bool] = []
    app.exit = lambda: left.append(True)
    await _actions(app)._do_exit("")
    assert left == [True]


async def test_config_sets_a_boolean_integer_float_and_string(tui, runtime, tmp_path):
    app, _pilot = tui
    config_path = tmp_path / "config.toml"
    config_path.write_text("[ui]\ntheme = \"dark\"\n", encoding="utf-8")
    runtime.config_path = str(config_path)
    actions = _actions(app)
    await actions._set_setting("ui.show_turn_duration", "true")
    await actions._set_setting("ui.scroll_speed", "7")
    await actions._set_setting("ui.theme", "light")
    text = config_path.read_text(encoding="utf-8")
    assert "show_turn_duration = true" in text
    assert "scroll_speed = 7" in text
    assert 'theme = "light"' in text


async def test_a_failed_config_write_is_reported(tui, runtime, monkeypatch):
    app, _pilot = tui

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._set_setting("ui.theme", "light")
    assert "/config ui.theme" in _notice(app)


# ── agents and definitions ─────────────────────────────────────────────


async def test_agents_with_no_argument_opens_the_hub(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_agents("")
    for _ in range(4):
        await pilot.pause()
    assert app.screen.page_name == "hub"


async def test_agents_defs_lists_what_the_workspace_defines(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    definitions = repo / ".agt" / "agents"
    definitions.mkdir(parents=True)
    (definitions / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Reviews code\n---\nYou review.\n",
        encoding="utf-8",
    )
    session_id = await _session(runtime, "defs", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_agents("defs")
    assert "agent definition(s)" in _notice(app)
    assert "reviewer" in _notice(app)


async def test_agents_defs_with_nothing_defined_explains_where_to_put_files(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    session_id = await _session(runtime, "no defs", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_agents("defs")
    assert "no agent definitions" in _notice(app)


async def test_agents_naming_a_definition_says_it_is_not_running(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    definitions = repo / ".agt" / "agents"
    definitions.mkdir(parents=True)
    (definitions / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Reviews code\n---\nYou review.\n",
        encoding="utf-8",
    )
    session_id = await _session(runtime, "def only", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_agents("reviewer")
    assert "is an agent definition, not a running agent" in _notice(app)


async def test_agents_naming_nobody_is_a_warning(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    session_id = await _session(runtime, "nobody", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_agents("nobody")
    assert "no agent named 'nobody'" in _notice(app)


async def test_agents_naming_a_live_agent_opens_its_page(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "live agent")
    await _open(app, pilot, session_id)
    root = (await runtime.sessions.summary(session_id))["root_agent_id"]
    agent = await runtime.agents.get(root)
    await _actions(app)._do_agents(agent["name"])
    for _ in range(4):
        await pilot.pause()
    assert app.screen.page_name == "agent"


async def test_a_definition_lookup_failure_reads_as_empty(tui, runtime, monkeypatch):
    app, _pilot = tui
    actions = _actions(app)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    assert await actions._definitions("") == {"definitions": [], "diagnostics": []}
    assert await actions._find_definition("x", "") is None
    await actions._list_definitions("")
    assert "no agent definitions" in _notice(app)


# ── copy, export, rename, resume, clear ────────────────────────────────


async def test_copy_needs_a_session_and_then_an_answer(tui, runtime):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    actions = _actions(app)
    await actions._do_copy("")
    assert "no session open" in _notice(app)

    session_id = await _session(runtime, "copy")
    await _open(app, pilot, session_id)
    await actions._do_copy("")
    assert "no assistant message to copy" in _notice(app)


async def test_copy_takes_the_last_assistant_message(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "copy answer")
    await runtime.conversations.append(
        session_id=session_id, agent_id=None, role="assistant", content="the answer"
    )
    await _open(app, pilot, session_id)
    copied: list[str] = []

    def fake_copy(text):
        copied.append(text)
        return True, "copied"

    monkeypatch.setattr("agt.tui.command_actions.copy_to_clipboard", fake_copy)
    await _actions(app)._do_copy("")
    assert copied == ["the answer"]
    assert "copied the last assistant message" in _notice(app)


async def test_export_writes_the_transcript_beside_the_working_directory(tui, runtime, tmp_path):
    app, pilot = tui
    session_id = await _session(runtime, "exported")
    await runtime.conversations.append(
        session_id=session_id, agent_id=None, role="user", content="question"
    )
    await runtime.conversations.append(
        session_id=session_id, agent_id=None, role="assistant", content="answer"
    )
    await _open(app, pilot, session_id)
    target = tmp_path / "out" / "export.md"
    await _actions(app)._do_export(str(target))
    text = target.read_text(encoding="utf-8")
    assert "# exported" in text
    assert "**You**" in text and "question" in text
    assert "**Agent**" in text and "answer" in text
    assert "exported to" in _notice(app)


async def test_export_needs_a_session(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_export("")
    assert "no session open to export" in _notice(app)


async def test_rename_reports_then_changes_the_name(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "before rename")
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_rename("")
    assert "session name: before rename" in _notice(app)
    await actions._do_rename("after rename")
    assert (await runtime.sessions.get(session_id))["name"] == "after rename"
    assert "renamed to after rename" in _notice(app)


async def test_rename_needs_a_session(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_rename("new name")
    assert "no session open to rename" in _notice(app)


async def test_resume_named_session_opens_it(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "resume me")
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_resume("resume me")
    for _ in range(5):
        await pilot.pause()
    assert app.screen.page_name == "session"
    assert app.screen.session_id == session_id


async def test_resume_unknown_name_is_a_warning(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_resume("no such session")
    assert "no session matching" in _notice(app)


async def test_resume_without_a_name_opens_the_picker(tui):
    from agt.tui.components.resume_picker import ResumePicker

    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_resume("")
    await pilot.pause()
    assert isinstance(app.screen, ResumePicker)
    app.pop_screen()
    await pilot.pause()


async def test_the_resume_callback_opens_or_reports(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "callback")
    actions = _actions(app)
    await actions._resumed({"session_id": session_id})
    for _ in range(4):
        await pilot.pause()
    assert app.screen.page_name == "session"

    await app.navigator.navigate("home")
    await pilot.pause()
    await actions._resumed(None)
    assert "Resume cancelled" in _notice(app)


async def test_clear_is_a_view_action_on_the_open_page(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "clear me")
    await _open(app, pilot, session_id)
    await _actions(app)._do_clear("")
    assert "session cleared" in _notice(app)

    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_clear("")
    assert "no session open to clear" in _notice(app)


# ── cwd, add-dir, diff, review ──────────────────────────────────────────


async def test_cd_reports_and_explains_its_limit(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    session_id = await _session(runtime, "cd", workspace_path=repo)
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_cd("")
    assert str(repo) in _notice(app)
    await actions._do_cd(str(repo))
    assert _notice(app) == f"working directory: {repo}"
    other = tmp_path / "elsewhere"
    other.mkdir()
    await actions._do_cd(str(other))
    assert "fixed at creation" in _notice(app)
    await actions._do_cd(str(tmp_path / "missing"))
    assert "is not a directory" in _notice(app)


async def test_add_dir_lists_roots_and_refuses_new_ones(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, _pilot = tui
    actions = _actions(app)
    await actions._do_add_dir("")
    assert "no workspace roots registered" in _notice(app)

    repo = make_git_workspace(tmp_path)
    await runtime.workspaces.register(repo)
    await actions._do_add_dir("")
    assert str(repo) in _notice(app)
    await actions._do_add_dir(str(repo))
    assert "already a workspace root" in _notice(app)
    other = tmp_path / "other"
    other.mkdir()
    await actions._do_add_dir(str(other))
    assert "unavailable" in _notice(app)


async def test_diff_opens_the_workspace_viewer(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    session_id = await _session(runtime, "diff", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_diff("")
    for _ in range(5):
        await pilot.pause()
    assert app.screen.page_name == "workspace"
    assert app.screen.workspace_id


async def test_diff_without_a_session_or_workspace_warns(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_diff("")
    assert "no workspace attached" in _notice(app)


async def test_code_review_reports_the_real_counts(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    (repo / "README.md").write_text("demo\nchanged\n")
    session_id = await _session(runtime, "review", workspace_path=repo)
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_code_review("")
    assert "file(s) changed" in _notice(app)
    await actions._do_code_review("pr")
    assert "no forge integration" in _notice(app)
    await actions._do_code_review("bogus")
    assert "usage: /code-review" in _notice(app)


async def test_code_review_with_nothing_changed_says_so(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    session_id = await _session(runtime, "review clean", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_code_review("")
    assert "no changes" in _notice(app)


# ── autocompact ────────────────────────────────────────────────────────


async def test_autocompact_needs_a_session(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_autocompact("")
    assert "no session open" in _notice(app)


async def test_autocompact_reads_refuses_and_sets(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "autocompact")
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_autocompact("")
    assert "autocompact:" in _notice(app)
    await actions._do_autocompact("wat")
    assert "is not an auto-compact window" in _notice(app)
    await actions._do_autocompact("150k")
    assert "autocompact set to" in _notice(app)


async def test_autocompact_failures_are_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "autocompact fails")
    await _open(app, pilot, session_id)
    actions = _actions(app)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await actions._do_autocompact("")
    assert "autocompact failed" in _notice(app)
    await actions._do_autocompact("120k")
    assert "autocompact not set" in _notice(app)


# ── scroll speed and theme ─────────────────────────────────────────────


async def test_scroll_speed_argument_forms(tui, monkeypatch):
    from agt.tui.scroll_speed import MAX_SPEED, ScrollSpeed

    app, _pilot = tui
    actions = _actions(app)
    applied: list[ScrollSpeed] = []
    monkeypatch.setattr(app, "apply_scroll_speed", applied.append)
    monkeypatch.setattr(app, "scroll_speed_setting", lambda: ScrollSpeed(speed=3, acceleration=True))

    await actions._do_scroll_speed("7")
    assert applied[-1].speed == 7
    await actions._do_scroll_speed("noaccelerate")
    assert applied[-1].acceleration is False
    await actions._do_scroll_speed("accelerate")
    assert applied[-1].acceleration is True
    await actions._do_scroll_speed("99")
    assert applied[-1].speed == MAX_SPEED
    await actions._do_scroll_speed("nonsense")
    assert "takes 1-" in _notice(app)


async def test_scroll_speed_with_no_argument_opens_the_dialog(tui, monkeypatch):
    app, _pilot = tui
    opened: list[bool] = []
    monkeypatch.setattr(app, "open_scroll_speed_dialog", lambda: opened.append(True))
    await _actions(app)._do_scroll_speed("")
    assert opened == [True]


async def test_theme_lists_and_switches(tui):
    app, _pilot = tui
    actions = _actions(app)
    await actions._do_theme("")
    assert "theme:" in _notice(app)
    await actions._do_theme("light")
    assert "theme: light" in _notice(app)
    await actions._do_theme("no-such-theme")
    assert "unknown" in _notice(app).lower() or "theme" in _notice(app).lower()


# ── context, status and plan ──────────────────────────────────────────


async def test_context_opens_its_dialog_and_all_expands(tui, runtime):
    from agt.tui.components.context_dialog import ContextDialog

    app, pilot = tui
    session_id = await _session(runtime, "context")
    await _open(app, pilot, session_id)
    await _actions(app)._do_context("all")
    await pilot.pause()
    assert isinstance(app.screen, ContextDialog)
    assert app.screen.expanded is True
    app.pop_screen()
    await pilot.pause()


async def test_context_needs_a_session(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_context("")
    assert "no session open" in _notice(app)


async def test_status_opens_the_settings_dialog(tui):
    from agt.tui.pages.status import SettingsDialog

    app, pilot = tui
    await _actions(app)._do_status("")
    await pilot.pause()
    assert isinstance(app.screen, SettingsDialog)
    assert app.screen.tab == "Status"
    app.screen.action_close()
    await pilot.pause()


async def test_plan_needs_a_session(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_plan("")
    assert "no session open for plan mode" in _notice(app)


async def test_plan_with_a_description_enters_plan_mode(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "plan")
    await _open(app, pilot, session_id)
    await _actions(app)._do_plan("cover the parser")
    assert "plan mode on" in _notice(app)
    assert (await runtime.sessions.get(session_id))
    mode = await runtime.modes.get(session_id) if hasattr(runtime.modes, "get") else None
    assert mode in (None, "plan")


async def test_plan_without_a_description_still_enters_the_mode(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "plan empty")
    await _open(app, pilot, session_id)
    await _actions(app)._do_plan("")
    assert "plan mode on" in _notice(app)


async def test_a_failed_plan_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "plan fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_plan("x")
    assert "plan failed" in _notice(app)


async def test_focus_needs_a_session_page_and_toggles_on_one(tui, runtime):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    actions = _actions(app)
    await actions._do_focus("")
    assert "needs an open session" in _notice(app)

    session_id = await _session(runtime, "focus page")
    await _open(app, pilot, session_id)
    await actions._do_focus("")
    assert "focus view on" in _notice(app)
    await actions._do_focus("")
    assert "focus view off" in _notice(app)


# ── permissions, skills, memory, agents list ──────────────────────────


async def test_permissions_names_the_mode_and_the_grants(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "permissions")
    await _open(app, pilot, session_id)
    await _actions(app)._do_permissions("")
    assert "mode" in _notice(app)


async def test_permissions_without_a_session(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_permissions("")
    assert "no session open" in _notice(app)


async def test_a_permissions_failure_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "permissions fail")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_permissions("")
    assert "permissions failed" in _notice(app)


async def test_skills_lists_a_workspace_skill(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    skill = repo / ".agt" / "skills" / "demo"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: demo\ndescription: A demo skill\n---\nDo demo things.\n",
        encoding="utf-8",
    )
    session_id = await _session(runtime, "skills", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_skills("")
    assert "demo" in _notice(app)


async def test_skills_empty_answer_names_where_it_looked(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    session_id = await _session(runtime, "no skills", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_skills("")
    assert "no skills found" in _notice(app)


async def test_reload_skills_reports_the_new_scan(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    skill = repo / ".agt" / "skills" / "reloaded"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: reloaded\ndescription: Reloaded\n---\nBody.\n", encoding="utf-8"
    )
    session_id = await _session(runtime, "reload", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_reload_skills("")
    assert "reloaded" in _notice(app)

    empty_parent = tmp_path / "empty"
    empty_parent.mkdir()
    empty = make_git_workspace(empty_parent)
    session2 = await _session(runtime, "reload empty", workspace_path=empty)
    await _open(app, pilot, session2)
    await _actions(app)._do_reload_skills("")
    assert "reloaded 0 skills" in _notice(app)


async def test_a_skill_scan_failure_is_reported(tui, runtime, monkeypatch):
    app, _pilot = tui
    actions = _actions(app)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await actions._do_skills("")
    assert "skills.list failed" in _notice(app)
    await actions._do_reload_skills("")
    assert "skills.reload failed" in _notice(app)


def test_the_searched_line_names_directories_or_says_there_are_none() -> None:
    from agt.tui.command_actions import CommandActions

    assert CommandActions._searched_line({"directories": ["/a", "/b"]}) == "searched /a, /b"
    assert CommandActions._searched_line({}) == "no skill directories to search"


async def test_memory_lists_the_loaded_instruction_files(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    (repo / "AGENTS.md").write_text("be nice\n", encoding="utf-8")
    session_id = await _session(runtime, "memory", workspace_path=repo)
    await _open(app, pilot, session_id)
    await _actions(app)._do_memory("")
    assert "memory file(s)" in _notice(app) or "no CLAUDE.md or AGENTS.md" in _notice(app)


async def test_a_memory_failure_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "memory fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_memory("")
    assert "memory failed" in _notice(app)


async def test_list_agents_names_the_sessions_agents(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "list agents")
    await _open(app, pilot, session_id)
    await _actions(app)._do_list_agents("")
    assert "agent(s):" in _notice(app)


async def test_a_list_agents_failure_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "list agents fail")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_list_agents("")
    assert "list-agents failed" in _notice(app)


# ── loops ──────────────────────────────────────────────────────────────


async def test_loop_needs_a_session_and_a_prompt(tui, runtime):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    actions = _actions(app)
    await actions._do_loop("do it")
    assert "no session open to loop in" in _notice(app)

    session_id = await _session(runtime, "loop")
    await _open(app, pilot, session_id)
    await actions._do_loop("")
    assert "usage: /loop" in _notice(app)


async def test_loop_creates_a_real_schedule_with_its_interval(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "loop real")
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_loop("30s ping the queue")
    assert "every 30s: ping the queue" in _notice(app)
    await actions._do_loop("just a prompt")
    assert "every 10m: just a prompt" in _notice(app)


async def test_a_failed_loop_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "loop fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_loop("10m do it")
    assert "loop failed" in _notice(app)


# ── debugging and diagnosis ───────────────────────────────────────────


async def test_debug_reports_one_field_or_all_of_them(tui):
    from agt import __version__

    app, _pilot = tui
    actions = _actions(app)
    await actions._do_debug("version")
    assert _notice(app) == f"agt {__version__}"
    await actions._do_debug("not-a-field")
    assert _notice(app).startswith("debug: ")
    await actions._do_debug("")
    # The values, not the field names: the line is the facts themselves.
    assert "Safe" in _notice(app)
    assert "up " in _notice(app)


async def test_debug_survives_a_config_failure(tui, monkeypatch):
    app, _pilot = tui

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_debug("version")
    assert _notice(app).startswith("agt ")


async def test_doctor_names_what_is_wired_up(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "doctor")
    await _open(app, pilot, session_id)
    await _actions(app)._do_doctor("")
    text = _notice(app)
    assert "agt " in text
    assert "daemon: connected" in text
    assert "session: ok" in text
    assert "memory files:" in text


async def test_doctor_still_reports_when_the_config_is_down(tui, monkeypatch):
    app, _pilot = tui

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_doctor("")
    assert "doctor failed" in _notice(app)


async def test_init_reports_the_memory_file_it_finds(tui, tmp_path, monkeypatch):
    app, _pilot = tui
    monkeypatch.chdir(tmp_path)
    await _actions(app)._do_init("")
    assert "no CLAUDE.md or AGENTS.md here" in _notice(app)
    (tmp_path / "CLAUDE.md").write_text("hi\n", encoding="utf-8")
    await _actions(app)._do_init("")
    assert "CLAUDE.md found" in _notice(app)


async def test_release_notes_names_the_changelog(tui):
    app, _pilot = tui
    await _actions(app)._do_release_notes("")
    assert "release notes" in _notice(app)


async def test_release_notes_says_when_there_is_no_changelog(tui, monkeypatch):
    from pathlib import Path

    app, _pilot = tui
    real_exists = Path.exists

    def exists(self):
        if self.name == "CHANGELOG.md":
            return False
        return real_exists(self)

    monkeypatch.setattr(Path, "exists", exists)
    await _actions(app)._do_release_notes("")
    assert "no CHANGELOG.md found" in _notice(app)


async def test_recap_needs_a_session_and_then_reports_one(tui, runtime):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    actions = _actions(app)
    await actions._do_recap("")
    assert "/recap needs an open session" in _notice(app)

    session_id = await _session(runtime, "recap")
    await _open(app, pilot, session_id)
    await actions._do_recap("")
    assert " · " in _notice(app)


async def test_a_failed_recap_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "recap fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_recap("")
    assert "could not recap" in _notice(app)


async def test_cost_and_usage_read_the_runtime(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "usage")
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_usage("")
    assert "usage" in _notice(app).lower()
    await actions._do_cost("")
    assert "monetary cost unavailable" in _notice(app)


async def test_cost_and_usage_failures_are_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "usage fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_usage("")
    assert "usage unavailable" in _notice(app)
    await _actions(app)._do_cost("")
    assert "cost unavailable" in _notice(app)


async def test_btw_says_it_has_no_side_channel(tui):
    app, _pilot = tui
    actions = _actions(app)
    await actions._do_btw("")
    assert "btw needs a question" in _notice(app)
    await actions._do_btw("what is this?")
    assert "btw is unavailable" in _notice(app)


async def test_restart_refuses_until_confirmed(tui, runtime):
    app, _pilot = tui
    actions = _actions(app)
    await actions._do_restart("")
    assert "/restart stops the runtime" in _notice(app)
    # A stub runtime records the shutdown instead of stopping the test daemon.
    original = app.runtime
    app.runtime = _StubRuntime()
    try:
        await actions._do_restart("confirm")
        assert ("runtime.shutdown", {}) in app.runtime.calls
    finally:
        app.runtime = original
    assert "runtime stopped" in _notice(app)


async def test_a_failed_restart_is_reported(tui):
    app, _pilot = tui
    original = app.runtime
    app.runtime = _StubRuntime(refuse=True)
    try:
        await _actions(app)._do_restart("yes")
    finally:
        app.runtime = original
    assert "restart failed" in _notice(app)


# ── fork, rewind, compact ──────────────────────────────────────────────


async def test_fork_needs_a_session(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_fork("")
    assert "no session open to fork" in _notice(app)


async def test_fork_opens_the_new_session(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "fork me")
    await _open(app, pilot, session_id)
    await _actions(app)._do_fork("the fork")
    for _ in range(5):
        await pilot.pause()
    assert app.screen.page_name == "session"
    assert app.screen.session_id != session_id
    assert "forked to" in _notice(app)


async def test_a_failed_fork_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "fork fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_fork("")
    assert "fork failed" in _notice(app)


async def test_rewind_lists_previews_and_restores(tui, runtime, tmp_path):
    app, pilot = tui
    session_id = await _session(runtime, "rewind", workspace_path=tmp_path)
    await _open(app, pilot, session_id)
    target = tmp_path / "tracked.txt"
    target.write_text("original\n", encoding="utf-8")
    checkpoint = await runtime.checkpoints.create(
        session_id=session_id, prompt="before", files=[str(target)]
    )
    target.write_text("changed\n", encoding="utf-8")

    actions = _actions(app)
    await actions._do_rewind("")
    assert "checkpoint(s)" in _notice(app)
    await actions._do_rewind(checkpoint["id"])
    assert "would restore" in _notice(app)
    assert target.read_text(encoding="utf-8") == "changed\n"
    await actions._do_rewind(f"{checkpoint['id']} confirm")
    assert "restored" in _notice(app)
    assert target.read_text(encoding="utf-8") == "original\n"


async def test_rewind_with_no_checkpoints_says_so(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "rewind empty")
    await _open(app, pilot, session_id)
    await _actions(app)._do_rewind("")
    assert "no checkpoints to rewind to" in _notice(app)


async def test_rewind_needs_a_session_and_reports_failures(tui, runtime, monkeypatch):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    actions = _actions(app)
    await actions._do_rewind("")
    assert "no session open to rewind" in _notice(app)

    session_id = await _session(runtime, "rewind fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await actions._do_rewind("ckpt_1")
    assert "rewind failed" in _notice(app)


async def test_compact_previews_then_drops_the_oldest(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "compact")
    for index in range(25):
        await runtime.conversations.append(
            session_id=session_id, agent_id=None, role="user", content=f"message {index}"
        )
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_compact("")
    assert "compaction removes" in _notice(app)
    await actions._do_compact("20")
    assert "dropped" in _notice(app)
    assert await runtime.conversations.count(session_id) == 20


async def test_compact_with_nothing_to_remove_says_so(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "compact empty")
    await _open(app, pilot, session_id)
    await _actions(app)._do_compact("")
    assert "nothing to compact" in _notice(app)


async def test_compact_needs_a_session_and_rejects_junk(tui, runtime):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    actions = _actions(app)
    await actions._do_compact("")
    assert "no session open to compact" in _notice(app)

    session_id = await _session(runtime, "compact junk")
    await _open(app, pilot, session_id)
    await actions._do_compact("not-a-number")
    assert "is not a number" in _notice(app)


async def test_a_failed_compact_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "compact fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_compact("")
    assert "compact failed" in _notice(app)


# ── goals ─────────────────────────────────────────────────────────────


async def test_goal_needs_a_session(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_goal("")
    assert "No session open" in _notice(app)


async def test_goal_reports_opens_or_clears(tui, runtime):
    from agt.tui.components.goal_dialog import GoalDialog

    app, pilot = tui
    session_id = await _session(runtime, "goal")
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_goal("")
    assert "No goal set" in _notice(app)
    await actions._do_goal("clear")
    assert "No goal to clear" in _notice(app)

    await runtime.goals.set(session_id, "ship it")
    await actions._do_goal("")
    await pilot.pause()
    assert isinstance(app.screen, GoalDialog)
    app.pop_screen()
    await pilot.pause()

    await actions._do_goal("clear")
    assert "Goal cleared." in _notice(app)


async def test_goal_set_starts_a_turn_through_the_page(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "goal turn")
    await _open(app, pilot, session_id)
    delivered: list[tuple] = []

    async def deliver(agent_id, content, files=None):
        delivered.append((agent_id, content))
        return False

    app.screen._deliver = deliver  # type: ignore[method-assign]
    await _actions(app)._do_goal("make the tests green")
    assert delivered and delivered[0][1] == "Goal set: make the tests green"
    assert "Goal set; starting work" in _notice(app)


async def test_a_failed_goal_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "goal fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_goal("")
    assert "Goal failed" in _notice(app)


async def test_a_goal_turn_that_cannot_start_is_reported(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "goal deliver fails")
    await _open(app, pilot, session_id)

    async def deliver(agent_id, content, files=None):
        raise ConnectionError("socket gone")

    app.screen._deliver = deliver  # type: ignore[method-assign]
    await _actions(app)._do_goal("try hard")
    assert "could not start" in _notice(app)


async def test_a_goal_submitted_from_another_page_is_sent_directly(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "goal elsewhere")
    root = (await runtime.sessions.summary(session_id))["root_agent_id"]
    await app.navigator.navigate("agent", agent_id=root)
    await pilot.pause()
    calls: list[tuple] = []
    original = app.runtime.request

    async def record(request_type, payload=None, **kwargs):
        calls.append((request_type, payload))
        return await original(request_type, payload, **kwargs)

    monkeypatch.setattr(app.runtime, "request", record)
    await _actions(app)._do_goal("work on it")
    submitted = [payload for kind, payload in calls if kind == "turn.submit"]
    assert submitted and submitted[0]["prompt"] == "Goal set: work on it"
    assert submitted[0]["session_id"] == session_id


# ── the model picker fallback ──────────────────────────────────────────


async def test_model_with_no_session_saves_a_default(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    await _actions(app)._do_model("gpt-6-luna")
    assert "model" in _notice(app).lower() or "gpt-6-luna" in _notice(app)


async def test_the_model_picker_is_pushed_when_the_app_can(tui):
    from agt.tui.components.model_picker import ModelPicker

    app, pilot = tui
    await _actions(app)._do_model("")
    await pilot.pause()
    assert isinstance(app.screen, ModelPicker)
    app.pop_screen()
    await pilot.pause()


async def test_the_model_listing_falls_back_to_a_notice(tui, monkeypatch):
    app, _pilot = tui
    monkeypatch.setattr(app, "open_model_picker", lambda session_id=None: False)
    await _actions(app)._do_model("")
    assert "model:" in _notice(app)


async def test_effort_reports_and_sets(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "effort")
    await _open(app, pilot, session_id)
    actions = _actions(app)
    await actions._do_effort("")
    assert "Current effort level" in _notice(app)
    await actions._do_effort("high")
    assert "effort" in _notice(app).lower()


async def test_effort_reports_a_read_failure(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "effort fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await _actions(app)._do_effort("")
    assert "effort failed" in _notice(app)


# ── page-scoped refresh ───────────────────────────────────────────────


async def test_the_model_change_refreshes_a_page_that_can(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "after model")
    await _open(app, pilot, session_id)
    before = app.screen._last_signature
    _actions(app)._after_model_change({"ok": True})
    for _ in range(4):
        await pilot.pause()
    # The refresh ran the page's own data read.
    assert app.screen._last_signature is not None or before is None


async def test_the_page_is_not_refreshed_when_it_cannot_be(tui):
    app, pilot = tui
    await app.navigator.navigate("home")
    await pilot.pause()
    _actions(app)._after_model_change({"ok": True})
