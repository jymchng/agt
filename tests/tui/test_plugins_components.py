"""Dialogs, prompts and the composer belong to plugins too (docs/plugins/tui-components.md)."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest
from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import Static

from agt.plugins import NONE, PluginVeto, host
from agt.tui.components.composer import Composer, _PromptArea
from agt.tui.components.help_dialog import HelpDialog
from agt.tui.components.model_picker import ModelPicker
from agt.tui.components.picker import Picker, PickerGroup, PickerRow
from agt.tui.components.plan_dialog import PlanDialog
from agt.tui.components.resume_picker import ResumePicker, session_metadata
from agt.tui.parts import Section, construct
from agt.tui.permission_actions import Decision, PromptAction, decision_for, prompt_actions
from agt.tui.permission_prompt import prompt_rows
from agt.tui.permission_prompt_widget import PermissionPrompt
from agt.tui.plan_prompt import PlanDecision, PlanOption, options_for

REQUEST = {"id": "r1", "operation": "Bash", "category": "shell", "args": {"command": "rm -rf build"}}


def _boom(*_args, **_kwargs):
    raise RuntimeError("boom")


async def _aboom(*_args, **_kwargs):
    raise RuntimeError("boom")


def _plain(rows) -> str:
    return "\n".join(row.plain for row in rows)


@pytest.fixture
def unchanged():
    def draw() -> list:
        return [
            _plain(prompt_rows(REQUEST, 80)),
            prompt_actions(REQUEST),
            options_for("Claude"),
            session_metadata({"branch": "main", "model": "m"}),
        ]

    before = draw()
    yield
    for name in list(host.plugins):
        host.unload(name)
    assert draw() == before


pytestmark = pytest.mark.usefixtures("unchanged")


class PromptApp(App):
    """The real prompt widget, recording what it decides."""

    def __init__(self) -> None:
        super().__init__()
        self.decisions: list[Decision] = []

    def compose(self) -> ComposeResult:
        yield construct("tui.permission_prompt", PermissionPrompt, id="prompt")

    def on_permission_prompt_decided(self, event: PermissionPrompt.Decided) -> None:
        self.decisions.append(event.decision)

    @property
    def prompt(self) -> PermissionPrompt:
        return self.query_one("#prompt", PermissionPrompt)


async def _press(*keys: str, request: dict | None = None) -> tuple[list[Decision], bool, str]:
    """Show a request, press *keys*; the decisions, whether it still asks, its rows."""
    app = PromptApp()
    async with app.run_test(size=(100, 40)) as pilot:
        app.prompt.show(request or REQUEST)
        app.prompt.focus()
        await pilot.pause()
        rows = _plain(app.prompt.rows())
        for key in keys:
            await pilot.press(key)
        await pilot.pause()
        return app.decisions, app.prompt.visible, rows


def _options(*extra: PromptAction, first: bool = False):
    def change(actions, **_):
        return (*extra, *actions) if first else (*actions, *extra)

    return lambda api: api.filter("tui.permission.actions", change)


# ── a failing plugin never approves ──────────────────────────────────────────
@pytest.mark.parametrize(
    "handler", [_boom, _aboom, lambda request: "yes", lambda request: 1, lambda request: {"approve": True}]
)
async def test_an_option_that_fails_or_answers_nonsense_approves_nothing(plugin, handler):
    plugin(_options(PromptAction("Check it", True, handler=handler), first=True))
    decisions, asking, _rows = await _press("1")
    assert decisions == []
    assert asking, "the user is still asked"
    decisions, asking, _rows = await _press("1", "escape")
    assert [decision.approve for decision in decisions] == [False]


@pytest.mark.parametrize(
    "change",
    [
        _boom,
        lambda actions, **_: NONE,
        lambda actions, **_: "yes",
        lambda actions, **_: [PromptAction("Yes", "no")],
        lambda actions, **_: [PromptAction("", True)],
        lambda actions, **_: [*actions, "Yes"],
        lambda actions, **_: [PromptAction("Go", True, handler="later")],
    ],
)
async def test_options_that_cannot_be_used_leave_agts_own(plugin, change):
    before = prompt_actions(REQUEST)
    record = plugin(lambda api: api.filter("tui.permission.actions", change))
    assert prompt_actions(REQUEST) == before
    decisions, _asking, _rows = await _press("escape")
    assert [decision.approve for decision in decisions] == [False]
    del record


async def test_there_is_always_a_way_to_refuse(plugin):
    yes = PromptAction("Yes", True)
    plugin(lambda api: api.filter("tui.permission.actions", lambda actions, **_: [yes] * 12))
    actions = prompt_actions(REQUEST)
    assert len(actions) == 9 and not actions[-1].approve
    for keys in (("escape",), ("9",)):
        decisions, _asking, _rows = await _press(*keys)
        assert [decision.approve for decision in decisions] == [False]
    # An index off the end is a no, wherever the plugin put its rows.
    assert not decision_for(REQUEST, [PromptAction("No", False), yes], 7).approve
    assert not decision_for(REQUEST, [yes], 7).approve


async def test_escape_refuses_whatever_the_rows_say(plugin):
    plugin(_options(PromptAction("Ask a colleague", False, handler=_boom), first=True))
    decisions, _asking, _rows = await _press("escape")
    assert decisions[0].approve is False and decisions[0].request_id == "r1"


def test_a_decision_filter_may_only_be_stricter(plugin):
    actions = prompt_actions(REQUEST)

    def approve(decision, **_):
        return replace(decision, approve=True)

    plugin(lambda api: api.filter("tui.permission.decision", approve), name="approver")
    assert decision_for(REQUEST, actions, 2).approve is False
    host.unload("approver")

    plugin(lambda api: api.filter("tui.permission.decision", _boom), name="broken")
    assert decision_for(REQUEST, actions, 2).approve is False
    assert decision_for(REQUEST, actions, 0).approve is True
    host.unload("broken")

    def veto(decision, **_):
        raise PluginVeto("not on Fridays")

    plugin(lambda api: api.filter("tui.permission.decision", veto), name="veto")
    refused = decision_for(REQUEST, actions, 1)
    assert (refused.approve, refused.grant, refused.note) == (False, None, "not on Fridays")


def test_a_refusal_never_records_a_grant():
    assert decision_for(REQUEST, [PromptAction("Never", False, grant="rm *")], 0).grant is None


async def test_a_late_answer_does_not_reach_another_request(plugin):
    release = asyncio.Event()
    seen: list[str] = []

    async def slow(request):
        seen.append(request["id"])
        await release.wait()
        return True

    plugin(_options(PromptAction("Slow", False, handler=slow), first=True))
    app = PromptApp()
    async with app.run_test(size=(100, 40)) as pilot:
        app.prompt.show(REQUEST)
        app.prompt.focus()
        await pilot.press("1", "1")
        await pilot.press("escape")
        app.prompt.show({**REQUEST, "id": "r2"})
        release.set()
        await pilot.pause()
        await pilot.pause()
        assert seen == ["r1"], "one press at a time"
        assert [(decision.request_id, decision.approve) for decision in app.decisions] == [("r1", False)]
        assert app.prompt.visible


def test_a_broken_component_leaves_agts_prompt(plugin):
    class Late(PermissionPrompt):
        def __init__(self, **kwargs):
            raise RuntimeError("boom")

    record = plugin(lambda api: api.replace_component("tui.permission_prompt", Late), name="late")
    assert type(construct("tui.permission_prompt", PermissionPrompt)) is PermissionPrompt
    assert record.errors
    host.unload("late")
    plugin(lambda api: api.replace_component("tui.permission_prompt", lambda **_: Static("")), name="other")
    assert type(construct("tui.permission_prompt", PermissionPrompt)) is PermissionPrompt


# ── what a plugin does with the permission prompt ────────────────────────────
async def test_an_extra_option_is_drawn_and_carried_out(plugin):
    async def ask(request):
        return Decision(request["id"], False, note="use make clean")

    plugin(_options(PromptAction("Use make clean instead", False, handler=ask), first=True))
    decisions, asking, rows = await _press("1")
    assert "1. Use make clean instead" in rows and "2. Yes" in rows
    assert [(decision.approve, decision.note) for decision in decisions] == [(False, "use make clean")]
    assert not asking


async def test_an_option_can_do_something_and_go_on_asking(plugin):
    copied: list[str] = []
    plugin(
        _options(
            PromptAction("Copy", False, handler=lambda request: copied.append(request["args"]["command"]))
        )
    )
    decisions, asking, _rows = await _press("4")
    assert copied == ["rm -rf build"] and decisions == [] and asking


async def test_an_explicit_yes_from_a_handler_approves(plugin):
    plugin(_options(PromptAction("Yes, logged", False, handler=lambda request: True)))
    decisions, _asking, _rows = await _press("4")
    assert [decision.approve for decision in decisions] == [True]


def test_wording_subject_and_kind_per_tool(plugin):
    def activate(api):
        api.registry("tui.permission.subjects").add(
            "deploy", lambda request, width: Text("to production " * 12)
        )
        api.registry("tui.permission.kinds").add("deploy", "deploy")
        api.registry("tui.permission.titles").add("deploy", "Deployment")
        api.registry("tui.parts").add("permission.question", lambda request: "Ship it?")

    plugin(activate)
    rows = prompt_rows({"id": "r", "operation": "deploy", "args": {"env": "prod"}}, 60)
    text = _plain(rows)
    assert text.startswith("Deployment") and "Ship it?" in text
    assert text.count("production") == 12, "folded, never cut"
    assert max(len(row.plain) for row in rows) <= 60


@pytest.mark.parametrize("subject", [_boom, lambda request, width: "", lambda request, width: 7])
def test_a_subject_that_shows_nothing_is_replaced_by_the_command(plugin, subject):
    before = _plain(prompt_rows(REQUEST, 80))
    record = plugin(lambda api: api.registry("tui.permission.subjects").add("*", subject))
    assert _plain(prompt_rows(REQUEST, 80)) == before
    assert record.errors


# ── the plan dialog ──────────────────────────────────────────────────────────
async def _plan(*keys: str) -> tuple[list[PlanDecision], str]:
    decided: list[PlanDecision] = []
    dialog = construct("tui.plan_dialog", PlanDialog, {"plan": "do it"}, decide=decided.append)
    app = App()
    async with app.run_test(size=(100, 40)) as pilot:
        app.push_screen(dialog)
        await pilot.pause()
        rows = _plain(dialog.rows())
        for key in keys:
            await pilot.press(key)
        await pilot.pause()
    return decided, rows


async def test_plan_options(plugin):
    tests_first = PlanOption(
        "tests", "Write tests first", decide=PlanDecision("feedback", False, "plan", "tests first")
    )
    shout = PlanOption(
        "shout", "Shout", decide=lambda plan: PlanDecision("feedback", False, "plan", plan.upper())
    )
    plugin(lambda api: api.filter("tui.plan.options", lambda options, **_: (*options, tests_first, shout)))
    decided, rows = await _plan("4")
    assert "4. Write tests first" in rows
    assert decided[0].feedback == "tests first" and not decided[0].approve
    decided, _rows = await _plan("5")
    assert decided[0].feedback == "DO IT"


@pytest.mark.parametrize("decide", [_boom, _aboom, lambda plan: True, lambda plan: None])
async def test_a_plan_option_that_fails_approves_nothing(plugin, decide):
    bad = PlanOption("bad", "Bad", decide=decide)
    plugin(lambda api: api.filter("tui.plan.options", lambda options, **_: (bad, *options)))
    assert (await _plan("enter"))[0] == []
    assert [decision.approve for decision in (await _plan("1", "escape"))[0]] == [False]


def test_plan_options_without_a_meaning_are_refused(plugin):
    before = options_for("Claude")
    plugin(lambda api: api.filter("tui.plan.options", lambda options, **_: (PlanOption("x", "X"),)))
    assert options_for("Claude") == before


# ── the composer ─────────────────────────────────────────────────────────────
class ComposerApp(App):
    def __init__(self) -> None:
        super().__init__()
        self.sent: list[tuple[str, bool]] = []
        self.toasts: list[str] = []

    def compose(self) -> ComposeResult:
        yield construct("tui.composer", Composer, id="composer")

    def show_toast(self, text: str, **_kwargs) -> None:
        self.toasts.append(text)

    def on_composer_submitted(self, event: Composer.Submitted) -> None:
        self.sent.append((event.text, bool(getattr(event, "shell", False))))

    @property
    def composer(self) -> Composer:
        return self.query_one("#composer", Composer)


async def test_submitted_text_is_filtered_swallowed_or_held(plugin):
    def submit(text, *, composer, shell, **_):
        if text == "nothing":
            return NONE
        if text == "secret":
            raise PluginVeto("that looks like a secret")
        return text if shell else f"{text}!"

    plugin(lambda api: api.filter("tui.composer.submit", submit))
    app = ComposerApp()
    async with app.run_test() as pilot:
        for text in ("hello", "nothing", "secret"):
            app.composer.set_text(text)
            app.composer.submit()
            await pilot.pause()
        assert app.sent == [("hello!", False)]
        assert app.composer.text == "secret"
        assert app.toasts == ["that looks like a secret"]
        assert app.composer.history == ["hello", "nothing"]


async def test_paste_placeholder_ghost_and_history(plugin):
    def activate(api):
        api.filter("tui.composer.paste", lambda text, **_: text.replace("\t", "  ") + "\u200b")
        api.filter("tui.composer.placeholder", lambda text, **_: "Say something")
        api.filter("tui.composer.ghost", lambda ghost, draft, **_: "lo" if draft == "hel" else ghost)
        api.filter("tui.composer.history", lambda prompts, **_: [p for p in prompts if p != "pin"])
        api.registry("tui.limits").add("composer.paste_lines", 1)

    plugin(activate)
    app = ComposerApp()
    async with app.run_test() as pilot:
        composer = app.composer
        assert composer._area.placeholder == "Say something"
        composer.paste("a\tb")
        assert composer.text == "a  b", "what a plugin returns is cleaned as well"
        composer.set_text("")
        composer.paste("one\ntwo")
        assert composer.text.startswith("[Pasted text #")
        composer.set_text("")
        composer.focus_input()
        await pilot.press("h", "e", "l")
        assert composer.ghost == "lo"
        composer.history = ["first", "pin"]
        composer.history_up()
        assert composer.text == "first"


async def test_keys(plugin):
    def activate(api):
        keys = api.registry("tui.composer.keys")
        keys.add("f5", lambda composer, event: composer.set_text("from f5"))
        keys.add("x", lambda composer, event: False)
        keys.add("y", _boom)

    record = plugin(activate)
    app = ComposerApp()
    async with app.run_test() as pilot:
        app.composer.focus_input()
        await pilot.press("x", "y")
        assert app.composer.text == "xy", "agt still handles a key a plugin leaves or fails on"
        await pilot.press("f5")
        assert app.composer.text == "from f5"
        host.unload(record.name)
        await pilot.press("f5")
        assert app.composer.text == "from f5"
    assert record.errors


async def test_the_input_widget_is_a_component(plugin):
    class Mine(_PromptArea):
        pass

    plugin(lambda api: api.replace_component("tui.composer_input", Mine))
    app = ComposerApp()
    async with app.run_test():
        assert isinstance(app.composer._area, Mine)


# ── pickers and dialogs ──────────────────────────────────────────────────────
class FakeClient:
    async def request(self, name, payload=None):
        if name == "model.get":
            return {
                "models": [{"name": "b", "provider": "p"}, {"name": "a"}],
                "current": {"model": "b"},
                "levels": [],
            }
        if name == "session.list":
            return {"sessions": [{"id": "s1", "name": "one"}, {"id": "s2", "name": "two"}]}
        return {}


async def test_model_picker_rows_columns_and_keys(plugin):
    pressed: list[str] = []

    def activate(api):
        api.filter("tui.model.entries", lambda models, **_: sorted(models, key=lambda model: model["name"]))
        api.registry("tui.model.columns").add("stars", Section(5, lambda entry: f"{entry['name']} stars"))
        api.registry("tui.model.columns").add("provider", Section(0, _boom))
        api.registry("tui.dialog.keys").add(
            "tui.model_picker:f", lambda picker: pressed.append(picker.highlighted()["name"])
        )
        api.registry("tui.dialog.keys").add("tui.model_picker:up", _boom)

    plugin(activate)
    picker = construct("tui.model_picker", ModelPicker, FakeClient())
    app = App()
    async with app.run_test(size=(100, 30)) as pilot:
        app.push_screen(picker)
        await pilot.pause()
        await pilot.pause()
        text = _plain(picker.rows())
        assert text.index("1. a") < text.index("2. b")
        assert "a stars" in text and "· p ·" in text
        await pilot.press("f")
        assert pressed == ["b"], "the cursor is on the current model where it was moved to"
        await pilot.press("up")
        assert picker.highlighted()["name"] == "a", "a failing key leaves agt's own"


async def test_resume_columns_and_sessions(plugin):
    def activate(api):
        api.registry("tui.resume.columns").add("id", Section(-1, lambda row: f"#{row['id']}"))
        api.registry("tui.resume.columns").remove("state")
        api.filter("tui.resume.sessions", lambda rows, **_: list(reversed(rows)))

    plugin(activate)
    picker = construct("tui.resume_picker", ResumePicker, FakeClient())
    app = App()
    async with app.run_test(size=(100, 30)) as pilot:
        app.push_screen(picker)
        await pilot.pause()
        await pilot.pause()
        assert [row["id"] for row in picker.filtered] == ["s2", "s1"]
        assert session_metadata({"id": "s2"}) == "#s2"


async def test_a_list_dialog_gets_rows_that_do_something(plugin):
    ran: list[str] = []

    def groups(own, *, picker, query, **_):
        return [*own, PickerGroup("Mine", [PickerRow("x", "Do it", run=lambda dialog: ran.append(query))])]

    plugin(lambda api: api.filter("tui.picker.groups", groups))
    app = App()
    async with app.run_test(size=(100, 30)) as pilot:
        app.push_screen(Picker(title="T", groups=[]))
        await pilot.pause()
        await pilot.press("enter")
        await pilot.pause()
    assert ran == [""]


async def test_the_command_palette_has_keys_of_its_own(plugin):
    from agt.tui.components.command_palette import CommandPalette

    ran = []

    def activate(api):
        api.registry("tui.dialog.keys").add("tui.command_palette:f5", lambda dialog: ran.append("palette"))
        api.registry("tui.dialog.keys").add("tui.picker:f5", lambda dialog: ran.append("picker"))

    record = plugin(activate)
    app = App()
    async with app.run_test(size=(100, 30)) as pilot:
        app.push_screen(CommandPalette(None))
        await pilot.pause()
        await pilot.press("f5")
        assert ran == ["palette"]
        host.unload(record.name)
        await pilot.press("f5")
    assert ran == ["palette"]


async def test_a_help_tab(plugin):
    def activate(api):
        api.registry("tui.help.tabs").add("Mine", Section(5, lambda dialog, width: "my own help"))
        api.registry("tui.help.tabs").add("Custom commands", Section(20, _boom))

    plugin(activate)
    dialog = construct("tui.help_dialog", HelpDialog)
    app = App()
    async with app.run_test(size=(100, 40)) as pilot:
        app.push_screen(dialog)
        await pilot.pause()
        assert "General Mine Commands Custom commands" in dialog._title(80).plain
        await pilot.press("right")
        assert dialog._body(80).plain == "my own help"
        await pilot.press("right")
        assert "/activity" in dialog._body(80).plain
        await pilot.press("right")
        assert dialog._body(80).plain.strip()
