"""Temporary check: the coordinator's session-page edit makes BG-01's pill live."""

from __future__ import annotations

from tests.fixtures.conftest import wait_for


async def _session(runtime, name: str = "parity") -> str:
    return (await runtime.sessions.create(name))["id"]


async def _open(app, pilot, session_id: str) -> None:
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()


async def test_the_session_footer_pill_follows_a_background_shell(tui_app, runtime) -> None:
    from agt.tui.components.status_bar import StatusBar
    from agt.turns.tools import start_background_shell

    app, pilot = tui_app
    session_id = await _session(runtime, "bg-pill")
    await _open(app, pilot, session_id)

    record = await start_background_shell(
        runtime, session_id=session_id, agent_id="a_bg", command="sleep 20"
    )
    try:
        await app.screen.refresh_data()
        await pilot.pause()
        assert app.status_state().shells == 1
        bar = app.screen.query_one(StatusBar)
        row = bar.model
        assert row.shells == 1
    except AssertionError:
        raise
    finally:
        await runtime.supervisor.terminate_instance(record["process_id"], grace=2.0)
    await wait_for(lambda: app.status_state().shells == 0, timeout=15.0)
