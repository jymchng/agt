"""Plugins and the ``/`` namespace (docs/plugins/tui-commands.md).

Each test goes through what a user does — the menu, ``/help``, the dispatch, the
popup — and then unloads the plugin and looks again.
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path

import pytest
from textual.app import App, ComposeResult

import agt
from agt.plugins import NONE, PluginVeto, host
from agt.tui import commands as vocabulary
from agt.tui.app import AgtApp
from agt.tui.commands import (
    ACTIONS,
    ALIASES,
    NAVIGATION,
    PALETTE_COMMANDS,
    TABLE,
    argument_hint,
    resolve_command,
    suggestions,
)
from agt.tui.components.composer import Composer
from agt.tui.components.help_dialog import HelpDialog
from agt.tui.components.plugins_dialog import PluginsDialog, merge_plugins, plugin_lines
from agt.tui.emoji import complete, substitute
from agt.tui.mentions import Mention, agents_mention, file_references, route_mention, unknown_mention_at_start
from agt.tui.prompt_suggestions import ghost_for, placeholder_for
from agt.tui.spellcheck import underline_spans
from agt.tui.templates import CommandTemplate, load_templates
from tests.conftest import wait_for


def _notice(app) -> str:
    return app.state.notice.message if app.state.notice is not None else ""


def _menu(prefix: str = "") -> dict[str, str]:
    return {row.syntax: row.description for row in suggestions(prefix)}


@pytest.fixture
def user_dir():
    from agt.config.paths import config_file_path

    directory = config_file_path().parent / "plugins"
    directory.mkdir(parents=True)
    return directory


# ── the vocabulary ───────────────────────────────────────────────────────────
def test_every_builtin_command_can_run_or_says_why():
    from agt.tui.command_actions import CommandActions

    actions = CommandActions(app=None)
    for name, command in TABLE.items():
        assert command.run or command.page or command.unavailable, name
        if command.run is not None:
            assert callable(getattr(actions, f"_do_{name.replace('-', '_')}")), name


def test_a_command_joins_every_surface_and_leaves_with_its_plugin(plugin):
    before = _menu(), list(PALETTE_COMMANDS), dict(ALIASES)

    def deploy(actions, argument):
        """Ship it"""

    record = plugin(
        lambda api: api.registry("tui.commands").add(
            "deploy", {"run": deploy, "argument_hint": "<target>", "aliases": ["ship"]}
        )
    )
    assert _menu("dep") == {"/deploy": "Ship it"}
    assert ("/deploy", "Ship it") in list(PALETTE_COMMANDS)
    assert ("/deploy", "Ship it") in HelpDialog()._commands()
    assert argument_hint("deploy") == argument_hint("ship") == "<target>"
    assert resolve_command("/ship prod").name == "deploy"
    assert "/ship" not in _menu()

    host.unload(record.name)
    assert (_menu(), list(PALETTE_COMMANDS), dict(ALIASES)) == before


def test_a_page_command_navigates_and_reaches_the_palette(plugin):
    plugin(lambda api: api.registry("tui.commands").add("notes", {"page": "notes"}))
    assert NAVIGATION["notes"] == "notes"
    assert _menu("notes") == {"/notes": "Notes"}
    assert ("notes", "Go to Notes") in list(PALETTE_COMMANDS)


def test_an_unusable_entry_costs_only_itself(plugin):
    record = plugin(lambda api: api.registry("tui.commands").add("bad", {"colour": "red"}))
    assert "bad" not in TABLE
    assert "status" in TABLE
    assert "tui.commands /bad" in record.errors[0]


def test_the_menu_and_palette_are_filterable(plugin):
    def activate(api):
        api.filter("tui.commands.suggestions", lambda rows, prefix, **_: rows[:1] if prefix == "s" else None)
        api.filter("tui.palette.entries", lambda rows, **_: rows[:2])

    plugin(activate)
    assert len(suggestions("s")) == 1
    assert len(suggestions("t")) > 1
    assert len(PALETTE_COMMANDS) == 2


# ── running ──────────────────────────────────────────────────────────────────
async def test_sync_and_async_handlers_run(tui_app, plugin):
    app, _pilot = tui_app
    seen = []

    async def later(actions, argument):
        await asyncio.sleep(0)
        seen.append((actions.app, actions.session_id, argument))
        actions.say("done later", "success")

    def activate(api):
        api.registry("tui.commands").add("later", {"run": later, "aliases": "soon"})
        api.registry("tui.commands").add("now", lambda actions, argument: f"now {argument}")

    record = plugin(activate)
    await app.run_slash_command("/now x y")
    assert _notice(app) == "now x y"
    await app.run_slash_command("/soon z")
    assert _notice(app) == "done later"
    assert seen == [(app, "", "z")]

    host.unload(record.name)
    await app.run_slash_command("/now")
    assert _notice(app) == "Unknown command: /now"


async def test_a_builtin_is_wrapped_removed_and_backed(tui_app, plugin):
    app, _pilot = tui_app

    def activate(api):
        commands = api.registry("tui.commands")

        def louder(old):
            async def run(actions, argument):
                await old.run(actions, argument)
                actions.say(_notice(app).upper())

            return replace(old, run=run)

        commands.wrap("theme", louder)
        commands.remove("clear")
        commands.wrap("radio", lambda old: replace(old, run=lambda actions, argument: "la la la"))

    record = plugin(activate)
    await app.run_slash_command("/theme")
    assert _notice(app).startswith("THEME: ")
    await app.run_slash_command("/radio")
    assert _notice(app) == "la la la"
    for typed in ("/clear", "/new"):
        await app.run_slash_command(typed)
        assert _notice(app).startswith("Unknown command")
    assert "clear" not in ACTIONS

    host.unload(record.name)
    await app.run_slash_command("/theme")
    assert _notice(app).startswith("theme: ")
    await app.run_slash_command("/radio")
    assert _notice(app).startswith("/radio is unavailable")
    assert "clear" in ACTIONS


async def test_only_an_immediate_command_runs_during_a_turn(tui_app, plugin, monkeypatch):
    app, _pilot = tui_app

    def activate(api):
        api.registry("tui.commands").add("peek", {"run": lambda actions, argument: "peeked", "immediate": True})
        api.registry("tui.commands").add("poke", {"run": lambda actions, argument: "poked"})

    plugin(activate)
    monkeypatch.setattr(app, "turn_running", lambda: True)
    await app.run_slash_command("/peek")
    assert _notice(app) == "peeked"
    await app.run_slash_command("/poke")
    assert "waits for the running turn" in _notice(app)


async def test_a_failing_handler_is_a_notice_and_a_plugin_error(tui_app, plugin):
    app, _pilot = tui_app
    record = plugin(lambda api: api.registry("tui.commands").add("boom", lambda actions, argument: 1 / 0))
    await app.run_slash_command("/boom")
    assert _notice(app) == "/boom: division by zero"
    assert "/boom: ZeroDivisionError" in record.errors[0]


async def test_the_dispatch_is_an_operation(tui_app, plugin):
    app, _pilot = tui_app

    def activate(api):
        @api.around("tui.command.run")
        async def gate(call_next, app, text):
            if text.startswith("/exit"):
                raise PluginVeto("not today")
            if text.startswith("/broken"):
                raise RuntimeError("gate broke")
            await call_next(app, text.replace("/colour", "/theme"))

    record = plugin(activate)
    await app.run_slash_command("/exit")
    assert _notice(app) == "not today"
    await app.run_slash_command("/broken")
    assert _notice(app) == "/broken: gate broke"
    await app.run_slash_command("/colour")
    assert _notice(app).startswith("theme: ")
    host.unload(record.name)
    await app.run_slash_command("/colour")
    assert _notice(app).startswith("Unknown command")


async def test_doctor_debug_and_the_action_class_are_seams(tui_app, plugin):
    app, _pilot = tui_app

    def activate(api):
        def shout(Base):
            class Actions(Base):
                async def _do_init(self, argument):
                    self.say("mine")

            return Actions

        api.wrap_component("tui.command_actions", shout)
        api.filter("tui.doctor.checks", lambda checks, **_: [*checks, "coffee: hot"])
        api.filter("tui.debug.fields", lambda fields, **_: {**fields, "shell": "fish"})

    plugin(activate)
    await app.run_slash_command("/init")
    assert _notice(app) == "mine"
    await app.run_slash_command("/doctor")
    assert _notice(app).endswith("coffee: hot")
    await app.run_slash_command("/debug shell")
    assert _notice(app) == "fish"
    await app.run_slash_command("/debug")
    assert _notice(app).endswith("fish")


# ── /plugin and /reload-plugins ──────────────────────────────────────────────
async def test_plugin_dialog_shows_state_version_and_errors(tui_app, plugin, monkeypatch):
    app, pilot = tui_app
    monkeypatch.setattr(app.runtime, "methods", set())
    record = plugin(lambda api: None, name="good")
    record.version = "1.2"
    bad = plugin(lambda api: None, name="bad")
    bad.state, bad.error = "failed", "SyntaxError: nope"

    await app.run_slash_command("/plugin")
    for _ in range(4):
        await pilot.pause()
    assert isinstance(app.screen, PluginsDialog)
    shown = app.screen.query_one("#plugins-text").render().plain
    assert "good 1.2 · active" in shown
    assert "bad · failed" in shown
    assert "SyntaxError: nope" in shown
    assert "daemon did not report" in shown
    await pilot.press("escape")
    assert not isinstance(app.screen, PluginsDialog)


async def test_reload_reads_the_files_again_here_and_in_the_daemon(tui_app, user_dir, monkeypatch):
    app, _pilot = tui_app
    asked = []
    real = app.runtime.request

    async def request(method, payload=None, timeout=30.0):
        if method.startswith("plugins."):
            asked.append(method)
            return {
                "plugins": [{"name": "hi", "state": "failed", "error": "ImportError: x"}],
                "problems": ["/x: no such plugin path"],
                "restart_required": ["runtime.broker"],
            }
        return await real(method, payload, timeout)

    monkeypatch.setattr(app.runtime, "request", request)
    monkeypatch.setattr(app.runtime, "methods", {"plugins.list", "plugins.reload"})
    file = user_dir / "hi.py"
    file.write_text(
        "def activate(api):\n    api.registry('tui.commands').add('hi', lambda actions, argument: 'one')\n"
    )
    await app.run_slash_command("/reload-plugins")
    assert _notice(app) == (
        "reloaded 1 plugin(s) in the TUI and the daemon · failed: hi"
        " · restart the daemon to change runtime.broker"
    )
    for _ in range(4):
        await _pilot.pause()
    # What went wrong, on either side, is on the screen without another command.
    shown = app.screen.query_one("#plugins-text").render().plain
    assert "hi · active · daemon: failed" in shown and "daemon: ImportError: x" in shown
    assert "daemon: /x: no such plugin path" in shown and "restart the daemon to change runtime.broker" in shown
    await _pilot.press("escape")
    await app.run_slash_command("/hi")
    assert _notice(app) == "one"

    file.write_text(file.read_text().replace("'one'", "'two, now'"))
    await app.run_slash_command("/plugin reload")
    await app.run_slash_command("/hi")
    assert _notice(app) == "two, now"
    assert asked == ["plugins.reload", "plugins.reload"]


async def test_a_reload_names_the_installed_plugins_it_did_not_read(tui_app, user_dir, monkeypatch):
    app, _pilot = tui_app

    async def request(method, payload=None, timeout=30.0):
        return {"plugins": [{"name": "far", "state": "active", "kept": True}, {"name": "near", "state": "active"}]}

    monkeypatch.setattr(app.runtime, "request", request)
    monkeypatch.setattr(app.runtime, "methods", {"plugins.reload"})
    await app.run_slash_command("/reload-plugins")
    assert _notice(app).endswith("not read again; stop and start agt to change it: far")
    assert app.state.notice.severity == "success"


async def test_a_daemon_without_the_route_is_said_to_be_one(tui_app, user_dir, monkeypatch):
    app, _pilot = tui_app
    monkeypatch.setattr(app.runtime, "methods", set())
    await app.run_slash_command("/reload-plugins")
    assert "in the TUI only · the daemon did not reload: it is older" in _notice(app)


async def test_a_daemon_that_fails_to_reload_says_why(tui_app, user_dir, monkeypatch):
    app, _pilot = tui_app
    replies = [RuntimeError("no route"), {"plugins": [], "enabled": False, "reloaded": False}]

    async def request(method, payload=None, timeout=30.0):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(app.runtime, "request", request)
    monkeypatch.setattr(app.runtime, "methods", {"plugins.reload"})
    for why in ("no route", "plugins are off there; run agt stop and start agt again to use them"):
        await app.run_slash_command("/reload-plugins")
        assert _notice(app).endswith(f"in the TUI only · the daemon did not reload: {why}")


@pytest.mark.parametrize(
    ("here", "there", "said"),
    [
        (True, {"enabled": False, "active": 0}, "plugins are off in the running daemon"),
        (False, {"enabled": True, "active": 1}, "--no-plugins is not in effect in the running daemon"),
        (True, {"enabled": True, "active": 1}, ""),
        (False, {"enabled": False, "active": 0}, ""),
        (False, {"enabled": True, "active": 0}, ""),
        (True, None, ""),
    ],
)
async def test_attaching_to_a_daemon_that_differs_about_plugins_says_so(runtime, plugin, monkeypatch, here, there, said):
    """Through the real handshake and the TUI's own start."""
    if here:
        plugin(lambda api: None)
    monkeypatch.setattr("agt.runtime.api.plugin_summary", lambda: there)
    monkeypatch.setattr(host, "enabled", here)
    app = AgtApp(str(runtime.config.runtime.socket_path), start_session=False)
    told = []
    notify = app._notify
    monkeypatch.setattr(app, "_notify", lambda severity, message: (told.append(message), notify(severity, message)))
    async with app.run_test() as pilot:
        await wait_for(lambda: app.navigator is not None and app.screen.__class__.__name__ != "Screen")
        await pilot.pause()
    about = [message for message in told if "running daemon" in message]
    assert len(about) == bool(said) and all(said in message for message in about)
    assert all("agt stop" in message for message in about)


async def test_the_parts_of_the_tui_that_wait_for_a_restart_are_named(tui_app, user_dir):
    app, _pilot = tui_app
    (user_dir / "p.py").write_text(
        "def activate(api):\n"
        "    api.wrap_component('tui.navigator', lambda base: base)\n"
        "    api.wrap_component('tui.settings_dialog', lambda base: base)\n"
    )
    await app.run_slash_command("/reload-plugins")
    assert _notice(app).endswith("restart the TUI to change tui.navigator")


def test_merged_rows_show_where_a_plugin_differs():
    rows = merge_plugins(
        [{"name": "a", "state": "active", "version": "1", "errors": ["x (x3)"]}],
        [
            {"name": "a", "state": "failed", "error": "E: y", "errors": ["x (x40)"]},
            {"name": "b", "state": "active"},
        ],
    )
    lines = [line for line, _token in plugin_lines(rows)]
    assert lines == ["a 1 · active · daemon: failed", "  x (x3)", "  daemon: E: y", "b · active (daemon only)"]


# ── command files ────────────────────────────────────────────────────────────
def test_command_files_can_come_from_anywhere(plugin, tmp_path):
    (tmp_path / "more").mkdir()
    (tmp_path / "more" / "review.md").write_text("Look at $1")

    def activate(api):
        api.filter("tui.templates.directories", lambda dirs, **_: (*dirs, (str(tmp_path / "more"), "team")))
        api.filter("tui.templates.prompt", lambda prompt, template, **_: f"[{template.source}] {prompt}")

        @api.filter("tui.templates.loaded")
        def generated(found, **context):
            found.templates["gen"] = CommandTemplate("gen", "made up")
            return found

    record = plugin(activate)
    found = load_templates(str(tmp_path))
    assert found.names() == ["gen", "review"]
    assert found.get("review").prompt("x.py") == "[team] Look at x.py"
    host.unload(record.name)
    assert load_templates(str(tmp_path)).names() == []


def test_reading_command_files_does_not_load_textual():
    """The daemon's ``commands.list`` and every plugin's ``activate`` do this."""
    code = "import sys, agt.tui.templates, agt.tui.commands; sys.exit('textual' in sys.modules)"
    env = {**os.environ, "PYTHONPATH": str(Path(agt.__file__).parents[1])}
    assert subprocess.run([sys.executable, "-c", code], check=False, env=env).returncode == 0


# ── completion ───────────────────────────────────────────────────────────────
class _ComposerApp(App):
    def compose(self) -> ComposeResult:
        yield Composer()


async def _type(app, text: str) -> Composer:
    composer = app.query_one(Composer)
    composer.set_text(text)
    composer.refresh_menu()
    return composer


async def test_mention_sources_add_replace_and_remove(plugin):
    def activate(api):
        sources = api.registry("tui.mention_sources")
        sources.add("tickets", lambda query, context: [f"T-{n}" for n in (1, 2) if f"T-{n}".startswith(query)])
        sources.add("broken", lambda query, context: 1 / 0)
        sources.wrap("agents", lambda old: lambda query, context: [
            replace(row, detail="busy") for row in old(query, context)
        ])
        sources.remove("definitions")

    record = plugin(activate)
    async with _ComposerApp().run_test() as pilot:
        composer = await _type(pilot.app, "see @")
        composer.set_mention_sources([{"id": "a1", "name": "rev"}], definitions=[{"name": "typed"}])
        composer.refresh_menu()
        assert [(row.insert, row.detail) for row in composer._menu_rows] == [
            ("@rev", "busy"), ("@T-1", ""), ("@T-2", ""),
        ]  # fmt: skip
        assert "tui.mention_sources broken" in record.errors[0]
        composer.move_menu(1)
        composer.complete_from_menu()
        assert composer.text == "see @T-1 "

        host.unload(record.name)
        composer.set_text("see @")
        composer.refresh_menu()
        assert [row.insert for row in composer._menu_rows] == ["@rev", "@typed"]


async def test_a_completion_source_has_its_own_trigger(plugin):
    def issues(text, cursor, composer):
        start = text.rfind("#", 0, cursor)
        if start < 0:
            return None
        return start, [{"insert": "#42", "label": "Fix it", "kind": "issue"}]

    record = plugin(lambda api: api.registry("tui.completion_sources").add("issues", issues))
    async with _ComposerApp().run_test() as pilot:
        composer = await _type(pilot.app, "close #4")
        assert composer._menu_rows == [Mention("#42", "Fix it", "issue")]
        composer.complete_from_menu()
        assert composer.text == "close #42 "
        host.unload(record.name)
        composer = await _type(pilot.app, "close #4")
        assert composer._menu_rows == []


def test_a_sent_mention_can_be_known_routed_and_referenced(plugin):
    agents = [{"id": "a1", "name": "rev"}]
    assert unknown_mention_at_start("@T-1 fix", agents) == "T-1"

    def activate(api):
        api.registry("tui.mention_sources").add("tickets", lambda query, context: ["T-1"])
        api.filter("tui.mention.references", lambda found, text, **_: [*found, {"path": "T-1.md", "kind": "file"}])

        @api.around("tui.mention.route")
        def route(call_next, text, agents):
            return ("a1", text) if "T-1" in text else call_next(text, agents)

    record = plugin(activate)
    assert unknown_mention_at_start("@T-1 fix", agents) is None
    assert unknown_mention_at_start("@T-9 fix", agents) == "T-9"
    assert route_mention("@T-1 fix", agents) == ("a1", "@T-1 fix")
    assert file_references("x", []) == [{"path": "T-1.md", "kind": "file"}]
    host.unload(record.name)
    assert route_mention("@T-1 fix", agents) == (None, "@T-1 fix")


def test_limits_emoji_ghost_placeholder_and_spelling(plugin):
    many = [{"id": str(n), "name": f"a{n}"} for n in range(20)]

    def activate(api):
        api.registry("tui.completion.limits").add("mentions", 3)
        api.registry("tui.completion.limits").add("emoji", 1)
        api.registry("tui.emoji").add("shipit", "S")
        api.filter("tui.prompt.ghost", lambda ghost, draft, **_: "!" if draft == "go" else NONE)
        api.filter("tui.prompt.placeholder", lambda text, **_: "Speak")
        api.around("tui.spellcheck", lambda call_next, text, *, preferred: [(0, 3)])

    record = plugin(activate)
    assert len(agents_mention(many)) == 3
    assert complete("shi") == [("shipit", "S")]
    assert substitute("a :shipit:") == "a S"
    assert ghost_for("go") == "!"
    assert placeholder_for() == "Speak"
    assert underline_spans("teh") == [(0, 3)]
    host.unload(record.name)
    assert len(agents_mention(many)) == 8
    assert substitute("a :shipit:") == "a :shipit:"
    assert placeholder_for().startswith("Ask anything")


def test_the_module_reads_its_registry_live():
    assert vocabulary.COMMANDS.name == "tui.commands"
    assert vocabulary.TABLE["help"].run is not None


async def test_login_and_logout_reach_every_account(plugin, monkeypatch) -> None:
    import threading
    from types import SimpleNamespace

    from agt.auth.flows import LoginFlow
    from agt.tui.command_actions import CommandActions

    said: list[tuple[str, str]] = []
    workers = []
    threads = []

    def login(*, out) -> None:
        threads.append(threading.current_thread() is threading.main_thread())
        out("code 123\n")

    async def no_worker(work) -> None:
        await work

    app = SimpleNamespace(
        run_worker=lambda work, exclusive: workers.append(work), call_from_thread=lambda fn, *args: fn(*args)
    )
    actions = CommandActions.__new__(CommandActions)
    actions.app = app
    monkeypatch.setattr(actions, "_say", lambda text, tone="info", **_: said.append((text, tone)), raising=False)

    gone = iter([None, False])
    record = plugin(
        lambda api: api.registry("auth.logins").add(
            "acme", LoginFlow(login, lambda *, out: next(gone), lambda *, out: None, title="Acme")
        )
    )
    await actions._do_login("acme")
    await no_worker(workers.pop())
    assert [text for text, _ in said] == ["starting the Acme sign-in…", "code 123", "✓ signed in: Acme"]
    assert threads == [False]
    said.clear()
    await actions._do_logout("acme")
    await actions._do_logout("acme")
    assert [text for text, _ in said] == [
        "signed out: the stored Acme credential was removed",
        "not signed in: there is no stored Acme credential",
    ]
    host.unload(record.name)
    said.clear()
    await actions._do_login("acme")
    assert said == [("cannot sign in to 'acme'; known: chatgpt", "error")] and not workers
