"""``/model`` and ``/effort`` on the command path (CMD-06).

The command path is what a person types, so the assertion is made on the daemon:
``/model <name>`` must really change what the next request uses, ``/model <name>
<effort>`` must set both, ``/model`` with nothing must open the picker, and an
unknown name must be a structured refusal that leaves the session as it was.
"""

from __future__ import annotations

from agt.ipc.client import RuntimeClient


def _notice(app) -> str:
    notice = app.state.notice
    return notice.message if notice is not None else ""


async def _open(app, pilot, runtime, name="model-command") -> str:
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": name})
        session_id = created["session"]["id"]
    finally:
        await client.close()
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()
    return session_id


async def test_model_with_a_name_switches_the_session(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _open(app, pilot, runtime, "model-command-name")
    runtime.config.model.available = ["command-chosen"]
    await app.run_slash_command("/model command-chosen")
    for _ in range(4):
        await pilot.pause()
    assert (await runtime.models.resolve(session_id))["model"] == "command-chosen"
    assert "command-chosen" in _notice(app)
    assert "this session only" in _notice(app)


async def test_model_with_a_name_and_a_level_sets_both(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _open(app, pilot, runtime, "model-command-both")
    runtime.config.model.available = ["both-chosen"]
    await app.run_slash_command("/model both-chosen high")
    for _ in range(4):
        await pilot.pause()
    current = await runtime.models.resolve(session_id)
    assert current["model"] == "both-chosen"
    assert current["effort"] == "high"
    assert "both-chosen" in _notice(app) and "high" in _notice(app)


async def test_an_unknown_model_is_refused_and_changes_nothing(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _open(app, pilot, runtime, "model-command-unknown")
    before = (await runtime.models.resolve(session_id))["model"]
    await app.run_slash_command("/model not-a-real-model")
    for _ in range(4):
        await pilot.pause()
    assert "unknown model" in _notice(app), _notice(app)
    assert (await runtime.models.resolve(session_id))["model"] == before


async def test_model_with_no_argument_opens_the_picker(tui_app, runtime):
    from agt.tui.components.model_picker import ModelPicker

    app, pilot = tui_app
    await _open(app, pilot, runtime, "model-command-picker")
    await app.run_slash_command("/model")
    for _ in range(6):
        await pilot.pause()
    assert isinstance(app.screen, ModelPicker)
    await pilot.press("escape")
    for _ in range(4):
        await pilot.pause()


async def test_effort_with_a_level_sets_the_session_level(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _open(app, pilot, runtime, "effort-command")
    await app.run_slash_command("/effort max")
    for _ in range(4):
        await pilot.pause()
    assert (await runtime.models.resolve(session_id))["effort"] == "max"
    assert "Max" in _notice(app)
    assert "this session only" in _notice(app)


async def test_effort_with_no_argument_reports_the_level_in_force(tui_app, runtime):
    app, pilot = tui_app
    await _open(app, pilot, runtime, "effort-command-report")
    await app.run_slash_command("/effort")
    for _ in range(4):
        await pilot.pause()
    assert "Current effort level: auto" in _notice(app), _notice(app)


async def test_an_unknown_level_lists_the_levels_and_the_usage(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _open(app, pilot, runtime, "effort-command-bad")
    await app.run_slash_command("/effort turbo")
    for _ in range(4):
        await pilot.pause()
    said = _notice(app)
    assert "Usage: /effort" in said
    assert "Effort levels:" in said
    assert "xhigh" in said and "auto" in said
    assert (await runtime.models.resolve(session_id))["effort"] == "auto"


async def test_the_footer_follows_the_sessions_model_event(tui_app, runtime):
    """``session.model_changed`` repaints the footer with the new model (REND-23)."""
    app, pilot = tui_app
    await _open(app, pilot, runtime, "model-command-footer")
    runtime.config.model.available = ["footer-model"]
    await app.run_slash_command("/model footer-model")
    for _ in range(6):
        await pilot.pause()
    assert app.session_model == "footer-model", app.session_model
    assert app._status().model == "footer-model"


async def test_a_switch_asks_the_page_to_redraw(tui_app, runtime):
    """The command path has no event to follow, so it refreshes the page itself."""
    from agt.tui.components.composer import Composer

    app, pilot = tui_app
    await _open(app, pilot, runtime, "model-command-refresh")
    runtime.config.model.available = ["refreshed-model"]
    refreshed: list[str] = []

    async def refresh_data() -> None:
        refreshed.append("refresh")

    page = app.screen
    original = page.refresh_data
    page.refresh_data = refresh_data  # type: ignore[method-assign]
    try:
        await app.run_slash_command("/model refreshed-model")
        for _ in range(6):
            await pilot.pause()
    finally:
        page.refresh_data = original  # type: ignore[method-assign]
    assert refreshed, "a switch must ask the page to redraw"
    # The composer is still the page's own, so the frame survived the redraw.
    assert app.screen.query_one("#session-composer", Composer) is not None
