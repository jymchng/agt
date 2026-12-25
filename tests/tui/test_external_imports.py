"""The question about instruction files outside the project, asked once."""

from __future__ import annotations

import pytest

from agt.tui.command_actions import CommandActions
from agt.tui.components.external_imports import ExternalImportsDialog, ask_external_imports


@pytest.fixture
def project(tmp_path):
    root, shared = tmp_path / "project", tmp_path / "shared[bold]x.md"
    root.mkdir()
    shared.write_text("SHARED STYLE")
    (root / ".claude" / "rules").mkdir(parents=True)
    (root / ".claude" / "rules" / "style.md").symlink_to(shared)
    return root


async def _until(pilot, condition):
    for _ in range(200):
        if condition():
            return
        await pilot.pause(0.05)
    raise AssertionError("it did not happen")


def _shown(app) -> bool:
    return isinstance(app.screen, ExternalImportsDialog)


@pytest.mark.parametrize(("key", "decision"), [("enter", "approved"), ("escape", "declined")])
async def test_opening_a_session_asks_once(tui_app, runtime, project, key, decision):
    app, pilot = tui_app
    await runtime.trust.trust(str(project))
    workspace = await runtime.workspaces.register(project)
    session = await runtime.sessions.create("one", workspace_id=workspace["id"])
    await app.navigator.navigate("session", session_id=session["id"])
    await _until(pilot, lambda: _shown(app))
    text = "\n".join(str(widget.render()) for widget in app.screen.query("Static"))
    assert ".claude/rules/style.md" in text and "shared[bold]x.md" in text
    await pilot.press(key)
    await _until(pilot, lambda: not _shown(app))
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
