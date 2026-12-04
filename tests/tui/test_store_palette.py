"""TUI store, palette and navigation edge coverage."""

from __future__ import annotations

from agt.tui.state.store import UIState


def test_apply_event_full_paths():
    store = UIState()
    store.sessions["s1"] = {"id": "s1", "status": "active"}
    store.agents["a1"] = {"id": "a1", "status": "running", "session_id": "s1"}
    touched = store.apply_event(
        {
            "event_type": "agent.progress",
            "session_id": "s1",
            "agent_id": "a1",
            "payload": {"message": "step"},
        }
    )
    assert touched["event_type"] == "agent.progress"
    assert "agent" in touched

    for event_type, expected in (
        ("agent.completed", "completed"),
        ("agent.failed", "failed"),
        ("agent.terminated", "terminated"),
        ("agent.interrupted", "interrupted"),
    ):
        store.apply_event(
            {"event_type": event_type, "session_id": "s1", "agent_id": "a1", "payload": {}}
        )
        assert store.agents["a1"]["status"] == expected

    store.apply_event(
        {
            "event_type": "permission.requested",
            "session_id": "s1",
            "agent_id": "a1",
            "payload": {"request_id": "perm1", "operation": "exec"},
        }
    )
    assert "perm1" in store.approvals
    store.apply_event(
        {"event_type": "permission.approved", "payload": {"request_id": "perm1"}}
    )
    assert "perm1" not in store.approvals
    store.apply_event({"event_type": "session.completed", "session_id": "s1", "payload": {}})
    assert store.sessions["s1"]["status"] == "completed"
    assert len(store.activity) >= 7


def test_apply_event_unknown_ids_safe():
    store = UIState()
    touched = store.apply_event(
        {"event_type": "agent.progress", "session_id": "ghost", "agent_id": "ghost", "payload": {}}
    )
    assert touched["session_id"] == "ghost"


def test_replace_helpers():
    store = UIState()
    store.replace_sessions([{"id": "s1"}])
    store.replace_agents([{"id": "a1"}])
    store.replace_tasks([{"id": "t1"}])
    store.replace_approvals([{"id": "p1"}])
    assert set(store.sessions) == {"s1"}
    assert set(store.agents) == {"a1"}
    assert set(store.tasks) == {"t1"}
    assert set(store.approvals) == {"p1"}


def test_notifications_routing():
    fired: list[tuple[str, str]] = []

    class FakeApp:
        def notify(self, message, severity="information", timeout=4):
            fired.append((message, severity))

    from agt.tui.components.notifications import notify_runtime_event

    prefs = {"agent_completed": True, "agent_failed": True, "permission_requested": True}
    notify_runtime_event(FakeApp(), {"event_type": "agent.completed", "agent_id": "a"}, prefs)
    notify_runtime_event(FakeApp(), {"event_type": "agent.failed", "agent_id": "a"}, prefs)
    notify_runtime_event(
        FakeApp(),
        {"event_type": "permission.requested", "agent_id": "a", "payload": {"operation": "exec"}},
        prefs,
    )
    assert len(fired) == 3
    # Disabled notifications are skipped.
    fired.clear()
    notify_runtime_event(FakeApp(), {"event_type": "agent.completed", "agent_id": "a"}, {"agent_completed": False})
    assert fired == []


async def test_command_palette_filter_and_execute(tui_app):
    from tests.fixtures.conftest import wait_for

    app, pilot = tui_app
    from textual.widgets import Input, OptionList

    from agt.tui.components.command_palette import CommandPalette

    app.action_palette()
    await wait_for(lambda: isinstance(app.screen, CommandPalette), timeout=3)
    await pilot.pause()
    palette = app.screen
    input_widget = palette.query_one("#palette-input", Input)
    input_widget.value = "set"
    palette.on_input_changed(Input.Changed(input_widget, "set"))
    await pilot.pause()
    option_list = palette.query_one("#palette-list", OptionList)
    assert option_list.option_count >= 1
    # Executing the highlighted row navigates somewhere and closes the palette.
    # The old assertion called the private _execute_highlighted and then only
    # checked that the palette had gone, which stayed true even when the row did
    # nothing: assert the destination instead.
    assert palette.highlighted_row() is not None
    palette._execute_highlighted()
    await pilot.pause()
    await wait_for(lambda: not isinstance(app.screen, CommandPalette), timeout=3)
    assert app.screen.page_name in {"settings", "home"}
