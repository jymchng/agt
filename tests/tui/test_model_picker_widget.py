"""The ``/model`` picker widget: keys, scopes and the daemon it talks to (CMD-06).

Driven through Textual's ``run_test`` against the real runtime, so every key
press ends in a real ``model.set`` and the assertion is made on what the daemon
now holds — never on the screen's own opinion.

=====================================  =====================================
``↑``/``↓``                            move the cursor
``←``/``→``                            adjust the effort level on the bar
``enter``                              save as the default for new sessions
``s``                                  apply to this session only
``esc``                                change nothing, and say what was kept
=====================================  =====================================
"""

from __future__ import annotations

import pytest

from agt.tui.components.model_picker import ModelPicker
from agt.tui.model_picker import load_state


async def _open(app, pilot, session_id: str | None = None) -> ModelPicker:
    state = await load_state(app.runtime, session_id or "")
    picker = ModelPicker(app.runtime, session_id=session_id, state=state)
    app.push_screen(picker)
    for _ in range(4):
        await pilot.pause()
    return picker


def _session(runtime):
    return runtime.sessions.create("model-picker-widget")


async def test_the_picker_opens_on_the_current_model_and_level(tui_app, runtime):
    session = await _session(runtime)
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    assert picker.is_attached
    assert picker.highlighted()["name"] == runtime.config.model.name
    assert picker.level() == "auto"
    assert "Select model" in picker.rows()[0].plain
    assert "s to use this session only" in picker.rows()[-1].plain
    await pilot.press("escape")


async def test_enter_saves_the_default_for_new_sessions(tui_app, runtime):
    session = await _session(runtime)
    runtime.config.model.available = ["picker-saved"]
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    await pilot.press("down")
    assert picker.highlighted()["name"] == "picker-saved"
    await pilot.press("enter")
    for _ in range(6):
        await pilot.pause()
    # The daemon holds the user default; the session keeps its own (absent) choice.
    default = await runtime.models.user_default()
    assert default["model"] == "picker-saved"
    assert (await runtime.models.resolve(session["id"]))["model"] == "picker-saved"
    assert picker.result is not None and picker.result["scope"] == "user"
    assert "saved as your default for new sessions" in picker.result["message"]


async def test_s_applies_to_this_session_only(tui_app, runtime):
    session = await _session(runtime)
    other = await runtime.sessions.create("model-picker-neighbour")
    runtime.config.model.available = ["picker-session-only"]
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    await pilot.press("down")
    await pilot.press("s")
    for _ in range(6):
        await pilot.pause()
    assert (await runtime.models.resolve(session["id"]))["model"] == "picker-session-only"
    assert (await runtime.models.resolve(other["id"]))["model"] == runtime.config.model.name
    assert (await runtime.models.user_default())["model"] is None
    assert picker.result is not None and picker.result["scope"] == "session"
    assert "this session only" in picker.result["message"]


async def test_enter_after_s_still_switches_this_session(tui_app, runtime):
    """The live-run trap: ``s`` pins a model, then Enter must still change it."""
    session = await _session(runtime)
    runtime.config.model.available = ["pin-one", "pin-two"]
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    state_names = [entry["name"] for entry in picker.state["models"]]
    first = state_names.index("pin-one")
    second = state_names.index("pin-two")
    picker.index = first
    await pilot.press("s")
    for _ in range(6):
        await pilot.pause()
    assert (await runtime.models.resolve(session["id"]))["model"] == "pin-one"
    picker = await _open(app, pilot, session["id"])
    picker.index = second
    await pilot.press("enter")
    for _ in range(6):
        await pilot.pause()
    assert (await runtime.models.resolve(session["id"]))["model"] == "pin-two"
    assert picker.result is not None and picker.result["changed"] is True
    assert "Switched to pin-two" in picker.result["message"]


async def test_left_and_right_adjust_the_effort_bar(tui_app, runtime):
    session = await _session(runtime)
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    # Nothing is armed yet: the bar shows the level in force (auto).
    assert picker.effort is None
    assert picker.level() == "auto"
    assert any("Auto effort" in row.plain for row in picker.rows())
    await pilot.press("right")
    await pilot.pause()
    assert picker.effort == 1
    assert picker.level() == "medium"
    assert any("Medium effort" in row.plain for row in picker.rows())
    await pilot.press("left", "left")
    await pilot.pause()
    assert picker.effort == 0
    # The bar does not go below the lowest level.
    await pilot.press("left")
    await pilot.pause()
    assert picker.effort == 0
    await pilot.press("escape")


async def test_the_saved_effort_reaches_the_daemon(tui_app, runtime):
    session = await _session(runtime)
    app, pilot = tui_app
    await _open(app, pilot, session["id"])
    await pilot.press("right", "right", "right", "s")
    for _ in range(6):
        await pilot.pause()
    current = await runtime.models.resolve(session["id"])
    assert current["effort"] == "xhigh"
    assert current["source"]["effort"] == "session"


async def test_escape_changes_nothing_and_says_what_was_kept(tui_app, runtime):
    session = await _session(runtime)
    runtime.config.model.available = ["picker-never-applied"]
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    await pilot.press("down", "right", "escape")
    for _ in range(6):
        await pilot.pause()
    assert (await runtime.models.resolve(session["id"]))["model"] == runtime.config.model.name
    assert (await runtime.models.user_default())["model"] is None
    assert picker.result == {"changed": False, "message": "Kept model as gpt-6-luna"}


async def test_an_unknown_model_over_the_daemon_is_reported_not_applied(tui_app, runtime):
    """The daemon validates; the screen only relays what it said."""
    session = await _session(runtime)
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    picker.state = {**picker.state, "models": [{"name": "invented-model"}]}
    await pilot.press("enter")
    for _ in range(6):
        await pilot.pause()
    assert picker.result is not None
    assert picker.result["changed"] is False
    assert "unknown model" in picker.result["error"]
    assert (await runtime.models.resolve(session["id"]))["model"] == runtime.config.model.name


async def test_the_picker_shows_no_catalogued_facts_it_does_not_have(tui_app, runtime):
    session = await _session(runtime)
    runtime.config.model.available = ["plain-model"]
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    plain = next(row.plain for row in picker.rows() if "plain-model" in row.plain)
    assert "context" not in plain and "$" not in plain
    await pilot.press("escape")


async def test_alt_p_and_slash_model_open_the_same_screen(tui_app):
    app, pilot = tui_app
    app.action_model_picker()
    for _ in range(4):
        await pilot.pause()
    assert isinstance(app.screen, ModelPicker)
    await pilot.press("escape")
    for _ in range(4):
        await pilot.pause()
    await app.run_slash_command("/model")
    for _ in range(6):
        await pilot.pause()
    assert isinstance(app.screen, ModelPicker)
    await pilot.press("escape")
    for _ in range(4):
        await pilot.pause()


@pytest.mark.parametrize("key", ["up", "down"])
async def test_the_cursor_wraps(tui_app, runtime, key):
    session = await _session(runtime)
    runtime.config.model.available = ["wrap-target"]
    app, pilot = tui_app
    picker = await _open(app, pilot, session["id"])
    count = len(picker.models)
    assert count == 2
    before = picker.index
    await pilot.press(key)
    await pilot.pause()
    assert picker.index == (before + (1 if key == "down" else -1)) % count
    await pilot.press("escape")
