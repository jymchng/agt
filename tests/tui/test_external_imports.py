"""The question about instruction files outside the project, asked once."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agt.exceptions import PathSafetyError
from agt.tui.command_actions import CommandActions
from agt.tui.components.external_imports import ExternalImportsDialog, ask_external_imports
from agt.tui.components.workspace_trust import WorkspaceTrustDialog


@pytest.fixture
def project(tmp_path):
    root, shared = tmp_path / "project", tmp_path / "shared[bold]x.md"
    root.mkdir()
    shared.write_text("SHARED STYLE")
    (root / ".claude" / "rules").mkdir(parents=True)
    (root / ".claude" / "rules" / "style.md").symlink_to(shared)
    return root


@pytest.fixture
def clock(monkeypatch):
    """The time the dialogs see; it stands still until a test moves it."""
    now = [100.0]
    monkeypatch.setattr("agt.tui.components.dialog_keys.clock", lambda: now[0])
    return SimpleNamespace(advance=lambda seconds: now.__setitem__(0, now[0] + seconds))


async def _until(pilot, condition):
    for _ in range(200):
        if condition():
            return
        await pilot.pause(0.05)
    raise AssertionError("it did not happen")


def _shown(app) -> bool:
    return isinstance(app.screen, ExternalImportsDialog) and app.screen._quiet_since is not None


@pytest.mark.parametrize(("key", "decision"), [("shift+tab,enter", "approved"), ("enter", "declined"), ("escape", "declined")])
async def test_opening_a_session_asks_once(tui_app, runtime, project, clock, key, decision):
    app, pilot = tui_app
    await runtime.trust.trust(str(project))
    workspace = await runtime.workspaces.register(project)
    session = await runtime.sessions.create("one", workspace_id=workspace["id"])
    await app.navigator.navigate("session", session_id=session["id"])
    await _until(pilot, lambda: _shown(app))
    text = "\n".join(str(widget.render()) for widget in app.screen.query("Static"))
    assert ".claude/rules/style.md" in text and "shared[bold]x.md" in text
    # Typed for the prompt, in the moment the dialog appeared.
    await pilot.press(*key.split(","))
    await pilot.press("space")
    await pilot.pause()
    assert _shown(app) and await runtime.trust.external_imports(str(project)) == "pending"
    clock.advance(1)
    app.screen.query_one("#decline").focus()
    await pilot.press(*key.split(","))
    await _until(pilot, lambda: not isinstance(app.screen, ExternalImportsDialog))
    for _ in range(200):
        if await runtime.trust.external_imports(str(project)) != "pending":
            break
        await pilot.pause(0.05)
    assert await runtime.trust.external_imports(str(project)) == decision

    asked = []
    app.push_screen_wait = lambda screen: asked.append(screen)
    again = await runtime.sessions.create("two", workspace_id=workspace["id"])
    await ask_external_imports(app, app.runtime, session_id=again["id"])
    assert asked == []


async def test_a_memory_link_alone_is_asked_about(tui_app, runtime, tmp_path):
    app, _pilot = tui_app
    root = tmp_path / "only-memory"
    (root / ".agt").mkdir(parents=True)
    (tmp_path / "notes").mkdir()
    (root / ".agt" / "memory").symlink_to(tmp_path / "notes")
    asked = []

    async def decline(dialog):
        asked.extend(item["target"] for item in dialog.files)
        return False

    app.push_screen_wait = decline
    await ask_external_imports(app, app.runtime, workspace_path=str(root))
    assert asked == [str(tmp_path / "notes")]
    assert await runtime.trust.external_imports(str(root)) == "declined"


@pytest.mark.parametrize("key", ["enter", "space", "escape"])
async def test_a_key_typed_ahead_does_not_answer(tui_app, plugin, clock, key):
    app, pilot = tui_app
    plugin(lambda api: api.registry("tui.limits").add("dialog.settle_seconds", 2.0))
    answers = []
    app.push_screen(WorkspaceTrustDialog("/somewhere"), answers.append)
    await _until(pilot, lambda: getattr(app.screen, "_quiet_since", None) is not None)
    assert [button.id for button in app.screen.query("Button")] == ["trust", "decline"]
    await pilot.press(key)
    clock.advance(1.9)
    await pilot.press(key)
    assert answers == []
    # Still typing a sentence: what ends it is not an answer either.
    await pilot.press("o", "k")
    clock.advance(1.9)
    await pilot.press(key)
    assert answers == []
    clock.advance(0.2)
    await pilot.press("enter" if key == "space" else key)  # Space presses no button in Textual
    await _until(pilot, lambda: answers)
    assert answers == [False]


async def test_a_project_without_any_is_not_asked_about(tui_app, runtime, tmp_path):
    app, _pilot = tui_app
    (tmp_path / "CLAUDE.md").write_text("plain")
    app.push_screen_wait = None  # calling it would fail
    await ask_external_imports(app, app.runtime, workspace_path=str(tmp_path))
    assert await runtime.trust.external_imports(str(tmp_path)) == "pending"


async def test_memory_reopens_the_question(tui_app, runtime, project):
    app, pilot = tui_app
    await runtime.trust.decide_external_imports(str(project), approve=False)
    workspace = await runtime.workspaces.register(project)
    session = await runtime.sessions.create("one", workspace_id=workspace["id"])
    await app.navigator.navigate("session", session_id=session["id"])
    await pilot.pause()

    async def approve(dialog):
        assert isinstance(dialog, ExternalImportsDialog)
        return True

    app.push_screen_wait = approve
    said = []
    actions = CommandActions(app)
    actions._say = lambda text, *rest: said.append(text)
    await actions._do_memory("")
    assert "/memory external" in said[-1]
    await actions._do_memory("external")
    assert await runtime.trust.external_imports(str(project)) == "approved"


async def test_a_task_from_the_hub_waits_for_the_answer(tui_app, runtime, project, monkeypatch):
    app, pilot = tui_app
    monkeypatch.chdir(project)
    await runtime.trust.trust(str(project))
    await app.navigator.navigate("hub")
    await pilot.pause()
    order = []

    async def decline(dialog):
        order.append(type(dialog).__name__)
        return False

    app.push_screen_wait = decline
    real = app.runtime.request

    async def request(method, payload=None, **kwargs):
        order.append(method)
        return {} if method == "turn.submit" else await real(method, payload, **kwargs)

    app.runtime.request = request
    await app.screen._dispatch("tidy the docs")
    wanted = ("ExternalImportsDialog", "instructions.external.decide", "turn.submit")
    assert [name for name in order if name in wanted] == list(wanted)


async def test_an_export_stays_in_the_directory_whatever_the_session_is_called(
    tui_app, runtime, tmp_path, monkeypatch
):
    app, pilot = tui_app
    (tmp_path / "here").mkdir()
    monkeypatch.chdir(tmp_path / "here")
    session = await runtime.sessions.create("a/../../out")
    await app.navigator.navigate("session", session_id=session["id"])
    await pilot.pause()
    with pytest.raises(PathSafetyError):
        await CommandActions(app)._do_export("")
    assert [path.name for path in tmp_path.rglob("*out*")] == []
