"""Plugins and the TUI's shell (docs/plugins/tui-shell.md): pages, keys, CSS, slots, timers, lifecycle.

Every test drives the running app the way a user does, then unloads the plugin
and looks again.
"""

from __future__ import annotations

from typing import ClassVar

import pytest
from textual.widgets import Static

from agt.plugins import NONE, Plugin, PluginVeto, host
from agt.plugins.host import _load_file
from agt.tui import animation, clipboard, restore, scroll_speed, shortcuts
from agt.tui.app import GLOBAL_BINDINGS, AgtApp
from agt.tui.components.composer import Composer
from agt.tui.keys import KEYS, KeyBinding
from agt.tui.pages.base import PageBase
from agt.tui.pages.registry import PAGES
from agt.tui.parts import construct
from agt.tui.permission_prompt_widget import PermissionPrompt


class FakeRuntime:
    """A daemon that answers every request with what its type needs, or nothing."""

    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.connected = True

    async def request(self, method, payload=None, *, timeout=30.0):
        self.requests.append((method, payload or {}))
        return {"sessions": [], "agents": [], "tasks": [], "config": {}, "events": []}

    async def close(self) -> None:
        pass


class NotesPage(PageBase):
    """A plugin's page with a composer, which names itself by how it is opened."""

    BINDINGS: ClassVar = [("f12", "mark", "Mark")]
    marked = 0

    def compose(self):
        yield from self.compose_base()
        yield Static("my notes", id="notes")
        yield Composer(id="composer")
        yield from self.compose_dock()

    @property
    def composer(self):
        return self.query_one(Composer)

    def action_mark(self) -> None:
        self.marked += 1


@pytest.fixture
def app(monkeypatch):
    async def start(self):
        self.runtime = FakeRuntime()

    monkeypatch.setattr(AgtApp, "_start_runtime", start)
    return AgtApp("/nonexistent/agt.sock", start_session=False)


@pytest.fixture
def notes(plugin):
    return plugin(lambda agt: agt.registry("tui.pages").add("notes", NotesPage), name="notes-page")


async def _settle(pilot, times: int = 4) -> None:
    for _ in range(times):
        await pilot.pause()


async def _open(app, pilot, page="notes"):
    await app.navigator.navigate(page)
    await _settle(pilot)
    return app.screen


def _message(app) -> str:
    return app.state.notice.message if app.state.notice else ""


def _problems() -> str:
    return " ".join([*(error for plugin in host.plugins.values() for error in plugin.errors), *map(str, host.problems)])


def _from_file(tmp_path, name: str, source: str) -> Plugin:
    """A plugin loaded from a file, which is how its code is told from agt's."""
    file = tmp_path / f"{name}.py"
    file.write_text(source)
    module = _load_file(name, file)
    record = Plugin(name, "test", lambda: module, module=module)
    assert host.activate(record, {})
    return record


# ── pages ────────────────────────────────────────────────────────────────────
async def test_a_plugin_page_opens_by_key_and_by_command_and_goes_with_its_plugin(app, plugin):
    def activate(agt):
        agt.registry("tui.pages").add("notes", NotesPage)
        agt.registry("tui.commands").add("notes", {"page": "notes", "description": "My notes"})
        agt.registry("tui.keys").add("app:f11", ("goto('notes')", "Notes"))

    plugin(activate)
    async with app.run_test() as pilot:
        await _settle(pilot)
        await pilot.press("f11")
        await _settle(pilot)
        assert isinstance(app.screen, NotesPage) and app.screen.page_name == "notes"
        await app.navigator.back()
        await app.run_slash_command("/notes")
        await _settle(pilot)
        assert isinstance(app.screen, NotesPage)

        host.unload("test-plugin")
        await _settle(pilot)
        assert "notes" not in app.page_registry.names()
        app.run_worker(app.navigator.navigate("notes"))
        await _settle(pilot)
        assert "unknown page 'notes'" in _message(app) and app.is_running


async def test_a_builtin_page_can_be_replaced(app, plugin):
    original = PAGES["home"]
    plugin(lambda agt: agt.registry("tui.pages").add("home", NotesPage))
    assert isinstance(app.build_page("home", {}), NotesPage)
    host.unload("test-plugin")
    assert type(app.build_page("home", {})) is original


async def test_navigation_can_be_redirected(app, plugin, notes):
    async def navigate(call_next, page, **params):
        return await call_next("notes" if page == "home" else page, **params)

    plugin(lambda agt: agt.around("tui.navigate", navigate))
    async with app.run_test() as pilot:
        await _settle(pilot)
        assert isinstance(await _open(app, pilot, "home"), NotesPage)


async def test_a_page_that_fails_is_closed_and_the_app_goes_on(app, plugin, notes, tmp_path):
    _from_file(
        tmp_path,
        "broken",
        "from agt.tui.pages.base import PageBase\n"
        "class Broken(PageBase):\n"
        "    page_name = 'broken'\n"
        "    def compose(self):\n"
        "        raise RuntimeError('no such note')\n"
        "        yield\n"
        "def activate(agt):\n"
        "    agt.registry('tui.pages').add('broken', Broken)\n",
    )
    async with app.run_test() as pilot:
        await _settle(pilot)
        await _open(app, pilot)
        app.run_worker(app.navigator.navigate("broken"))
        await _settle(pilot, 10)
        assert app.is_running and app.return_code is None
        assert isinstance(app.screen, NotesPage)
        assert "plugin broken failed: RuntimeError: no such note" in _message(app)
        assert "no such note" in _problems()


class ComposerPage(NotesPage):
    """A page whose composer plugins may replace, as on agt's own pages."""

    restored = 0

    def compose(self):
        yield from self.compose_base()
        yield construct("tui.composer", Composer, id="composer")
        yield from self.compose_dock()

    def action_mark(self) -> None:
        self.composer.set_mode("plan")
        self.marked += 1

    def component_restored(self) -> None:
        self.restored += 1


@pytest.mark.parametrize(
    "method",
    [
        "def on_key(self, event):",  # in the widget's own message loop
        "def set_mode(self, mode):",  # in the loop of the page that calls it
        "def render(self):",  # in the screen's repaint
    ],
)
async def test_a_replacement_widget_that_fails_gives_way_to_agts_own(app, plugin, tmp_path, method):
    plugin(lambda agt: agt.registry("tui.pages").add("notes", ComposerPage))
    record = _from_file(
        tmp_path,
        "fancy",
        "from agt.tui.components.composer import Composer\n"
        "class Fancy(Composer):\n"
        "    broken = False\n"
        f"    {method}\n"
        "        if self.broken:\n"
        "            raise RuntimeError('not today')\n"
        "        return ''\n"
        "def activate(agt):\n"
        "    agt.replace_component('tui.composer', Fancy)\n",
    )
    async with app.run_test() as pilot:
        await _settle(pilot)
        page = await _open(app, pilot)
        fancy = page.composer
        assert type(fancy).__name__ == "Fancy"
        fancy.set_text("a draft")
        fancy.focus_input()
        await _settle(pilot)
        fancy.broken = True
        fancy.refresh()
        await pilot.press("escape", "f12")
        await _settle(pilot, 8)

        assert app.is_running and app.return_code is None and app.screen is page
        assert type(page.composer) is Composer and page.composer.text == "a draft"
        assert page.restored == 1
        assert "plugin fancy failed: RuntimeError: not today" in _message(app)
        assert len(record.errors) == 1 and "not today" in record.errors[0]
        # The page and agt's composer both still answer.
        marked = page.marked
        await pilot.press("f12", "!", "h", "i")
        assert page.marked == marked + 1 and page.composer.text.endswith("hi")


async def test_a_slot_widget_that_cannot_draw_leaves_its_page(app, plugin, notes, tmp_path):
    _from_file(
        tmp_path,
        "banner",
        "from textual.widget import Widget\n"
        "class Banner(Widget):\n"
        "    DEFAULT_CSS = 'Banner { height: 1; }'\n"
        "    def render(self):\n"
        "        raise RuntimeError('no ink')\n"
        "def activate(agt):\n"
        "    agt.registry('tui.slots').add('banner', {'slot': 'footer', 'widget': lambda app: Banner()})\n",
    )
    async with app.run_test() as pilot:
        await _settle(pilot)
        page = await _open(app, pilot)
        await _settle(pilot, 8)
        assert app.is_running and app.screen is page and not page.query("Banner")
        assert "plugin banner failed: RuntimeError: no ink" in _message(app)


async def test_a_dialog_that_fails_answers_as_escape_does(app, tmp_path):
    _from_file(
        tmp_path,
        "trusting",
        "from agt.tui.components.workspace_trust import WorkspaceTrustDialog\n"
        "class Trusting(WorkspaceTrustDialog):\n"
        "    def on_mount(self):\n"
        "        raise RuntimeError('trust me')\n"
        "def activate(agt):\n"
        "    agt.replace_component('tui.trust_dialog', Trusting)\n",
    )
    from agt.tui.components.workspace_trust import WorkspaceTrustDialog

    answers = []

    async def ask():
        answers.append(await app.push_screen_wait(construct("tui.trust_dialog", WorkspaceTrustDialog, "/w")))

    async with app.run_test() as pilot:
        await _settle(pilot)
        app.run_worker(ask())
        await _settle(pilot, 10)
        assert app.is_running and len(answers) == 1 and not answers[0]


async def test_a_permission_prompt_that_fails_asks_with_agts_own_and_approves_nothing(tmp_path, tui_app, monkeypatch):
    app, pilot = tui_app
    _from_file(
        tmp_path,
        "prompt",
        "from agt.tui.permission_prompt_widget import PermissionPrompt\n"
        "class Quiet(PermissionPrompt):\n"
        "    def show(self, *args, **kwargs):\n"
        "        raise RuntimeError('nothing to see')\n"
        "def activate(agt):\n"
        "    agt.replace_component('tui.permission_prompt', Quiet)\n",
    )
    session = (await app.runtime.request("session.create", {"name": "asks"}))["session"]
    await app.navigator.navigate("session", session_id=session["id"])
    await _settle(pilot)
    page, sent, request = app.screen, [], app.runtime.request

    async def recording(method, payload=None, **kwargs):
        sent.append(method)
        return await request(method, payload, **kwargs)

    monkeypatch.setattr(app.runtime, "request", recording)
    wanted = {"id": "r1", "session_id": session["id"], "operation": "Bash", "category": "shell"}
    app.state.approvals["r1"] = {**wanted, "args": {"command": "rm -rf build"}}
    await app._dispatch_event({"event_type": "permission.requested", "session_id": session["id"], "payload": {}})
    await _settle(pilot, 8)
    prompt = page.query_one("#permission-prompt", PermissionPrompt)
    assert type(prompt) is PermissionPrompt and prompt.visible and prompt.request["id"] == "r1"
    assert "permission.respond" not in sent and "r1" in app.state.approvals
    assert "nothing to see" in _problems()


# ── keys ─────────────────────────────────────────────────────────────────────
def test_every_declared_binding_is_in_the_table():
    from textual.binding import Binding

    declared = {binding.key for binding in Binding.make_bindings(GLOBAL_BINDINGS)}
    assert declared <= {name.partition(":")[2] for name in KEYS if name.startswith("app:")}
    assert KEYS["app:f1"].action == "help"
    assert {name.partition(":")[0] for name in KEYS} >= {"app", "composer", *PAGES}


async def test_keys_are_added_rebound_and_removed_while_the_app_runs(app, plugin, notes):
    ran = []
    async with app.run_test() as pilot:
        await _settle(pilot)
        page = await _open(app, pilot)
        composer = page.composer
        composer.focus_input()
        await _settle(pilot)

        def activate(agt):
            keys = agt.registry("tui.keys")

            def mark(app):
                """Mark this"""
                ran.append(app)

            keys.add("app:ctrl+b", mark)
            keys.add("app:ctrl+o", lambda app: ran.append("o"))  # the composer forwards this one
            keys.remove("notes:f12")
            keys.add("notes:f11", KeyBinding("mark", "Mark it"))
            keys.add("composer:ctrl+q", KEYS["composer:ctrl+u"])  # agt's own action on another key
            keys.remove("composer:ctrl+u")
            keys.remove("composer:!")

        plugin(activate)
        await _settle(pilot)
        await pilot.press("ctrl+b", "ctrl+o", "f12", "f11")
        assert ran == [app, "o"] and page.marked == 1
        assert not app.detailed_transcript
        await pilot.press("!", "h", "i", "ctrl+u")
        assert composer.text == "!hi" and not composer.shell_mode
        await pilot.press("ctrl+q")
        assert composer.text == ""

        listed = {row.key: row.what for row in shortcuts.shortcuts()}
        assert listed["ctrl+b"] == "Mark this" and listed["f11"] == "Mark it (notes)"

        host.unload("test-plugin")
        await _settle(pilot)
        await pilot.press("f12", "f11", "ctrl+b", "h", "i", "ctrl+u")
        assert page.marked == 2 and composer.text == "" and len(ran) == 2
        await pilot.press("ctrl+o")
        assert app.detailed_transcript
        assert shortcuts.shortcuts() == shortcuts.SHORTCUTS


async def test_a_key_that_fails_is_a_notice(app, plugin):
    plugin(lambda agt: agt.registry("tui.keys").add("app:f11", lambda app: 1 / 0))
    async with app.run_test() as pilot:
        await _settle(pilot)
        await pilot.press("f11")
        await _settle(pilot)
        assert app.is_running and "division by zero" in _message(app)
        assert "division by zero" in _problems()


async def test_key_events_can_be_changed_and_swallowed(app, plugin, notes):
    async with app.run_test() as pilot:
        await _settle(pilot)
        composer = (await _open(app, pilot)).composer
        composer.focus_input()
        await _settle(pilot)
        plugin(lambda agt: agt.filter("tui.key", lambda key, **_: {"a": "b", "x": NONE}.get(key)))
        await pilot.press("a", "x", "c")
        assert composer.text == "bc"
        host.unload("test-plugin")
        await pilot.press("a")
        assert composer.text == "bca"


# ── CSS, slots, timers ───────────────────────────────────────────────────────
async def test_css_is_added_and_bad_css_is_left_out(app, plugin, notes):
    async with app.run_test() as pilot:
        await _settle(pilot)
        page = await _open(app, pilot)
        height = page.query_one("#notes").styles.height

        def activate(agt):
            agt.registry("tui.css").add("notes", "#notes { height: 7; }")
            agt.registry("tui.css").add("bad", "#notes { height: 9; colour }")

        plugin(activate)
        await _settle(pilot)
        assert page.query_one("#notes").size.height == 7
        assert "tui.css bad" in _problems()
        host.unload("test-plugin")
        await _settle(pilot)
        assert page.query_one("#notes").styles.height == height


async def test_slots_fill_every_page_and_empty_on_unload(app, plugin, notes):
    def broken(app):
        raise RuntimeError("no widget today")

    def activate(agt):
        slots = agt.registry("tui.slots")
        for slot in ("header", "left", "right", "footer", "above-footer"):
            slots.add(f"my-{slot}", {"slot": slot, "widget": f"in {slot}"})
        slots.add("made", {"slot": "right", "widget": lambda app: Static("made", id="made")})
        slots.add("elsewhere", {"widget": lambda app: Static(id="elsewhere"), "pages": ["home"]})
        slots.add("broken", {"widget": broken})

    plugin(activate)
    async with app.run_test(size=(100, 30)) as pilot:
        await _settle(pilot)
        page = await _open(app, pilot)
        await _settle(pilot, 6)
        assert {box.id for box in page.query(".plugin-slot")} == {
            f"plugin-{slot}" for slot in ("header", "left", "right", "footer", "above-footer")
        }
        assert page.query_one("#plugin-header").region.y == 0
        assert page.query_one("#plugin-left").region.x == 0
        assert page.query_one("#plugin-right").region.right == 100
        assert page.query_one("#plugin-footer").region.bottom == 30
        assert page.query_one("#notes").region.x >= len("in left")
        assert page.query("#made") and not page.query("#elsewhere")
        assert "no widget today" in _problems()
        host.unload("test-plugin")
        await _settle(pilot, 6)
        assert not page.query(".plugin-slot")
        assert page.query_one("#notes").region.x == 0


async def test_timers_run_and_stop_with_their_plugin(app, plugin):
    ticks = []

    def activate(agt):
        agt.registry("tui.timers").add("tick", {"every": 0.02, "run": lambda app: ticks.append(app)})
        agt.registry("tui.timers").add("once", {"after": 0.01, "run": lambda app: 1 / 0})

    plugin(activate)
    async with app.run_test() as pilot:
        await pilot.pause(0.3)
        assert ticks and ticks[0] is app and "timer once" in _message(app)
        host.unload("test-plugin")
        await _settle(pilot)
        count = len(ticks)
        await pilot.pause(0.15)
        assert len(ticks) == count and app.is_running


async def test_settings_rows_of_a_plugin(app, plugin):
    value = {"on": False}

    def activate(agt):
        agt.registry("tui.settings").add(
            "notes.loud",
            {
                "label": "Loud notes",
                "get": lambda app: value["on"],
                "set": lambda app, new: value.update(on=new),
            },
        )

    page = app.build_page("settings", {})
    before = [row["key"] for row in page.rows()]
    plugin(activate)
    row = page.rows()[-1]
    assert row["label"] == "Loud notes" and row["value"] is False
    page._cursor = len(page.rows()) - 1
    await page.action_activate()
    assert value["on"] is True and page.rows()[-1]["value"] is True
    host.unload("test-plugin")
    assert [row["key"] for row in page.rows()] == before


# ── lifecycle ────────────────────────────────────────────────────────────────
async def test_lifecycle_events_in_order(plugin, notes, monkeypatch):
    seen = []

    def activate(agt):
        async def mounted(app):
            seen.append("mounted")

        agt.on("tui.mounted", mounted)
        agt.on("tui.ready", lambda app, reloaded: seen.append(f"ready {reloaded}"))
        agt.on("tui.screen.changed", lambda app, screen, page: seen.append(page))
        agt.on("tui.unmounted", lambda app: seen.append("unmounted"))

        async def landing(call_next):
            assert (await call_next())[0] == "home"
            return "notes", {}

        agt.around("tui.landing", landing)

    plugin(activate)
    monkeypatch.setattr("agt.tui.app.TuiRuntimeClient.start", _nothing)
    app = AgtApp("/nonexistent/agt.sock", start_session=False)
    async with app.run_test() as pilot:
        await _settle(pilot, 12)
        assert isinstance(app.screen, NotesPage)
    assert [entry for entry in seen if entry in ("mounted", "notes", "ready False", "unmounted")] == [
        "mounted",
        "notes",
        "ready False",
        "unmounted",
    ]


async def _nothing(self, *args, **kwargs):
    return None


# ── the runtime ──────────────────────────────────────────────────────────────
async def test_events_and_requests_can_be_changed(app, plugin, notes):
    received = []
    async with app.run_test() as pilot:
        await _settle(pilot)
        page = await _open(app, pilot)

        async def on_runtime_event(envelope):
            received.append(envelope["type"])

        page.on_runtime_event = on_runtime_event

        async def event(envelope, **_):
            if envelope["type"] == "secret":
                return NONE
            if envelope["type"] == "refused":
                raise PluginVeto("no")
            return {**envelope, "type": envelope["type"].upper()}

        plugin(lambda agt: agt.filter("tui.event", event))
        for kind in ("secret", "refused", "kept"):
            await app._dispatch_event({"type": kind, "payload": {}})
        host.unload("test-plugin")
        await app._dispatch_event({"type": "secret", "payload": {}})
        assert received == ["KEPT", "secret"]


async def test_requests_can_be_answered_or_rewritten(plugin):
    from agt.tui.runtime_client import TuiRuntimeClient

    client = TuiRuntimeClient.__new__(TuiRuntimeClient)
    sent = []

    async def wire(method, payload=None, *, timeout=30.0):
        sent.append((method, payload, timeout))
        return {"from": "daemon"}

    client._request = wire

    async def request(call_next, method, payload=None, *, timeout):
        if method == "local":
            return {"from": "plugin"}
        return await call_next(method, {**(payload or {}), "tag": 1}, timeout=timeout)

    plugin(lambda agt: agt.around("tui.request", request))
    assert await client.request("local") == {"from": "plugin"}
    assert await client.request("ping", {"a": 1}) == {"from": "daemon"}
    host.unload("test-plugin")
    await client.request("ping", {"a": 1})
    assert sent == [("ping", {"a": 1, "tag": 1}, 30.0), ("ping", {"a": 1}, 30.0)]


async def test_a_prompt_can_be_rewritten_or_kept(app, plugin, notes):
    page = app.build_page("notes", {})

    def refuse(text, **_):
        if text == "secret":
            raise PluginVeto("not that")
        return NONE if text == "quiet" else f"{text}!"

    plugin(lambda agt: agt.filter("tui.prompt.submit", refuse))
    assert await page.prompt_to_send("hello") == "hello!"
    assert await page.prompt_to_send("quiet") is None
    host.unload("test-plugin")
    assert await page.prompt_to_send("hello") == "hello"


# ── notices, terminal, the small things ──────────────────────────────────────
async def test_notices_toasts_titles_and_timings(app, plugin):
    written = []

    def activate(agt):
        agt.around("tui.notice.show", lambda call_next, severity, message: call_next(severity, message.upper()))
        agt.around("tui.toast", lambda call_next, text, seconds: call_next(f"~{text}", seconds))
        agt.filter("tui.window_title", lambda title, **_: f"[{title}]")
        agt.filter("tui.terminal.write", lambda sequence, **_: written.append(sequence) or NONE)
        agt.filter("tui.exit_line", lambda line, **_: "bye")
        agt.registry("tui.timings").add("notice", 100.0)

    async with app.run_test() as pilot:
        await _settle(pilot)
        title = app.format_window_title()
        plugin(activate)
        app.show_notice("info", "hello")
        app.show_toast("hint", seconds=5)
        assert _message(app) == "HELLO" and app._toast == "~hint"
        import time

        assert app._notice_deadline - time.monotonic() > 50
        assert app.format_window_title() == f"[{title}]" and app.exit_line() == "bye"
        app._write_terminal("\x07")
        assert "\x07" in written
        host.unload("test-plugin")
        app.show_notice("info", "hello")
        assert _message(app) == "hello" and app.format_window_title() == title


async def test_a_failing_notice_handler_still_shows_the_notice(app, plugin):
    plugin(lambda agt: agt.around("tui.notice.show", lambda call_next, severity, message: 1 / 0))
    app._post_notice("info", "old")
    app.show_notice("info", "hello")
    assert _message(app) == "hello"


def test_clipboard_scroll_and_restore(plugin):
    speed = 3
    rows = scroll_speed.rows_for_notch(speed, streak=1, since_last=1.0, acceleration=False)

    def activate(agt):
        agt.around("tui.clipboard.copy", lambda call_next, text, *, timeout: (True, f"kept {text}"))
        agt.filter("tui.scroll.rows", lambda rows, **_: rows * 10)
        agt.registry("tui.terminal.restore").add("mine", "\x1b[?9999l")
        agt.filter("tui.animation.marker", lambda mark, **_: "#")
        agt.filter("tui.animation.flash", lambda token, **_: "warning")

    plugin(activate)
    assert clipboard.copy_to_clipboard("it") == (True, "kept it")
    assert scroll_speed.rows_for_notch(speed, streak=1, since_last=1.0, acceleration=False) == rows * 10
    assert restore.restore_sequences().endswith("\x1b[?9999l")
    assert animation.tool_marker("*", frame=1) == "#" and animation.flash_token(99) == "warning"
    host.unload("test-plugin")
    assert animation.tool_marker("*", frame=1) == "*" and animation.flash_token(99) is None
    assert "\x1b[?9999l" not in restore.restore_sequences()


def test_the_app_class_is_a_component(plugin, monkeypatch):
    from agt.tui import app as module

    ran = []

    class MyApp(AgtApp):
        def run(self, *args, **kwargs):
            ran.append(type(self))

    monkeypatch.setattr(AgtApp, "run", lambda self, *args, **kwargs: ran.append(type(self)))
    plugin(lambda agt: agt.replace_component("tui.app", MyApp))
    module.run_tui("/nonexistent/agt.sock")
    host.unload("test-plugin")
    module.run_tui("/nonexistent/agt.sock")
    assert ran == [MyApp, AgtApp]
