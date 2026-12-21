"""App chrome and lifecycle: title, footer state, notices, toasts and launcher.

The app owns the pieces every page inherits, so these are driven on the real app
where a screen matters (window title, selection copy, progress indicator) and on
plain attributes where the method is a pure fold (mode/model/goal tracking,
agent counts). ``run_tui`` is checked with a stub app class: it is launcher
wiring, and the one thing worth pinning is that every ``ui.*`` flag is handed to
the app before it runs.
"""

from __future__ import annotations

import time

import pytest


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


# ── what the footer folds ───────────────────────────────────────────────


def test_live_agent_count_counts_only_live_subagents_of_this_session() -> None:
    from agt.tui.app import AgtApp
    from agt.tui.state.store import UIState

    app = AgtApp("/tmp/unused.sock")
    app.state = UIState()
    app.current_session_id = "s1"
    app.state.agents = {
        "root": {"session_id": "s1", "parent_id": None, "status": "idle"},
        "child": {"session_id": "s1", "parent_id": "root", "status": "running"},
        "dead": {"session_id": "s1", "parent_id": "root", "status": "terminated"},
        "other": {"session_id": "s2", "parent_id": "x", "status": "running"},
    }
    assert app.live_agent_count() == 1
    app.current_session_id = None
    assert app.live_agent_count() == 0


def test_turn_running_reads_the_sessions_agents() -> None:
    from agt.tui.app import AgtApp
    from agt.tui.state.store import UIState

    app = AgtApp("/tmp/unused.sock")
    app.state = UIState()
    assert app.turn_running() is False
    app.current_session_id = "s1"
    app.state.agents = {
        "idle": {"session_id": "s1", "status": "idle"},
        "other": {"session_id": "s2", "status": "running"},
    }
    assert app.turn_running() is False
    app.state.agents["busy"] = {"session_id": "s1", "status": "waiting"}
    assert app.turn_running() is True


def test_the_status_state_marks_working_and_offline() -> None:
    from agt.tui.app import AgtApp
    from agt.tui.state.store import UIState

    app = AgtApp("/tmp/unused.sock")
    app.state = UIState()
    app.state.connected = False
    assert app._status().state == "offline"
    app.state.connected = True
    app.state.runtime_status = {"working": True, "working_detail": "running Bash"}
    working = app._status()
    assert working.state == "working"
    assert working.detail == "running Bash"
    app.state.turn_running = True
    app.state.runtime_status = {}
    assert app._status().state == "working"


def test_mode_and_model_events_are_followed_only_for_this_session() -> None:
    from agt.tui.app import AgtApp

    app = AgtApp("/tmp/unused.sock")
    app.current_session_id = "s1"
    app._track_mode(
        {"event_type": "session.mode_changed", "session_id": "s1", "payload": {"mode": "plan"}}
    )
    assert app.permission_mode == "plan"
    app._track_mode(
        {"event_type": "session.mode_changed", "session_id": "s2", "payload": {"mode": "default"}}
    )
    assert app.permission_mode == "plan"
    app._track_mode({"event_type": "something.else", "session_id": "s1", "payload": {}})
    assert app.permission_mode == "plan"

    app._track_model(
        {
            "event_type": "session.model_changed",
            "session_id": "s1",
            "payload": {"model": "gpt-6-luna", "effort": "high"},
        }
    )
    assert app.session_model == "gpt-6-luna"
    assert app.session_effort == "high"
    app._track_model(
        {"event_type": "session.model_changed", "session_id": "s2", "payload": {"model": "other"}}
    )
    assert app.session_model == "gpt-6-luna"


def test_goal_events_update_and_clear_the_footer_goal() -> None:
    from agt.tui.app import AgtApp

    app = AgtApp("/tmp/unused.sock")
    app.current_session_id = "s1"
    app._track_goal(
        {
            "event_type": "goal.set",
            "session_id": "s1",
            "payload": {"condition": "ship it", "created_at": "2024-01-01T00:00:00Z"},
        }
    )
    assert app.session_goal["condition"] == "ship it"
    assert app.session_goal["state"] == "active"
    assert app.session_goal["created_at"]
    app._track_goal({"event_type": "goal.met", "session_id": "s1", "payload": {}})
    assert app.session_goal["state"] == "met"
    assert app.session_goal["condition"] == "ship it"
    app._track_goal({"event_type": "goal.cleared", "session_id": "s1", "payload": {}})
    assert app.session_goal == {}
    app._track_goal({"event_type": "agent.message", "session_id": "s1", "payload": {}})
    assert app.session_goal == {}
    app._track_goal({"event_type": "goal.set", "session_id": "s2", "payload": {"condition": "x"}})
    assert app.session_goal == {}


def test_set_goal_is_a_public_setter() -> None:
    from agt.tui.app import AgtApp

    app = AgtApp("/tmp/unused.sock")
    app.set_goal({"condition": "x", "state": "active"})
    assert app.session_goal == {"condition": "x", "state": "active"}
    app.set_goal(None)
    assert app.session_goal == {}


# ── the window title ───────────────────────────────────────────────────


async def test_the_title_follows_the_page(tui):
    app, pilot = tui
    await app.navigator.navigate("hub")
    await pilot.pause()
    app.state.approvals = {}
    assert app.format_window_title() == "agt agents"
    app.state.approvals = {"a": {}, "b": {}}
    assert "2 need you" in app.format_window_title()

    await app.navigator.navigate("home")
    await pilot.pause()
    app.set_session_title("my session")
    assert app.title == "my session"
    assert "my session" in app.format_window_title()
    app.set_session_title("")
    assert app.title == "agt"
    assert app.format_window_title() == "agt"


async def test_set_title_and_install_title_remember_the_tab(tui):
    app, _pilot = tui
    app._install_title("agt")
    assert app._entered_title == "agt"
    app.set_title("named")
    assert app.title == "named"


# ── notices and toasts ────────────────────────────────────────────────


async def test_a_notice_expires_on_the_tick(tui):
    app, _pilot = tui
    app._notify("info", "hello")
    assert app.state.notice is not None
    app._notice_deadline = time.monotonic() - 1
    app._tick()
    assert app.state.notice is None


async def test_a_toast_expires_on_the_tick_and_the_deadline(tui):
    app, _pilot = tui
    app.show_toast("draft stashed", seconds=None)
    assert app.active_toast() == "draft stashed"
    app.show_toast("timed", seconds=5)
    assert app.active_toast() == "timed"
    app._toast_deadline = time.monotonic() - 1
    assert app.active_toast() == ""
    app._tick()
    assert app._toast == ""
    app.clear_toast()
    app.show_toast("gone soon")
    app.clear_toast()
    assert app.active_toast() == ""


async def test_a_toast_with_no_deadline_stays_until_cleared(tui):
    app, _pilot = tui
    app.show_toast("until next key")
    assert app._toast_deadline == 0.0
    assert app.active_toast() == "until next key"
    app.clear_toast()
    assert app._toast == ""


async def test_textual_notifications_are_folded_into_the_notice_row(tui):
    app, _pilot = tui
    app.notify("plain information")
    assert app.state.notice.message == "plain information"
    app.notify("careful", severity="warning")
    assert app.state.notice.severity == "warning"
    app.notify("broken", severity="error")
    assert app.state.notice.severity == "error"


# ── quitting and interrupting ────────────────────────────────────────


async def test_one_ctrl_c_arms_the_exit(tui):
    app, _pilot = tui
    app._quit_armed = False
    app.action_quit_confirm()
    assert app._quit_armed is True
    assert app._quit_armed_until > time.monotonic()
    assert "Ctrl-C again" in app.state.notice.message


async def test_one_ctrl_d_arms_the_exit(tui):
    app, _pilot = tui
    app.action_quit_confirm_d()
    assert app._ctrl_d_armed_until > time.monotonic()
    assert "Ctrl-D again" in app.state.notice.message


async def test_interrupting_without_a_session_does_nothing(tui):
    app, _pilot = tui
    app.request_interrupt(None)


async def test_interrupting_a_turn_asks_the_daemon(tui, runtime):
    from agt.ipc.client import RuntimeClient

    app, pilot = tui
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": "interrupt"})
    finally:
        await client.close()
    await app.navigator.navigate("session", session_id=created["session"]["id"])
    await pilot.pause()
    app.request_interrupt(created["session"]["id"])
    for _ in range(6):
        await pilot.pause()
    assert "Interrupted" in app.state.notice.message


# ── permission mode, todos and transcript ────────────────────────────


async def test_cycling_the_mode_without_a_session_is_refused(tui):
    app, _pilot = tui
    app.current_session_id = None
    app.cycle_permission_mode()
    assert "no session to change mode" in app.state.notice.message


async def test_cycling_the_mode_asks_the_daemon(tui, runtime):
    from agt.ipc.client import RuntimeClient

    app, pilot = tui
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": "cycle"})
    finally:
        await client.close()
    await app.navigator.navigate("session", session_id=created["session"]["id"])
    await pilot.pause()
    before = app.permission_mode
    app.cycle_permission_mode()
    for _ in range(8):
        await pilot.pause()
    assert app.permission_mode != before


async def test_a_failed_mode_cycle_is_reported(tui, runtime, monkeypatch):
    from agt.ipc.client import RuntimeClient

    app, pilot = tui
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": "cycle fails"})
    finally:
        await client.close()
    await app.navigator.navigate("session", session_id=created["session"]["id"])
    await pilot.pause()

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    app.cycle_permission_mode()
    for _ in range(6):
        await pilot.pause()
    assert "mode:" in app.state.notice.message


async def test_todos_need_a_session_and_then_report(tui, runtime):
    from agt.ipc.client import RuntimeClient

    app, pilot = tui
    app.current_session_id = None
    app.action_toggle_todos()
    assert "no session to show todos" in app.state.notice.message

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": "todos"})
    finally:
        await client.close()
    await app.navigator.navigate("session", session_id=created["session"]["id"])
    await pilot.pause()
    app.action_toggle_todos()
    for _ in range(6):
        await pilot.pause()
    assert "Todo" in app.state.notice.message or "todos" in app.state.notice.message.lower()


async def test_a_failed_todos_read_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    app.current_session_id = "whatever"

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    app.action_toggle_todos()
    for _ in range(6):
        await pilot.pause()
    assert "todos:" in app.state.notice.message


async def test_the_detailed_transcript_toggles_and_reaches_the_page(tui):
    app, pilot = tui
    await app.navigator.navigate("session", session_id="")
    await pilot.pause()
    before = app.detailed_transcript
    app.action_toggle_transcript()
    await pilot.pause()
    assert app.detailed_transcript is not before
    assert "transcript:" in app.state.notice.message


async def test_every_forwarded_global_key_reaches_its_action(tui, monkeypatch):
    app, _pilot = tui
    seen: list[str] = []
    for name in (
        "action_toggle_transcript",
        "action_toggle_todos",
        "action_history_search",
        "action_edit_prompt",
        "action_model_picker",
        "action_copy_selection",
    ):
        monkeypatch.setattr(app, name, (lambda n: lambda: seen.append(n))(name))
    for key in ("ctrl+o", "ctrl+t", "ctrl+r", "ctrl+g", "alt+p", "ctrl+shift+c"):
        app.handle_global_key(key)
    assert seen == [
        "action_toggle_transcript",
        "action_toggle_todos",
        "action_history_search",
        "action_edit_prompt",
        "action_model_picker",
        "action_copy_selection",
    ]


# ── the clipboard ────────────────────────────────────────────────────


async def test_copying_a_selection_tries_the_fallback_chain(tui, monkeypatch):
    app, _pilot = tui
    copied: list[str] = []
    monkeypatch.setattr(app, "_copy_with_fallback", copied.append)
    app.screen.get_selected_text = lambda: "  "
    app.action_copy_selection()
    assert copied == []
    assert app.state.notice.message == "nothing selected"
    app.screen.get_selected_text = lambda: "chosen text"
    app.action_copy_selection()
    assert copied == ["chosen text"]


async def test_the_copy_fallbacks_report_which_route_worked(tui, monkeypatch):
    from types import SimpleNamespace

    app, _pilot = tui
    monkeypatch.setattr(
        "agt.tui.app.copy_to_clipboard", lambda text: (True, "copied by helper")
    )
    app._copy_with_fallback("text")
    assert app.state.notice.message == "copied by helper"

    monkeypatch.setattr("agt.tui.app.copy_to_clipboard", lambda text: (False, "no helper"))
    monkeypatch.setattr(
        "agt.tui.app.copy_to_tmux_buffer",
        lambda text: SimpleNamespace(ok=True, message="copied to tmux buffer"),
    )
    app._copy_with_fallback("text")
    assert app.state.notice.message == "copied to tmux buffer"

    monkeypatch.setattr(
        "agt.tui.app.copy_to_tmux_buffer",
        lambda text: SimpleNamespace(ok=False, message="no tmux either"),
    )
    written: list[str] = []
    monkeypatch.setattr(app, "copy_to_clipboard", written.append)
    app._copy_with_fallback("some text")
    assert written == ["some text"]
    assert "OSC 52" in app.state.notice.message


async def test_a_selection_is_copied_once_when_the_drag_ends(tui, monkeypatch):
    app, _pilot = tui
    copied: list[str] = []
    monkeypatch.setattr(app, "_copy_with_fallback", copied.append)
    app.screen.get_selected_text = lambda: "selected"
    app.screen._selecting = False
    app._last_copied = ""
    app.on_selection_updated(type("Event", (), {"selection": object()})())
    assert copied == ["selected"]
    # The same selection again is not copied twice.
    app.on_selection_updated(type("Event", (), {"selection": object()})())
    assert copied == ["selected"]
    # A cleared selection is ignored.
    app.on_selection_updated(type("Event", (), {"selection": None})())
    assert copied == ["selected"]


async def test_a_selection_still_being_dragged_is_not_copied(tui, monkeypatch):
    app, _pilot = tui
    copied: list[str] = []
    monkeypatch.setattr(app, "_copy_with_fallback", copied.append)
    app.screen.get_selected_text = lambda: "selected"
    app.screen._selecting = True
    app.on_selection_updated(type("Event", (), {"selection": object()})())
    assert copied == []


# ── wheel scrolling ──────────────────────────────────────────────────


async def test_a_wheel_notch_sets_the_scroll_sensitivity_and_streak(tui):
    app, _pilot = tui
    app._scroll_at = 0.0
    app._scroll_streak = 0
    app._scroll_by(1, type("Event", (), {"ctrl": False, "shift": False})())
    # The first notch of a flick has nothing to accelerate from.
    assert app._scroll_streak == 0
    assert app.scroll_sensitivity_y >= 1
    first = app.scroll_sensitivity_y
    app._scroll_by(1, type("Event", (), {"ctrl": False, "shift": False})())
    # A second notch arriving immediately is accelerated, never slower.
    assert app._scroll_streak == 1
    assert app.scroll_sensitivity_y >= first


async def test_ctrl_and_shift_wheel_keep_the_terminals_own_rate(tui):
    app, _pilot = tui
    before = app.scroll_sensitivity_y
    app._scroll_by(1, type("Event", (), {"ctrl": True, "shift": False})())
    assert app.scroll_sensitivity_y == before
    app._scroll_by(-1, type("Event", (), {"ctrl": False, "shift": True})())
    assert app.scroll_sensitivity_y == before


async def test_applying_a_scroll_speed_resets_the_streak(tui, monkeypatch):
    from agt.tui.scroll_speed import ScrollSpeed

    app, _pilot = tui
    app._scroll_streak = 4
    app._scroll_at = 99.0
    written: list[tuple] = []
    monkeypatch.setattr(
        "agt.config.writer.write_ui_setting",
        lambda key, value: written.append((key, value)),
    )
    app.apply_scroll_speed(ScrollSpeed(speed=5, acceleration=False))
    assert app.scroll_speed.speed == 5
    assert app._scroll_streak == 0
    assert written == [("scroll_speed", 5), ("scroll_acceleration", False)]


async def test_a_failed_scroll_speed_write_keeps_the_setting_for_this_run(tui, monkeypatch):
    from agt.tui.scroll_speed import ScrollSpeed

    app, _pilot = tui

    def refuse(key, value):
        raise OSError("read-only config")

    monkeypatch.setattr("agt.config.writer.write_ui_setting", refuse)
    app.apply_scroll_speed(ScrollSpeed(speed=4, acceleration=True))
    assert app.scroll_speed.speed == 4
    assert "this run only" in app.state.notice.message


# ── terminal and lifecycle ──────────────────────────────────────────


async def test_the_terminal_is_restored_idempotently(tui):
    app, _pilot = tui
    app.restore_terminal()
    assert app._restored is True
    assert app._entered_title is None
    app.restore_terminal()


async def test_redraw_clears_and_repaints(tui):
    app, pilot = tui
    app.action_redraw()
    await pilot.pause()
    assert app.state.notice.message == "redrawn"


async def test_suspend_does_nothing_when_it_is_disabled(tui):
    app, _pilot = tui
    app.can_suspend = False
    app.action_suspend()  # must not touch the terminal


async def test_focus_and_blur_manage_the_animation(tui):
    app, _pilot = tui
    app.on_app_blur(type("Event", (), {})())
    assert app.focused_terminal is False
    app._freeze_animation()
    assert app.animations_stopped is True
    app.on_app_focus(type("Event", (), {})())
    assert app.focused_terminal is True
    assert app.animations_stopped is False


async def test_progress_is_drawn_once_and_cleared(tui):
    app, _pilot = tui
    app.show_progress = True
    app._progress_drawn = False
    app.watch_work(True)
    assert app._progress_drawn is True
    app.watch_work(True)
    assert app._progress_drawn is True
    app.clear_progress()
    assert app._progress_drawn is False
    app.clear_progress()
    app.show_progress = False
    app.watch_work(True)
    assert app._progress_drawn is False


async def test_the_goal_breath_is_off_without_a_goal_or_motion(tui, monkeypatch):
    app, _pilot = tui
    app.session_goal = {}
    assert app._goal_breath_step() == -1
    app.session_goal = {"state": "active", "created_at": "2024-01-01T00:00:00Z"}
    app.animations_stopped = True
    assert app._goal_breath_step() == -1
    app.animations_stopped = False
    monkeypatch.setattr(app, "truecolor", lambda: False)
    assert app._goal_breath_step() == -1
    monkeypatch.setattr(app, "truecolor", lambda: True)
    app.session_goal = {"state": "active", "created_at": "not a stamp"}
    assert app._goal_breath_step() == -1
    app.session_goal = {"state": "active", "created_at": "2024-01-01T00:00:00Z"}
    assert app._goal_breath_step() >= 0


async def test_a_write_with_no_driver_is_ignored(tui):
    app, _pilot = tui
    driver = app._driver
    app._driver = None
    try:
        app._write_terminal("anything")
    finally:
        # Textual's own teardown reads the driver, so put it back.
        app._driver = driver


async def test_truecolor_answers_a_bool(tui):
    app, _pilot = tui
    assert isinstance(app.truecolor(), bool)


# ── the launcher ─────────────────────────────────────────────────────


def test_run_tui_hands_every_setting_to_the_app(monkeypatch, capsys):
    import agt.tui.app as module

    captured: dict = {}

    class _StubApp:
        def __init__(self, socket_path, **kwargs):
            captured["socket"] = socket_path
            captured["kwargs"] = kwargs
            self.show_progress = True
            self.show_turn_duration = True
            self.syntax_highlighting = True
            self.prompt_suggestions = True
            self.spell_check = False
            self.checker = ""
            self.current_session_id = "ses_1"
            self.turn_running = True

        def run(self) -> None:
            captured["ran"] = True

        def exit_line(self) -> str:
            return "Resume this session with: agt --resume ses_1 (still running)"

    monkeypatch.setattr(module, "AgtApp", _StubApp)
    code = module.run_tui(
        "/tmp/x.sock",
        "sessions",
        theme_name="light",
        progress=False,
        motion="reduced",
        glyphs_setting="ascii",
        scroll_speed=6,
        scroll_acceleration=False,
        endpoint="tcp://x:1",
        show_turn_duration=False,
        syntax_highlighting=False,
        prompt_suggestions=False,
        spell_check=True,
        checker="aspell",
        resume_session="ses_1",
    )
    assert code == 0
    assert captured["socket"] == "/tmp/x.sock"
    assert captured["kwargs"]["default_page"] == "sessions"
    assert captured["kwargs"]["theme_name"] == "light"
    assert captured["kwargs"]["start_session"] is False
    assert captured["kwargs"]["resume_session"] == "ses_1"
    assert captured["ran"] is True
    assert "Resume this session" in capsys.readouterr().out


def test_run_tui_prints_nothing_when_no_session_was_open(monkeypatch, capsys):
    import agt.tui.app as module

    class _StubApp:
        def __init__(self, socket_path, **kwargs):
            pass

        def run(self) -> None:
            pass

        def exit_line(self) -> str:
            return ""

    monkeypatch.setattr(module, "AgtApp", _StubApp)
    assert module.run_tui("/tmp/x.sock") == 0
    assert capsys.readouterr().out == ""
