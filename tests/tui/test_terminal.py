"""The terminal-level rows: title, progress, focus, redraw, suspend, tmux.

These are the escape sequences a TUI writes at the terminal, not the widget
tree it draws, so they are tested as pure strings — and then, where it matters,
through the real app so the wiring is covered too.
"""

from __future__ import annotations

import pytest

from agt.tui.terminal import (
    FOCUS_IN,
    FOCUS_OFF,
    FOCUS_OFF_EVENT,
    FOCUS_ON,
    FORCE_REDRAW,
    PROGRESS_CLEAR,
    clear_title,
    focus_sequence,
    forces_redraw,
    progress_sequence,
    restore_title,
    set_title,
    tmux_advice,
)

# ── TERM-14: the terminal title ─────────────────────────────────────────────


def test_the_title_is_an_osc_zero_sequence():
    """``OSC 0`` sets both the icon name and the title, which every tab reads."""
    assert set_title("agt") == "\x1b]0;agt\x07"


def test_a_title_cannot_break_out_of_its_sequence():
    """A session name is user text: a BEL or ESC in it would end the sequence early."""
    sequence = set_title("evil\x07\x1b]0;pwned")
    assert sequence == "\x1b]0;evil]0;pwned\x07"
    # Exactly one ESC (the opener) and one BEL (the terminator).
    assert sequence.count("\x1b") == 1
    assert sequence.count("\x07") == 1


def test_a_title_keeps_printable_unicode():
    assert set_title("agt · fix the tests") == "\x1b]0;agt · fix the tests\x07"


def test_clearing_the_title_leaves_it_empty():
    assert clear_title() == "\x1b]0;\x07"


def test_restoring_an_empty_title_clears_it():
    assert restore_title("") == clear_title()


def test_restoring_a_previous_title_puts_it_back():
    assert restore_title("bash") == set_title("bash")


# ── TERM-15: the progress indicator ─────────────────────────────────────────


def test_a_running_turn_reports_indeterminate_progress():
    assert progress_sequence(running=True) == "\x1b]9;4;1\x07"


def test_a_percentage_is_included_when_known():
    assert progress_sequence(running=True, percent=42) == "\x1b]9;4;1;42\x07"


def test_a_percentage_is_clamped():
    """A number outside 0..100 is undefined behaviour; never print it."""
    assert "150" not in progress_sequence(running=True, percent=150)
    assert progress_sequence(running=True, percent=-5) == "\x1b]9;4;1;0\x07"


def test_stopping_clears_the_indicator():
    assert progress_sequence(running=False) == PROGRESS_CLEAR


# ── TERM-18: focus reporting ────────────────────────────────────────────────


def test_focus_reporting_can_be_asked_for_and_released():
    assert focus_sequence(True) == FOCUS_ON
    assert focus_sequence(False) == FOCUS_OFF
    assert FOCUS_ON == "\x1b[?1004h"
    assert FOCUS_OFF == "\x1b[?1004l"


def test_the_focus_events_are_the_terminal_ones():
    assert FOCUS_IN == "\x1b[I"
    assert FOCUS_OFF_EVENT == "\x1b[O"


# ── TERM-12: Ctrl+L ─────────────────────────────────────────────────────────


def test_ctrl_l_is_recognised_as_the_redraw_key():
    assert forces_redraw("\x0c")
    assert not forces_redraw("\x0d")
    assert not forces_redraw("l")


def test_the_redraw_sequence_clears_and_homes():
    assert FORCE_REDRAW == "\x1b[2J\x1b[H"


# ── TERM-22: tmux awareness ─────────────────────────────────────────────────


def test_outside_tmux_there_is_nothing_to_say(monkeypatch):
    # The real environment might itself be inside tmux, so pass an explicit one.
    advice = tmux_advice({"TERM": "xterm-256color"}, extended_keys=True)
    assert not advice.inside
    assert advice.hints() == []
    assert advice.footer() == ""


def test_inside_tmux_without_focus_events_hints_once():
    advice = tmux_advice({"TERM": "screen-256color", "TMUX": "/tmp/tmux-0/default,1,0"})
    assert advice.inside
    hints = advice.hints()
    assert len(hints) == 1
    assert "set -g focus-events on" in hints[0]
    assert advice.footer().startswith("⚠ ")


def test_focus_reported_and_extended_keys_means_no_hint():
    advice = tmux_advice(
        {"TERM": "tmux-256color", "TMUX": "/tmp/t,1,0"},
        focus_reported=True,
        extended_keys=True,
    )
    assert advice.hints() == []


def test_missing_extended_keys_is_named_with_its_fix():
    advice = tmux_advice(
        {"TERM": "tmux-256color", "TMUX": "/tmp/t,1,0"},
        focus_reported=True,
        extended_keys=False,
    )
    hints = advice.hints()
    assert len(hints) == 1
    assert "extended-keys" in hints[0]
    assert "shift+enter" in hints[0]


def test_the_tmux_prefix_is_read_so_the_hint_matches():
    advice = tmux_advice(
        {"TERM": "tmux", "TMUX": "/tmp/t,1,0", "AGT_TMUX_PREFIX": "C-a"}
    )
    assert advice.prefix == "C-a"


def test_nothing_is_ever_written_to_tmux_configuration():
    """TERM-22: hints only. Nothing here touches a file or runs a command."""
    advice = tmux_advice({"TERM": "screen", "TMUX": "/tmp/t,1,0"})
    for hint in advice.hints():
        assert "set -g" in hint  # the line the *user* would add
        assert "tmux" in hint


# ── the app's wiring ────────────────────────────────────────────────────────


class _Recorder:
    """Stands in for the driver: records every raw sequence the app writes."""

    def __init__(self) -> None:
        self.written: list[str] = []

    def write(self, data: str) -> None:
        self.written.append(data)

    def flush(self) -> None:  # pragma: no cover - parity with the driver
        return

    #: The driver protocol a running app asks for as it tears down.
    is_inline = False
    can_suspend = False

    def sequences(self) -> str:
        return "".join(self.written)


@pytest.fixture()
def app_with_recorder(monkeypatch):
    """An ``AgtApp`` whose terminal writes go to a recorder, not a terminal."""
    from agt.tui.app import AgtApp

    app = AgtApp("/tmp/does-not-exist.sock")
    recorder = _Recorder()
    app._driver = recorder
    return app, recorder


def test_the_app_titles_the_tab_with_the_session(app_with_recorder):
    app, recorder = app_with_recorder
    app.set_session_title("fix the parser")
    assert "fix the parser" in recorder.sequences()
    assert "agt" in recorder.sequences()


def test_the_hub_title_counts_what_needs_you():
    """TERM-14's hub title: ``N need you · agt agents``."""
    from agt.tui.app import AgtApp

    app = AgtApp("/tmp/does-not-exist.sock")
    app.state.approvals = {"a": {}, "b": {}}
    app._title_page = "hub"
    assert app.format_window_title() == "2 need you · agt agents"
    app.state.approvals = {}
    assert app.format_window_title() == "agt agents"


def test_progress_is_written_once_and_cleared_once(app_with_recorder):
    app, recorder = app_with_recorder
    app.show_progress = True
    app.watch_work(True)
    app.watch_work(True)
    assert recorder.sequences().count("\x1b]9;4;1") == 1
    app.watch_work(False)
    app.watch_work(False)
    assert recorder.sequences().count(PROGRESS_CLEAR) == 1


def test_the_progress_setting_switches_the_indicator_off(app_with_recorder):
    app, recorder = app_with_recorder
    app.show_progress = False
    app.watch_work(True)
    assert recorder.sequences() == ""


def test_restoring_puts_focus_reporting_and_title_back(app_with_recorder):
    app, recorder = app_with_recorder
    app._install_title("agt")
    app.watch_work(True)
    recorder.written.clear()
    app.restore_terminal()
    written = recorder.sequences()
    assert FOCUS_OFF in written
    assert clear_title() in written
    assert PROGRESS_CLEAR in written


def test_a_blurred_window_freezes_the_animation(app_with_recorder):
    """TERM-18: the spinner stops 2 s after focus leaves, and resumes on focus."""
    app, _recorder = app_with_recorder
    app._driving = True
    app.on_app_blur(None)
    assert app.focused_terminal is False
    app._freeze_animation()
    assert app.animations_stopped is True
    frame = app.state.frame
    app._tick()
    assert app.state.frame == frame, "the frame must not advance while blurred"
    app.on_app_focus(None)
    assert app.focused_terminal is True
    assert app.animations_stopped is False


def test_a_blur_that_regained_focus_before_the_timer_does_not_freeze(app_with_recorder):
    app, _recorder = app_with_recorder
    app.on_app_blur(None)
    app.on_app_focus(None)
    app._freeze_animation()
    assert app.animations_stopped is False


def test_the_redraw_action_clears_the_screen(app_with_recorder):
    app, recorder = app_with_recorder
    recorder.written.clear()
    app.action_redraw()
    assert FORCE_REDRAW in recorder.sequences()


def test_suspend_is_refused_when_the_app_says_it_cannot(app_with_recorder):
    app, recorder = app_with_recorder
    app.can_suspend = False
    app.action_suspend()  # must not raise, must not write
    assert recorder.sequences() == ""


# ── the config key and the launch path ──────────────────────────────────────


def test_the_progress_setting_is_in_the_default_config():
    from agt.config.models import UiSection

    assert UiSection().progress is True


def test_the_launch_path_passes_the_users_display_settings(monkeypatch):
    from agt import cli

    seen: dict = {}

    # ``**extra`` rather than a fixed list: this fake exists to prove the file's
    # values reach the app, and a new display key (CMD-42's wheel) must not need
    # the test rewritten to keep asserting that.
    def fake(socket_path, default_page="home", *, theme_name="dark", progress=True,
             motion="full", glyphs_setting="auto", **extra):
        seen.update(
            socket_path=socket_path,
            theme=theme_name,
            progress=progress,
            motion=motion,
            glyphs=glyphs_setting,
            **extra,
        )
        return 0

    monkeypatch.setattr("agt.tui.app.run_tui", fake)

    class Cfg:
        class ui:
            theme = "light"
            progress = False
            motion = "reduced"
            glyphs = "ascii"
            scroll_speed = 6
            scroll_acceleration = False
            # The three display keys added for REND-13/REND-04/COMP-24 are given
            # *false* so the assertion below is a closed set: a launch path that
            # dropped one of them would show up as a missing key, and a key the
            # launcher invented would show up as an extra one.
            show_turn_duration = False
            syntax_highlighting = False
            prompt_suggestions = False
            spell_check = False
            checker = ""

    assert cli._launch_tui("/run/agt.sock", Cfg) == 0
    assert seen == {
        "socket_path": "/run/agt.sock",
        # The endpoint is the connect target the socket path is relative to; a
        # launch that dropped it would connect nowhere.
        "endpoint": None,
        "theme": "light",
        "progress": False,
        "motion": "reduced",
        "glyphs": "ascii",
        "scroll_speed": 6,
        "scroll_acceleration": False,
        "show_turn_duration": False,
        "syntax_highlighting": False,
        "prompt_suggestions": False,
        # The composer's spelling settings travel with the display settings:
        # ``checker`` names the binary and ``spell_check`` says whether to use
        # it, so a launcher that passed one without the other would offer
        # spelling with no dictionary or a dictionary nobody asked for.
        "spell_check": False,
        "checker": "",
        # The launch target of the resume picker: None means "start a fresh
        # session"; an id or an empty string opens the picker.
        "resume_session": None,
    }


def test_a_flag_outranks_the_config_file(monkeypatch):
    """``--reduced-motion`` is the answer for a user who wants it off *now*."""
    from agt import cli

    seen: dict = {}

    def fake(socket_path, default_page="home", *, theme_name="dark", progress=True,
             motion="full", glyphs_setting="auto", **_extra):
        seen.update(motion=motion, glyphs=glyphs_setting)
        return 0

    monkeypatch.setattr("agt.tui.app.run_tui", fake)

    class Cfg:
        class ui:
            theme = "dark"
            progress = True
            motion = "off"
            glyphs = "unicode"

    cli._launch_tui("/run/agt.sock", Cfg, motion="reduced", glyphs_choice="ascii")
    assert seen == {"motion": "reduced", "glyphs": "ascii"}


def test_the_reduced_motion_shorthand_sets_the_level():
    from agt import cli

    parser = cli.build_parser()
    args = parser.parse_args(["--reduced-motion"])
    assert cli._motion_from_args(args) == "reduced"
    args = parser.parse_args([])
    assert cli._motion_from_args(args) is None, "no flag leaves the file's value alone"
    args = parser.parse_args(["--motion", "off"])
    assert cli._motion_from_args(args) == "off"


# ── synchronised output (TERM-13) ───────────────────────────────────────────


def test_the_frame_sequences_are_dec_mode_2026() -> None:
    """``CSI ? 2026 h`` begins a synchronised frame, ``l`` ends it."""
    from agt.tui.terminal import SYNC_BEGIN, SYNC_END, SYNC_OFF, SYNC_ON

    assert SYNC_ON == "\x1b[?2026h"
    assert SYNC_OFF == "\x1b[?2026l"
    assert SYNC_BEGIN == SYNC_ON
    assert SYNC_END == SYNC_OFF


async def test_the_mode_is_enabled_unconditionally() -> None:
    """A terminal that does not know the mode ignores it, so no probe is needed.

    A conditional would have to ask the terminal and wait for an answer before
    the first frame — a round trip at start-up to save a write that costs
    nothing.
    """
    from agt.tui.app import AgtApp

    app = AgtApp("/tmp/none.sock")
    written: list[str] = []
    async with app.run_test() as pilot:
        await pilot.pause()
        app._write_terminal = written.append  # type: ignore[method-assign]
        app.on_mount()
        await pilot.pause()
    assert "\x1b[?2026h" in written


@pytest.mark.parametrize(
    "name",
    ["xterm-256color", "wezterm", "tmux-256color", "xterm-ghostty", "screen-256color", "rio"],
)
def test_a_known_terminal_reports_support(name: str) -> None:
    from agt.tui.terminal import supports_sync

    assert supports_sync(name) is True


@pytest.mark.parametrize("name", ["", "vt100", "dumb", "linux", "ansi"])
def test_an_unknown_terminal_reports_no_support(name: str) -> None:
    """For the report, not for the write: the sequences are written regardless."""
    from agt.tui.terminal import supports_sync

    assert supports_sync(name) is False


def test_the_app_records_what_the_environment_offered(monkeypatch) -> None:
    from agt.tui.app import AgtApp

    monkeypatch.setenv("TERM", "xterm-256color")
    monkeypatch.delenv("TERM_PROGRAM", raising=False)
    assert AgtApp("/tmp/none.sock").sync_supported is True
