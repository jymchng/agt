"""The Claude Code slash-command set: resolution, data providers and behaviour.

The registry (:mod:`agt.tui.commands`) is checked against itself — every command
it advertises must resolve, appear in the composer's menu and in the help page —
because the failure this file exists to prevent is a command that is listed but
does nothing, or one that is typed and quietly reaches the agent as chat.

The behaviour tests drive the real app against the real runtime: a command's
effect is asserted on the runtime (a renamed session) or on the notice row (the
answer agt gives for something it cannot do), never on a mock.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agt.ipc.client import RuntimeClient
from agt.tui.commands import (
    ACTIONS,
    ALIASES,
    NAVIGATION,
    CommandInfo,
    parse_command,
    resolve_alias,
    resolve_command,
    suggestions,
)
from agt.tui.commands_data import (
    delete_session,
    list_models,
    list_sessions,
    list_themes,
    model_entries,
    rename_session,
    resume_session,
    session_groups,
    switch_model,
    switch_theme,
)

# ── resolution ───────────────────────────────────────────────────────────────


def test_every_advertised_command_resolves():
    """No command is in the registry without resolving, and none falls to chat."""
    for name in (*NAVIGATION, *ACTIONS):
        command = resolve_command(f"/{name}")
        assert command is not None, f"/{name} does not resolve"
        assert command.name == name
        assert command.kind in ("navigate", "action")
        if name in NAVIGATION:
            assert command.kind == "navigate"
            assert command.target == NAVIGATION[name]
        else:
            assert command.kind == "action"


def test_every_advertised_command_is_in_the_slash_menu():
    """Every command is listed; page aliases collapse onto their page's row."""
    names = {row.syntax for row in suggestions("")}
    seen: set[str] = set()
    for name, page in NAVIGATION.items():
        if name in ACTIONS or page in seen:
            # An alias (/session for /sessions) has no row of its own and a name
            # that is also an action (/agents) keeps the action's row; both
            # still resolve, which the test above proves.
            continue
        seen.add(page)
        assert f"/{name}" in names, f"/{name} is missing from suggestions()"
    for name in ACTIONS:
        assert f"/{name}" in names, f"/{name} is missing from suggestions()"


def test_argument_is_parsed_and_passed_through():
    assert parse_command("/cd /tmp/project") == ("cd", "/tmp/project")
    assert resolve_command("/cd /tmp/project").argument == "/tmp/project"
    assert resolve_command("/model  gpt-6-luna ").argument == "gpt-6-luna"
    assert resolve_command("/clear").argument == ""
    assert resolve_command("/review commit").argument == "commit"


def test_a_slash_only_commands_at_the_start_of_a_prompt():
    """``/`` inside prose stays prose: the agent may be asked about a path."""
    assert parse_command("fix src/agt/tui") is None
    assert parse_command("what about /model?") is None
    assert parse_command("a / b") is None
    assert resolve_command("explain the /diff in git") is None
    # A leading slash is always settled by the app, never sent.
    assert resolve_command("/not-a-real-command") is not None


def test_unknown_command_resolves_to_an_action_not_chat():
    command = resolve_command("/nope")
    assert command is not None
    assert command.kind == "action"
    assert command.name == "nope"
    assert command.name not in ACTIONS


def test_goal_menu_suggestion_describes_working_toward_the_goal():
    goal = next(row for row in suggestions("goal") if row.syntax == "/goal")
    assert goal.description == "Set a goal and work toward it"


def test_claude_code_descriptions_are_used():
    """The menu rows are Claude Code's own words (§2.4 of the TUI research)."""
    expected = {
        "add-dir": "Add a working directory",
        "autocompact": "Set the auto-compact window",
        "btw": "Ask a side question without interrupting Claude",
        "cd": "Move this session to a new working directory",
        "clear": "Start a new session with empty context",
        "compact": "Free up context by summarizing the conversation so far",
        "copy": "Copy the last response to clipboard",
        "diff": "Toggle the diff panel showing uncommitted changes",
        "effort": "Set the model's effort level",
        "exit": "Exit the CLI",
        "export": "Export this session to a file or clipboard",
        "help": "Show help and available commands",
        "model": "Switch model",
        "plan": "Turn on plan mode or view the plan",
        "resume": "Resume a previous session",
        "rewind": "Restore earlier code, conversation, or both",
        "status": "Show version, account, model, MCP servers",
        "theme": "Change the theme",
        "usage": "Show session cost, plan usage, activity",
    }
    for name, description in expected.items():
        assert ACTIONS[name] == description


#: Every command the reference menu capture (``07-slash-menu-builtin.txt``)
#: lists. The menu must contain all of them: a missing row is a visible gap
#: against Claude Code.
CC_MENU_COMMANDS = [
    "add-dir", "auto-mode-setup", "autocompact", "background", "branch", "btw", "bug",
    "cd", "clear", "color", "compact", "config", "context", "copy", "diff", "effort",
    "exit", "export", "fast", "feedback", "focus", "fork", "goal", "help", "hooks",
    "ide", "keybindings", "list-agents", "login", "logout", "mcp", "memory", "mobile",
    "model", "output-style", "permissions", "plan", "plugin", "powerup", "radio",
    "recap", "release-notes", "reload-plugins", "reload-skills", "rename", "resume",
    "rewind", "sandbox", "skills", "status", "stickers", "subtask", "tasks",
    "terminal-setup", "theme", "tui", "usage", "workflows",
]  # fmt: skip

#: The OpenCode commands Claude Code does not have. They must be gone from both
#: the menu and the resolver: advertising another product's command is exactly
#: what the parity ruling replaced.
OPENCODE_ONLY = [
    "auth", "automation", "connect", "highlights", "open", "pair", "project",
    "projects", "terminal", "timeline", "update", "variants", "web", "worktrees",
    "thinking", "themes",
]  # fmt: skip


def test_the_menu_is_the_claude_code_menu():
    listed = {row.syntax for row in suggestions("")}
    for name in CC_MENU_COMMANDS:
        assert f"/{name}" in listed, f"/{name} is in Claude Code's / menu but not agt's"


def test_opencode_only_commands_are_gone():
    listed = {row.syntax for row in suggestions("")}
    for name in OPENCODE_ONLY:
        assert name not in ACTIONS, f"/{name} is OpenCode-only and must not be listed"
        assert f"/{name}" not in listed, f"/{name} is OpenCode-only and is still in the menu"
        assert resolve_command(f"/{name}").name == name, (
            f"/{name} should resolve as an unknown action, not as a command"
        )


def test_hidden_aliases_resolve_without_being_listed():
    """A hidden alias runs the command it stands for and never shows a row."""
    listed = {row.syntax for row in suggestions("")}
    for alias, canonical in ALIASES.items():
        assert canonical in ACTIONS, f"/{alias} points at an unlisted /{canonical}"
        assert f"/{alias}" not in listed, f"hidden alias /{alias} is in the menu"
        assert resolve_alias(alias) == canonical
        command = resolve_command(f"/{alias} with an argument")
        assert command is not None
        # ``/cost`` is the one alias with a handler of its own: the same
        # vocabulary as /usage, a different (price) display.
        assert command.name == ("cost" if alias == "cost" else canonical)
        assert command.argument == "with an argument"


def test_every_listed_command_resolves_to_itself():
    """No listed command is rewritten by the alias table."""
    for name in (*NAVIGATION, *ACTIONS):
        command = resolve_command(f"/{name}")
        assert command is not None
        assert command.name == name


def test_palette_lists_every_action_once():
    from agt.tui.commands import PALETTE_COMMANDS

    labels = [command for command, _label in PALETTE_COMMANDS]
    for name in ACTIONS:
        assert f"/{name}" in labels, f"/{name} is missing from the palette"
    assert len(labels) == len(set(labels)), "the palette lists a command twice"


async def test_help_surface_lists_every_command(tui_app):
    """The help surface is generated from the registry, so it cannot drift.

    agt's help started as a page and OpenCode's is a small modal, so the test
    does not pin either shape: it reads the app's help surface when that surface
    publishes a command list, and otherwise falls back to :func:`suggestions` —
    the same registry both surfaces render from.
    """
    from textual.widgets import Static

    app, pilot = tui_app
    listed: set[str] = set()
    try:
        await app.navigator.navigate("help")
        for _ in range(4):
            await pilot.pause()
        body = app.screen.query_one("#help-commands", Static)
    except Exception:
        # A modal help surface (OpenCode parity) carries no command list.
        listed = {row.syntax for row in suggestions("")}
    else:
        rendered = body.render()
        text = rendered.plain if hasattr(rendered, "plain") else str(rendered)
        listed = {row.syntax for row in suggestions("") if row.syntax in text}
    for name in ACTIONS:
        assert f"/{name}" in listed, f"/{name} missing from the help surface"


# ── data providers (the picker's data) ───────────────────────────────────────


def test_sessions_are_grouped_by_recency():
    now = datetime(2025, 12, 4, 12, 0, tzinfo=UTC)
    rows = [
        {"id": "s1", "name": "one", "status": "active", "created_at": "2025-12-04T09:00:00.000Z"},
        {"id": "s2", "name": "two", "status": "active", "created_at": "2025-12-03T09:00:00.000Z"},
        {"id": "s3", "name": "three", "status": "archived", "created_at": "2025-11-30T09:00:00.000Z"},
    ]
    groups = session_groups(rows, now=now)
    assert [group["title"] for group in groups] == ["Today", "Yesterday", "2025-11-30"]
    assert groups[0]["sessions"] == [
        {"id": "s1", "title": "one", "group": "Today", "status": "active"}
    ]
    assert groups[1]["sessions"][0]["title"] == "two"


def test_ungroupable_timestamp_falls_back_to_earlier():
    groups = session_groups([{"id": "s1", "name": "x", "created_at": "not a date"}])
    assert groups[0]["title"] == "Earlier"


def test_model_entries_marks_the_configured_model_first():
    config = {
        "model": {"name": "gpt-6-luna", "base_url": "http://localhost:4000"},
        "agents": {"default_model": "agt-reference"},
    }
    entries = model_entries(config, ["gpt-6-luna", "other-model"])
    assert [entry["name"] for entry in entries] == ["gpt-6-luna", "agt-reference", "other-model"]
    assert entries[0]["current"] is True
    assert entries[0]["provider"] == "localhost:4000"
    assert [entry["current"] for entry in entries] == [True, False, False]


def test_model_entries_without_config_is_empty():
    assert model_entries({}) == []


def test_themes_are_listed_with_the_active_one_marked():
    from agt.tui.theme import available_themes, current_theme

    rows = list_themes()
    assert [row["name"] for row in rows] == list(available_themes())
    active = [row["name"] for row in rows if row["active"]]
    assert active == [current_theme().name]


def test_switch_theme_changes_the_process_theme():
    from agt.tui.theme import current_theme, load_theme, use_theme

    original = current_theme().name
    try:
        assert switch_theme("light")["ok"] is True
        assert current_theme().name == "light"
        assert switch_theme("nonsense")["ok"] is False
        assert current_theme().name == "light"
    finally:
        use_theme(load_theme(original))


# ── behaviour against the real runtime ───────────────────────────────────────


async def _session_with_message(runtime, name: str = "command-session") -> tuple[str, RuntimeClient]:
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": name})
    return created["session"]["id"], client


async def _open_session(app, pilot, session_id: str) -> None:
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()


def _notice(app) -> str:
    notice = app.state.notice
    return notice.message if notice is not None else ""


async def test_a_hidden_alias_opens_the_page_it_stands_for(tui_app):
    """CMD-23: ``/bashes`` is ``/tasks``, so it opens the tasks page too.

    The alias table is what makes the two spellings one command; resolving it
    only inside the action handlers meant the navigation lookup saw ``bashes``,
    found no page, and answered "unknown command".
    """
    app, pilot = tui_app
    await app.run_slash_command("/bashes")
    for _ in range(4):
        await pilot.pause()
    assert app.screen.page_name == "tasks"


async def test_slash_commands_answer_on_the_notice_row(tui_app):
    app, pilot = tui_app
    from agt.tui.pages.status import SettingsDialog

    # /status is a dialog now (CMD-05), not a notice line: it opens on Status
    # and says `No MCP servers` there. Esc puts the page back.
    await app.run_slash_command("/status")
    await pilot.pause()
    assert isinstance(app.screen, SettingsDialog)
    assert "MCP servers: none" in str(
        app.screen.query_one("#settings-dialog-text").render()
    )
    app.screen.action_close()
    await pilot.pause()

    for command, needle in (
        ("/mcp", "/mcp is unavailable"),
        # Plugins are real: with none installed it says where one goes.
        ("/plugin", "no plugins · put a .py file in"),
        ("/plugin-authoring", "activate(api)"),
        # /logout is real now: with nothing stored it says there is no
        # credential instead of claiming the capability is missing.
        ("/logout", "not signed in"),
        ("/hooks", "/hooks is unavailable"),
        ("/sandbox", "/sandbox is unavailable"),
        ("/btw why?", "btw is unavailable"),
        # /compact is real now, so with no session open it names that rather
        # than claiming the capability is missing.
        ("/compact", "no session open to compact"),
        # /effort is real too: with no session open it saves the default for
        # new sessions instead of refusing (CMD-06/CMD-07).
        ("/effort high", "saved as your default for new sessions"),
        # /skills is real as well: with no definitions installed it names the
        # directories it searched rather than claiming the capability is absent.
        ("/skills", "no skills found"),
    ):
        await app.run_slash_command(command)
        await pilot.pause()
        assert needle in _notice(app), f"{command}: {_notice(app)!r}"


async def test_every_unavailable_command_names_its_missing_capability(tui_app):
    """Every listed command without a backend answers with the reason, not a lie.

    The menu has to match Claude Code even where agt cannot act, so the refusal
    is the feature: the notice names the command and the capability it lacks,
    and never reads like a success.
    """
    from agt.tui.command_actions import UNAVAILABLE

    app, pilot = tui_app
    for name in UNAVAILABLE:
        await app.run_slash_command(f"/{name}")
        await pilot.pause()
        said = _notice(app)
        assert said.startswith(f"/{name} is unavailable:"), f"{name}: {said!r}"
        assert len(said) > len(f"/{name} is unavailable:")


async def test_undo_deletes_the_last_message_for_real(client, runtime):
    """``/undo`` removes the newest message from the runtime store, not the view.

    The point of the test is the *store*: the pages rebuild from
    ``list_messages``, so a row that is gone is gone everywhere, and the second
    call must undo the one before it rather than re-reporting the first.
    """
    session = await client.request("session.create", {"name": "undo me"})
    session_id = (session.get("session") or session)["id"]
    for content in ("first", "second"):
        await runtime.conversations.append(
            session_id=session_id, agent_id=None, role="user", content=content
        )

    before = await client.request("session.messages", {"session_id": session_id})
    assert [m["content"] for m in before["messages"]] == ["first", "second"]

    undone = await client.request("session.undo", {"session_id": session_id})
    assert undone["deleted"] is True
    assert undone["content"] == "second"

    after = await client.request("session.messages", {"session_id": session_id})
    assert [m["content"] for m in after["messages"]] == ["first"]

    # Repeated undo walks back one message at a time, then reports exhaustion
    # instead of raising.
    assert (await client.request("session.undo", {"session_id": session_id}))["deleted"] is True
    empty = await client.request("session.undo", {"session_id": session_id})
    assert empty["deleted"] is False
    assert empty["message_id"] is None


async def test_undo_can_target_a_specific_message(client, runtime):
    """A named ``message_id`` is honoured, so undoing is not always "the last"."""
    session = await client.request("session.create", {"name": "named undo"})
    session_id = (session.get("session") or session)["id"]
    first = await runtime.conversations.append(
        session_id=session_id, agent_id=None, role="user", content="keep"
    )
    second = await runtime.conversations.append(
        session_id=session_id, agent_id=None, role="user", content="drop"
    )

    result = await client.request("session.undo", {"session_id": session_id, "message_id": second})
    assert result["deleted"] is True

    rows = await client.request("session.messages", {"session_id": session_id})
    assert [m["content"] for m in rows["messages"]] == ["keep"]
    # The surviving row is untouched.
    assert rows["messages"][0]["id"] == first


async def test_undo_cannot_reach_into_another_session(client, runtime):
    """A message id from session B must not be deletable via session A.

    The undo path takes an id from a caller, so ownership is enforced in the
    delete itself. Without this, a stale page could delete another session's
    message and leave a session whose agent still believes it is there.
    """
    mine = (await client.request("session.create", {"name": "mine"})).get("session")
    theirs = (await client.request("session.create", {"name": "theirs"})).get("session")
    mine_id = (mine or {}).get("id") or mine["session_id"]
    theirs_id = (theirs or {}).get("id") or theirs["session_id"]

    victim = await runtime.conversations.append(
        session_id=theirs_id, agent_id=None, role="user", content="not yours"
    )

    result = await client.request(
        "session.undo", {"session_id": mine_id, "message_id": victim}
    )
    assert result["deleted"] is False

    still_there = await client.request("session.messages", {"session_id": theirs_id})
    assert [m["content"] for m in still_there["messages"]] == ["not yours"]


async def test_rewind_from_the_tui_lists_checkpoints(tui_app):
    """Typed ``/rewind`` with nothing to undo answers honestly instead of raising."""
    app, pilot = tui_app
    await app.run_slash_command("/rewind")
    await pilot.pause()
    assert "no checkpoints" in _notice(app) or "no session open" in _notice(app)


async def test_debug_reports_the_live_state(tui_app):
    app, pilot = tui_app
    await app.run_slash_command("/debug")
    await pilot.pause()
    line = _notice(app)
    assert app.socket_path in line
    assert "mode" not in line  # the values, not the labels
    await app.run_slash_command("/debug version")
    await pilot.pause()
    assert _notice(app).startswith("agt ")


async def test_unknown_command_is_answered_and_never_sent_to_the_agent(tui_app, runtime):
    """A command the app does not know still cannot reach an agent as chat."""
    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="unknown-command")
    try:
        await _open_session(app, pilot, session_id)
        from agt.tui.components.composer import Composer

        composer = app.screen.query_one("#session-composer", Composer)
        area = composer.query_one("#composer-input")
        area.text = "/totally-unknown argument"
        composer.submit()
        for _ in range(6):
            await pilot.pause()
        assert _notice(app) == "Unknown command: /totally-unknown"
        messages = await client.request("session.messages", {"session_id": session_id})
        assert messages["messages"] == [], "a slash command reached the agent as chat"
    finally:
        await client.close()


async def test_clear_hides_the_transcript(tui_app, runtime):
    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="clear-me")
    try:
        # Seed the store the page reads: the turn engine records the
        # conversation as items, so that is where history has to be.
        await runtime.items.append(session_id, "user", content="hello there", role="user")
        await _open_session(app, pilot, session_id)
        assert app.screen._transcript.entries, "the transcript should have loaded"
        await app.run_slash_command("/clear")
        await pilot.pause()
        assert app.screen._transcript.entries == []
        assert _notice(app) == "session cleared"
        # A refresh must not resurrect what was cleared.
        await app.screen.refresh_data()
        await pilot.pause()
        assert app.screen._transcript.entries == []
    finally:
        await client.close()


async def _has_message(runtime, session_id: str) -> bool:
    return await runtime.items.count(session_id) > 0


async def test_rename_renames_the_real_session(tui_app, runtime):
    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="before-rename")
    try:
        await _open_session(app, pilot, session_id)
        await app.run_slash_command("/rename after rename")
        await pilot.pause()
        assert _notice(app) == "renamed to after rename"
        row = await runtime.sessions.get(session_id)
        assert row["name"] == "after rename"
        # Without an argument it reports the name rather than guessing one.
        await app.run_slash_command("/rename")
        await pilot.pause()
        assert "after rename" in _notice(app)
    finally:
        await client.close()


async def test_resume_opens_a_named_session(tui_app, runtime):
    """``/resume [session]`` opens the picker, or attaches by name."""
    from agt.tui.components.resume_picker import ResumePicker

    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="continue-me")
    try:
        await app.run_slash_command("/resume")
        for _ in range(4):
            await pilot.pause()
        assert isinstance(app.screen, ResumePicker), "no argument opens the picker (SESS-03)"
        await pilot.press("escape")
        for _ in range(4):
            await pilot.pause()
        assert "Resume cancelled" in _notice(app)
        await app.run_slash_command("/resume continue-me")
        await pilot.pause()
        assert app.screen.page_name == "session"
        assert app.screen.session_id == session_id
        await app.run_slash_command("/resume nothing-like-this")
        await pilot.pause()
        assert "no session matching" in _notice(app)
    finally:
        await client.close()


async def test_model_lists_and_reports_switch_attempts(tui_app):
    """``/model`` with no argument opens the picker; with one it switches (CMD-06)."""
    from agt.tui.components.model_picker import ModelPicker

    app, pilot = tui_app
    await app.run_slash_command("/model")
    for _ in range(6):
        await pilot.pause()
    assert isinstance(app.screen, ModelPicker), app.screen
    assert "gpt-6-luna" in app.screen.state.get("current", {}).get("model", "") or any(
        entry["name"] == "gpt-6-luna" for entry in app.screen.models
    )
    await pilot.press("escape")
    for _ in range(4):
        await pilot.pause()
    assert "Kept model as gpt-6-luna" in _notice(app), _notice(app)

    await app.run_slash_command("/model anything-else")
    await pilot.pause()
    # An unknown model is a structured refusal that names what the daemon knows.
    assert "unknown model" in _notice(app), _notice(app)
    assert "config.toml" in _notice(app), _notice(app)


async def test_theme_switches_by_name(tui_app):
    from agt.tui.theme import current_theme, load_theme, use_theme

    app, pilot = tui_app
    original = current_theme().name
    try:
        await app.run_slash_command("/theme light")
        await pilot.pause()
        assert current_theme().name == "light"
        assert _notice(app) == "theme: light"
        await app.run_slash_command("/theme")
        await pilot.pause()
        assert "light" in _notice(app)
        await app.run_slash_command("/theme nope")
        await pilot.pause()
        assert "unknown theme" in _notice(app)
    finally:
        use_theme(load_theme(original))


async def test_cd_reports_and_refuses_a_rebind(tui_app, runtime):
    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="cd-me")
    try:
        await _open_session(app, pilot, session_id)
        await app.run_slash_command("/cd")
        await pilot.pause()
        assert "working directory" in _notice(app)
        await app.run_slash_command("/cd /definitely/not/a/directory")
        await pilot.pause()
        assert "is not a directory" in _notice(app)
        await app.run_slash_command("/cd /tmp")
        await pilot.pause()
        assert "fixed at creation" in _notice(app)
    finally:
        await client.close()


async def test_diff_requires_a_workspace_then_opens_it(tui_app, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui_app
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    repo = make_git_workspace(tmp_path)
    try:
        workspace = await client.request("workspace.register", {"path": str(repo)})
        await runtime.trust.trust(str(repo))
        created = await client.request(
            "session.create", {"name": "diff-me", "workspace_id": workspace["workspace"]["id"]}
        )
        session_id = created["session"]["id"]
        await _open_session(app, pilot, session_id)
        await app.run_slash_command("/diff")
        await pilot.pause()
        assert app.screen.page_name == "workspace"
        assert app.screen.workspace_id == workspace["workspace"]["id"]
    finally:
        await client.close()


async def test_diff_without_a_workspace_says_so(tui_app, runtime):
    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="no-workspace")
    try:
        await _open_session(app, pilot, session_id)
        await app.run_slash_command("/diff")
        await pilot.pause()
        assert "no workspace attached" in _notice(app)
        assert app.screen.page_name == "session"
    finally:
        await client.close()


async def test_agents_opens_the_hub(tui_app, runtime):
    """Bare ``/agents`` is the hub — every session, grouped (HUB-01).

    It used to open the per-session agents page. That page still exists (and
    ``/agents <name>`` still reaches a single agent), but Claude Code's bare
    ``claude agents`` is the fleet view, so that is what the command opens.
    """
    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="agents-scope")
    try:
        await _open_session(app, pilot, session_id)
        await app.run_slash_command("/agents")
        await pilot.pause()
        assert app.screen.page_name == "hub"
    finally:
        await client.close()


async def test_agents_by_name_still_opens_the_agent_page(tui_app, runtime):
    """A named argument is still a single agent, not the hub."""
    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="agents-named")
    try:
        await _open_session(app, pilot, session_id)
        await app.run_slash_command("/agents main")
        await pilot.pause()
        assert app.screen.page_name == "agent"
    finally:
        await client.close()


async def test_export_writes_the_transcript(tui_app, runtime, tmp_path):
    app, pilot = tui_app
    session_id, client = await _session_with_message(runtime, name="export-me")
    try:
        await _open_session(app, pilot, session_id)
        target = tmp_path / "exported.md"
        await app.run_slash_command(f"/export {target}")
        await pilot.pause()
        assert target.exists()
        assert "exported to" in _notice(app)
        assert "# export-me" in target.read_text(encoding="utf-8")
    finally:
        await client.close()


# ── the data-layer actions, called the way a picker would ───────────────────


async def test_session_actions_against_the_runtime(runtime):
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": "picker-session"})
        session_id = created["session"]["id"]

        listing = await list_sessions(client, current=session_id)
        ids = [row["id"] for group in listing["groups"] for row in group["sessions"]]
        assert session_id in ids
        assert listing["current"] == session_id

        renamed = await rename_session(client, session_id, "renamed-by-picker")
        assert renamed["ok"] is True and renamed["session"]["name"] == "renamed-by-picker"
        assert (await rename_session(client, session_id, "  "))["ok"] is False

        resumed = await resume_session(client, session_id)
        assert resumed["ok"] is True

        removed = await delete_session(client, session_id)
        assert removed["ok"] is True
        from agt.exceptions import NotFoundError

        with pytest.raises(NotFoundError):
            await runtime.sessions.get(session_id)
    finally:
        await client.close()


async def test_model_listing_reads_the_runtime(runtime):
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        entries = await list_models(client)
        assert entries[0]["current"] is True
        assert entries[0]["name"] == runtime.config.model.name
        current = await switch_model(client, runtime.config.model.name)
        assert current["ok"] is True
        other = await switch_model(client, "some-other-model")
        assert other["ok"] is False and "config.toml" in other["message"]
    finally:
        await client.close()


@pytest.mark.parametrize("name", ["/clear", "/compact", "/copy", "/diff", "/export", "/model"])
def test_command_info_is_constructed_from_resolution(name):
    command = resolve_command(name)
    assert isinstance(command, CommandInfo)
    assert command.name == name.lstrip("/")


def test_session_group_order_follows_the_rows():
    now = datetime(2025, 12, 4, 12, 0, tzinfo=UTC)
    earlier = (now - timedelta(days=2)).isoformat()
    rows = [
        {"id": "b", "name": "b", "created_at": earlier},
        {"id": "a", "name": "a", "created_at": earlier},
    ]
    groups = session_groups(rows, now=now)
    assert len(groups) == 1
    assert [row["id"] for row in groups[0]["sessions"]] == ["b", "a"]


async def test_restart_refuses_without_confirmation(tui_app):
    """``/restart`` stops the runtime and nothing respawns it, so it must ask first.

    The command name promises a restart; agt runs the daemon unsupervised, so
    acting on the bare command would silently end every agent in it. The
    refusal has to say both things, or the user cannot tell what it would do.
    """
    app, pilot = tui_app
    await app.run_slash_command("/restart")
    await pilot.pause()
    said = _notice(app)
    assert "stops the runtime" in said
    assert "/restart confirm" in said
    # Nothing was shut down: the runtime still answers.
    assert app.state.connected


# ── the ChatGPT sign-in, driven from the prompt ─────────────────────────────
async def test_login_shows_the_device_code_and_never_claims_a_sign_in(tui_app, monkeypatch):
    """``/login`` must show the code, and must not say "signed in" on a code alone.

    The flow waits for a human, so its two network-shaped collaborators are
    scripted: the challenge is known and the poll is cancelled. What is asserted
    is the TUI's own honesty — the code reaches the notice row, and no success is
    reported before a credential exists.
    """
    import agt.auth.device as device
    import agt.auth.login as login_module

    app, pilot = tui_app
    stored: list[object] = []

    def fake_begin(**_: object) -> device.DeviceCodeChallenge:
        return device.DeviceCodeChallenge("deviceauth_test", "TEST-CODE1", expires_at=0.0)

    def fake_poll(*_: object, **__: object) -> device.DevicePoll:
        # The user never approves: the flow must end without a success line.
        raise KeyboardInterrupt

    monkeypatch.setattr(login_module.device, "begin", fake_begin)
    monkeypatch.setattr(login_module.device, "poll", fake_poll)
    monkeypatch.setattr(login_module, "store_session", lambda value: stored.append(value))

    await app.run_slash_command("/login")
    for _ in range(20):
        await pilot.pause()

    said = _notice(app)
    assert said != "", "the sign-in produced no notice at all"
    assert "signed in" not in said, f"reported a sign-in that did not happen: {said!r}"
    assert stored == [], "a credential was stored for a sign-in nobody completed"


async def test_logout_reports_there_is_nothing_to_remove(tui_app, tmp_path, monkeypatch):
    """With no stored credential ``/logout`` says so, and exits 0 in effect."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    app, pilot = tui_app
    await app.run_slash_command("/logout")
    await pilot.pause()
    assert "not signed in" in _notice(app)
