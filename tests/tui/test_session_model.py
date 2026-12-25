"""The footer names the open session's model and window, however the session was opened (CMD-06)."""

from __future__ import annotations

import pytest

from tests.conftest import wait_for

DEFAULT = "configured-model"


@pytest.fixture()
async def sessions(runtime, plugin):
    """Two sessions with a model of their own, and one with none."""
    runtime.config.model.name = DEFAULT
    runtime.config.model.available = ["model-one", "model-two"]
    windows = {"model-one": 111_000, "model-two": 222_000}

    def activate(api):
        for name, window in windows.items():
            api.registry("models").add(name, {"context_window": window})

    plugin(activate)
    ids = [(await runtime.sessions.create(name))["id"] for name in ("one", "two", "plain")]
    await runtime.models.set(ids[0], model="model-one")
    await runtime.models.set(ids[1], model="model-two")
    return ids


async def _footer(app, model: str, window: int) -> None:
    """The footer says *model* and *window*, and so does the title of the page."""

    def said() -> tuple[str, int]:
        state = app.status_state()
        return state.model, state.context_window

    await wait_for(lambda: "context_windows" in (app.state.runtime_status or {}))
    try:
        await wait_for(lambda: said() == (model, window))
    except Exception:
        assert said() == (model, window)
    await wait_for(lambda: model in app.screen.title_row().plain)


async def test_switching_sessions_changes_the_model_and_the_window(tui_app, runtime, sessions):
    app, _pilot = tui_app
    one, two, plain = sessions
    configured = runtime.config.model.context_window
    await app.navigator.navigate("session", session_id=one)
    await _footer(app, "model-one", 111_000)
    await app.navigator.navigate("session", session_id=two)
    await _footer(app, "model-two", 222_000)
    await app.navigator.navigate("session", session_id=plain)
    await _footer(app, DEFAULT, configured)


async def test_resuming_by_name_shows_that_sessions_model(tui_app, runtime, sessions):
    app, _pilot = tui_app
    await app._resume_named("two")
    await _footer(app, "model-two", 222_000)


async def test_a_session_without_a_choice_shows_the_saved_default(tui_app, runtime, sessions):
    app, _pilot = tui_app
    await runtime.models.set(sessions[0], model="model-two", scope="user")
    await app.navigator.navigate("session", session_id=sessions[2])
    await _footer(app, "model-two", 222_000)


async def test_a_fork_shows_the_model_the_fork_will_use(tui_app, runtime, sessions):
    app, _pilot = tui_app
    await app.navigator.navigate("session", session_id=sessions[0])
    await _footer(app, "model-one", 111_000)
    await app.run_slash_command("/fork")
    await wait_for(lambda: app.current_session_id not in (None, sessions[0]))
    used = (await runtime.models.resolve(app.current_session_id))["model"]
    await _footer(app, used, {"model-one": 111_000}.get(used, runtime.config.model.context_window))


async def test_going_back_shows_the_first_sessions_model_as_it_is_now(tui_app, runtime, sessions):
    app, _pilot = tui_app
    one, two, _plain = sessions
    await app.navigator.navigate("session", session_id=one)
    await _footer(app, "model-one", 111_000)
    await app.navigator.navigate("session", session_id=two)
    await _footer(app, "model-two", 222_000)
    await app.navigator.back()
    await wait_for(lambda: app.current_session_id == one)
    await _footer(app, "model-one", 111_000)
    # Changed by another client while another session is on top.
    await app.navigator.navigate("session", session_id=two)
    await _footer(app, "model-two", 222_000)
    await runtime.models.set(one, model="model-two")
    await runtime.models.set(two, model="model-one")
    await _footer(app, "model-one", 111_000)
    await app.navigator.back()
    await _footer(app, "model-two", 222_000)


async def test_the_page_of_an_agent_shows_its_sessions_model(tui_app, runtime, sessions):
    app, _pilot = tui_app
    await app.navigator.navigate("session", session_id=sessions[0])
    await _footer(app, "model-one", 111_000)
    root = (await runtime.sessions.get(sessions[1]))["root_agent_id"]
    await app.navigator.navigate("agent", agent_id=root)
    await wait_for(lambda: app.current_session_id == sessions[1])
    await wait_for(lambda: app.status_state().model == "model-two")
    assert app.status_state().context_window == 222_000


async def test_drawing_the_footer_asks_the_daemon_nothing(tui_app, runtime, sessions, monkeypatch):
    app, pilot = tui_app
    await app.navigator.navigate("session", session_id=sessions[0])
    await _footer(app, "model-one", 111_000)
    await pilot.pause()
    asked = []
    monkeypatch.setattr(app.runtime, "request", lambda *args, **_: asked.append(args))
    for _ in range(5):
        app.redraw_status()
        await pilot.pause()
    assert asked == []
