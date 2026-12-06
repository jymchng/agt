"""``/scroll-speed``: the wheel multiplier and the acceleration curve (CMD-42).

Three layers, tested apart because each answers a different question:

* :mod:`agt.tui.scroll_speed` — how many rows a notch is worth. Pure arithmetic,
  so the assertions are numbers and not pixels.
* :mod:`agt.config.writer` — how that number gets back into ``config.toml``
  without deleting whatever else lives there. Its whole reason to exist is the
  keys it must *not* touch, so most of these tests are about preservation.
* the app and its dialog — that the setting reaches the wheel, and that what the
  dialog calls "3 lines per notch" really is three rows.

The wiring test matters most: the first version of this row set
``scroll_down(speed=rows)`` from a handler named after the message, and both
halves were wrong — ``speed`` is animation speed, and the app never sees the
message because the driver posts the wheel through ``App.on_event``. Neither
mistake is visible from the source alone, so the test drives the real event.
"""

from __future__ import annotations

import pytest
from textual.app import ComposeResult
from textual.events import MouseScrollDown, MouseScrollUp
from textual.screen import Screen
from textual.widgets import Static

from agt.config.writer import ui_table_text, write_ui_setting
from agt.tui.scroll_speed import (
    ACCEL_MAX,
    ACCEL_WINDOW,
    DEFAULT_SPEED,
    MAX_SPEED,
    MIN_SPEED,
    ScrollSpeed,
    clamp_speed,
    rows_for_notch,
    streak_after,
)

# ── the arithmetic ───────────────────────────────────────────────────────────


def test_the_default_is_textuals_own_notch():
    """Choosing nothing must scroll exactly as an untouched Textual does."""
    assert DEFAULT_SPEED == 2
    assert ScrollSpeed().speed == DEFAULT_SPEED
    assert rows_for_notch(DEFAULT_SPEED) == DEFAULT_SPEED


def test_the_multiplier_is_rows_per_notch():
    """The dialog's label is the contract: ``3`` means three rows, not nine."""
    for speed in range(MIN_SPEED, MAX_SPEED + 1):
        assert rows_for_notch(speed, acceleration=False) == speed


def test_a_first_notch_never_accelerates():
    """No previous notch means no flick, so the first is worth a bare notch."""
    for speed in (1, 4, MAX_SPEED):
        assert rows_for_notch(speed, streak=5, since_last=None) == speed


def test_a_notch_after_a_pause_starts_again():
    """The user scrolled, read, then scrolled again: no jump."""
    assert rows_for_notch(3, streak=4, since_last=ACCEL_WINDOW + 0.01) == 3


def test_a_flick_grows_one_notch_at_a_time():
    speed = 2
    streak = 0
    rows = []
    for _ in range(4):
        rows.append(rows_for_notch(speed, streak=streak, since_last=0.01))
        streak = streak_after(streak, 0.01)
    assert rows == [2, 4, 6, 8], "each notch in a flick adds one notch's worth"


def test_the_curve_is_bounded():
    """An unbounded flick would scroll past where the user aimed."""
    huge = rows_for_notch(MAX_SPEED, streak=10_000, since_last=0.0)
    assert huge == MAX_SPEED * (1 + ACCEL_MAX)
    assert streak_after(10_000, 0.0) == ACCEL_MAX


def test_switching_acceleration_off_leaves_only_the_multiplier():
    for streak in (0, 3, ACCEL_MAX):
        assert rows_for_notch(4, streak=streak, since_last=0.0, acceleration=False) == 4


def test_a_streak_survives_only_inside_the_window():
    assert streak_after(2, ACCEL_WINDOW - 0.001) == 3
    assert streak_after(2, ACCEL_WINDOW) == 3, "the boundary is inside the flick"
    assert streak_after(2, ACCEL_WINDOW + 0.001) == 0
    assert streak_after(2, None) == 0


@pytest.mark.parametrize(("given", "expected"), [(1, 1), (0, 1), (-4, 1), (99, 10), (10, 10)])
def test_clamping_is_bounded_at_both_ends(given, expected):
    assert clamp_speed(given) == expected


def test_an_unparseable_multiplier_falls_back_to_the_default():
    """A dialog row or a command argument is not a reason to raise."""
    assert clamp_speed("wide") == DEFAULT_SPEED
    assert clamp_speed(None) == DEFAULT_SPEED


def test_a_numeric_string_is_read_as_its_number():
    assert clamp_speed("6") == 6


def test_clamped_returns_a_new_value_not_the_same_object():
    sloppy = ScrollSpeed(speed=40, acceleration=False)
    tight = sloppy.clamped()
    assert tight.speed == MAX_SPEED
    assert tight.acceleration is False
    assert sloppy.speed == 40, "the caller's value is not mutated"


# ── writing the setting back to config.toml ─────────────────────────────────


def test_a_missing_file_is_created_with_just_the_table(tmp_path):
    path = tmp_path / "config.toml"
    write_ui_setting("scroll_speed", 4, path)
    assert ui_table_text(path) == "scroll_speed = 4"
    assert path.read_text().startswith("[ui]")


def test_a_file_without_the_table_gains_one(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[runtime]\nlog_level = "debug"\n', encoding="utf-8")
    write_ui_setting("scroll_speed", 3, path)
    text = path.read_text()
    assert '[runtime]\nlog_level = "debug"\n' in text, "the other table is untouched"
    assert "[ui]\nscroll_speed = 3\n" in text


def test_an_existing_key_is_replaced_in_place(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[ui]\ntheme = \"dark\"\nscroll_speed = 1\nglyphs = \"auto\"\n", encoding="utf-8")
    write_ui_setting("scroll_speed", 7, path)
    text = path.read_text()
    assert "scroll_speed = 7" in text
    assert "scroll_speed = 1" not in text
    assert text.index("theme") < text.index("scroll_speed") < text.index("glyphs"), (
        "the key stays where the user put it"
    )


def test_a_new_key_lands_inside_the_table(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[ui]\ntheme = "dark"\n\n[runtime]\nlog_level = "info"\n', encoding="utf-8")
    write_ui_setting("scroll_acceleration", False, path)
    body = ui_table_text(path)
    assert body == 'theme = "dark"\nscroll_acceleration = false'
    assert "scroll_acceleration" not in path.read_text().split("[runtime]")[1]


def test_unknown_keys_and_comments_survive(tmp_path):
    """The whole point of editing text: a newer agt's keys are not deleted."""
    path = tmp_path / "config.toml"
    original = (
        "# my settings\n"
        "[ui]\n"
        "theme = \"dark\"\n"
        "# an experiment I turned off\n"
        "# scroll_speed = 9\n"
        "something_from_the_future = { nested = true }\n"
        "\n"
        "[other]\n"
        "keep = 1\n"
    )
    path.write_text(original, encoding="utf-8")
    write_ui_setting("scroll_acceleration", True, path)
    text = path.read_text()
    assert "# my settings" in text
    assert "something_from_the_future = { nested = true }" in text
    assert "[other]\nkeep = 1" in text
    assert "# scroll_speed = 9" in text, "a disabled key is not silently re-enabled"


def test_a_commented_out_key_is_not_mistaken_for_a_live_one(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text("[ui]\n# scroll_speed = 5\ntheme = \"dark\"\n", encoding="utf-8")
    write_ui_setting("scroll_speed", 2, path)
    text = path.read_text()
    assert "# scroll_speed = 5" in text
    assert "\nscroll_speed = 2" in text


def test_booleans_are_written_as_toml_not_python(tmp_path):
    """``True`` would be a TOML parse error; ``true`` is the scalar."""
    path = tmp_path / "config.toml"
    write_ui_setting("scroll_acceleration", True, path)
    assert "scroll_acceleration = true" in path.read_text()


def test_the_write_is_atomic(tmp_path, monkeypatch):
    """A crash mid-write must leave the previous file, never half of each."""
    import agt.config.writer as writer

    path = tmp_path / "config.toml"
    path.write_text("[ui]\nscroll_speed = 3\n", encoding="utf-8")
    before = path.read_text()

    def explode(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(writer.os, "replace", explode)
    with pytest.raises(OSError):
        write_ui_setting("scroll_speed", 8, path)
    assert path.read_text() == before
    leftovers = [child.name for child in tmp_path.iterdir() if child.name != "config.toml"]
    assert leftovers == [], f"the staged file was not cleaned up: {leftovers}"


def test_a_round_trip_is_readable_by_the_loader(tmp_path):
    """What the writer produces has to be what the loader accepts."""
    from agt.config.loader import load_config

    path = tmp_path / "config.toml"
    write_ui_setting("scroll_speed", 6, path)
    write_ui_setting("scroll_acceleration", False, path)
    config = load_config(path)
    assert config.ui.scroll_speed == 6
    assert config.ui.scroll_acceleration is False


# ── the setting reaches the wheel ───────────────────────────────────────────

class _WheelProbe(Screen):
    """A one-screen page whose only job is to be scrolled by a real wheel event."""

    CSS = "#body { height: 100%; } Static { height: 1; }"

    def __init__(self, app=None, params=None, **kwargs) -> None:
        # ``build_page`` constructs pages as ``page_cls(app, params)``, so the
        # probe has to accept (and ignore) them to be navigable.
        super().__init__(**kwargs)

    def compose(self) -> ComposeResult:
        from textual.containers import VerticalScroll

        with VerticalScroll(id="body"):
            for index in range(200):
                yield Static(f"row {index}")


def _wheel(direction: int, *, ctrl: bool = False, shift: bool = False, widget=None):
    """A wheel event as the terminal driver posts it: to the app, not a widget."""
    kind = MouseScrollDown if direction > 0 else MouseScrollUp
    return kind(widget, 5, 3, 0, 5, 3, 0, ctrl, shift, False)


class _Clock:
    """A monotonic clock the test advances, so a flick is not a race.

    The acceleration is measured against real elapsed time, and two notches
    posted back to back can straddle :data:`ACCEL_WINDOW` on a slow machine —
    which would be a *flaky* test, not a wrong app. Pinning the clock makes the
    assertion about the arithmetic.
    """

    def __init__(self) -> None:
        self.now = 1000.0

    def advance(self, seconds: float) -> None:
        self.now += seconds


@pytest.fixture
def wheel_clock(monkeypatch):
    """Pin the app's own clock, and hand back the handle that moves it."""
    import agt.tui.app as app_module

    clock = _Clock()
    monkeypatch.setattr(app_module.AgtApp, "_now", lambda self: clock.now)
    return clock


async def test_the_speed_setting_reaches_a_real_wheel_event():
    """The regression this row exists for.

    The event goes in through ``App.on_event`` — the path the terminal driver
    uses — and the viewport has to move by the rows the dialog promised. The
    first version of this code set nothing at all and still looked correct.
    """
    from agt.tui.app import AgtApp

    app = AgtApp("unused", start_session=False, scroll_speed=5, scroll_acceleration=False)
    app.page_registry.register("wheel-probe", _WheelProbe)
    async with app.run_test(size=(40, 20)) as pilot:
        await app.navigator.navigate("wheel-probe")
        await pilot.pause()
        view = app.screen.query_one("#body")
        app.post_message(_wheel(1))
        await pilot.pause()
        assert view.scroll_y == 5, "five rows per notch, as the dialog says"


async def test_a_slow_notch_does_not_inherit_the_previous_flick():
    """The streak is reset by the clock, so an idle app schedules nothing."""
    from agt.tui.app import AgtApp

    app = AgtApp("unused", start_session=False, scroll_speed=2, scroll_acceleration=True)
    app.page_registry.register("wheel-probe", _WheelProbe)
    async with app.run_test(size=(40, 20)) as pilot:
        await app.navigator.navigate("wheel-probe")
        await pilot.pause()
        view = app.screen.query_one("#body")
        # Move the clock past the window rather than sleeping through it: the
        # behaviour under test is the arithmetic, not the scheduler.
        app._scroll_at = 0.0
        app.post_message(_wheel(1))
        await pilot.pause()
        assert view.scroll_y == 2
        app._scroll_at -= ACCEL_WINDOW + 0.5
        app.post_message(_wheel(1))
        await pilot.pause()
        assert view.scroll_y == 4, "2 + 2: the second notch is not accelerated"


async def test_a_flick_covers_more_than_its_notches(wheel_clock):
    from agt.tui.app import AgtApp

    app = AgtApp("unused", start_session=False, scroll_speed=1, scroll_acceleration=True)
    app.page_registry.register("wheel-probe", _WheelProbe)
    async with app.run_test(size=(40, 20)) as pilot:
        await app.navigator.navigate("wheel-probe")
        await pilot.pause()
        view = app.screen.query_one("#body")
        # Four notches inside the window: the first has no predecessor to
        # measure against, so they are worth 1 + 1 + 2 + 3 rows.
        for _ in range(4):
            app.post_message(_wheel(1))
            await pilot.pause()
            wheel_clock.advance(0.01)
        assert app._scroll_streak == 3
        assert view.scroll_y == 7, "four separate notches would have been 4"


async def test_faster_notches_scroll_further_than_slow_ones(wheel_clock):
    """The user-visible claim of the row, measured against itself."""
    from agt.tui.app import AgtApp

    async def travelled(accelerate: bool) -> float:
        app = AgtApp("unused", start_session=False, scroll_speed=2, scroll_acceleration=accelerate)
        app.page_registry.register("wheel-probe", _WheelProbe)
        async with app.run_test(size=(40, 20)) as pilot:
            await app.navigator.navigate("wheel-probe")
            await pilot.pause()
            view = app.screen.query_one("#body")
            for _ in range(6):
                app.post_message(_wheel(1))
                await pilot.pause()
                wheel_clock.advance(0.01)
            return view.scroll_y

    slow = await travelled(False)
    fast = await travelled(True)
    assert slow == 12, "six notches at two rows"
    assert fast > slow, "acceleration must cover more ground than the bare multiplier"


async def test_scrolling_up_uses_the_same_multiplier():
    from agt.tui.app import AgtApp

    app = AgtApp("unused", start_session=False, scroll_speed=4, scroll_acceleration=False)
    app.page_registry.register("wheel-probe", _WheelProbe)
    async with app.run_test(size=(40, 20)) as pilot:
        await app.navigator.navigate("wheel-probe")
        await pilot.pause()
        view = app.screen.query_one("#body")
        view.scroll_end(animate=False)
        await pilot.pause()
        at_bottom = view.scroll_y
        app.post_message(_wheel(-1))
        await pilot.pause()
        assert view.scroll_y == at_bottom - 4


async def test_a_horizontal_wheel_is_left_alone():
    """Ctrl/Shift turn the wheel sideways; a vertical setting has no say."""
    from agt.tui.app import AgtApp

    app = AgtApp("unused", start_session=False, scroll_speed=9, scroll_acceleration=False)
    app.page_registry.register("wheel-probe", _WheelProbe)
    async with app.run_test(size=(40, 20)) as pilot:
        await app.navigator.navigate("wheel-probe")
        await pilot.pause()
        app.post_message(_wheel(1, ctrl=True))
        await pilot.pause()
        assert app.scroll_sensitivity_y == 9, "the vertical setting was not overwritten"


# ── the command and its dialog ──────────────────────────────────────────────


def test_the_command_is_listed_with_its_argument_hint():
    from agt.tui.commands import ACTIONS, ARGUMENT_HINTS

    assert "scroll-speed" in ACTIONS
    assert "wheel" in ACTIONS["scroll-speed"]
    assert "scroll-speed" in ARGUMENT_HINTS


def test_the_dialog_says_what_the_setting_does():
    from agt.tui.components.scroll_speed_dialog import describe

    assert describe(ScrollSpeed(speed=1, acceleration=True)) == "1 line per notch · accelerated"
    assert describe(ScrollSpeed(speed=3, acceleration=False)) == "3 lines per notch · no acceleration"


def test_the_dialog_opens_on_the_current_value():
    from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog

    dialog = ScrollSpeedDialog(ScrollSpeed(speed=6, acceleration=False))
    assert dialog.choices[dialog.index] == 6
    assert dialog.acceleration is False
    assert dialog.value() == ScrollSpeed(speed=6, acceleration=False)


def test_the_dialog_moves_within_range_and_stops_at_the_edges():
    from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog

    dialog = ScrollSpeedDialog(ScrollSpeed(speed=MIN_SPEED))
    dialog.action_move(-1)
    assert dialog.value().speed == MIN_SPEED, "the list does not wrap"
    for _ in range(100):
        dialog.action_move(1)
    assert dialog.value().speed == MAX_SPEED


def test_the_dialog_toggles_acceleration():
    from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog

    dialog = ScrollSpeedDialog(ScrollSpeed(acceleration=True))
    dialog.action_toggle_acceleration()
    assert dialog.value().acceleration is False
    dialog.action_toggle_acceleration()
    assert dialog.value().acceleration is True


async def test_cancel_saves_nothing(tui_app):
    from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog

    app, pilot = tui_app
    saved: list[ScrollSpeed] = []
    dialog = ScrollSpeedDialog(ScrollSpeed(speed=2), on_done=saved.append)
    app.push_screen(dialog)
    await pilot.pause()
    dialog.action_move(3)
    dialog.action_cancel()
    await pilot.pause()
    assert saved == [], "escape must not change the setting"
    assert app.screen is not dialog


async def test_save_hands_back_the_value_and_not_the_row_index(tui_app):
    from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog

    app, pilot = tui_app
    saved: list[ScrollSpeed] = []
    dialog = ScrollSpeedDialog(ScrollSpeed(speed=2, acceleration=True), on_done=saved.append)
    app.push_screen(dialog)
    await pilot.pause()
    dialog.action_move(2)
    dialog.action_toggle_acceleration()
    dialog.action_save()
    await pilot.pause()
    assert saved == [ScrollSpeed(speed=4, acceleration=False)]
    assert app.screen is not dialog


async def test_the_dialog_draws_every_row_and_says_how_to_leave(tui_app):
    """Row 1 of the dialog was cropped by a fixed height once; pin the count."""
    from textual.widgets import Static

    from agt.tui.components.scroll_speed_dialog import TITLE, ScrollSpeedDialog

    app, pilot = tui_app
    app.push_screen(ScrollSpeedDialog(ScrollSpeed(speed=3)))
    await pilot.pause()
    dialog = app.screen
    assert isinstance(dialog, ScrollSpeedDialog)
    plain = str(dialog.query_one("#speed-rows", Static).render())
    for speed in range(MIN_SPEED, MAX_SPEED + 1):
        noun = "line" if speed == 1 else "lines"
        assert f"{speed} {noun} per notch" in plain, f"row {speed} is missing"
    assert TITLE in str(dialog.query_one("#speed-title", Static).render())
    assert "esc" in str(dialog.query_one("#speed-title", Static).render())


async def test_every_dialog_row_is_actually_on_screen(tui_app):
    """The bug only a real terminal showed: ten rows declared, one painted.

    ``.speed-row { height: 1 }`` applied to the value list too, so the widget
    existed, rendered without error, and cropped rows 2-10. A render check on
    the widget's own text passes happily in that state, so this reads the
    composited screen region instead.
    """
    from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog

    app, pilot = tui_app
    app.push_screen(ScrollSpeedDialog(ScrollSpeed(speed=3)))
    await pilot.pause()
    rows = app.screen.query_one("#speed-rows")
    assert rows.size.height == MAX_SPEED - MIN_SPEED + 1, (
        f"the value list is {rows.size.height} rows tall; ten values need ten"
    )
    assert rows.region.height >= MAX_SPEED - MIN_SPEED + 1


async def test_the_cursor_does_not_shift_the_column(tui_app):
    """The mark replaces a blank of the same width, so the values line up."""
    from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog
    from agt.tui.theme import glyphs

    app, pilot = tui_app
    dialog = ScrollSpeedDialog(ScrollSpeed(speed=3))
    app.push_screen(dialog)
    await pilot.pause()
    lines = str(dialog.query_one("#speed-rows").render()).splitlines()
    assert len(lines) == MAX_SPEED - MIN_SPEED + 1
    mark = glyphs().picker_mark
    cursor_cells = {line[: len(mark)] for line in lines}
    assert cursor_cells == {" " * len(mark), mark}, (
        f"a row uses something other than the mark or its blank: {cursor_cells}"
    )
    # Every value therefore begins at the same index: strip the cursor and its
    # space, and the numbers and nouns must be exactly what the row promised.
    for row, line in enumerate(lines, start=MIN_SPEED):
        noun = "line" if row == 1 else "lines"
        assert line[len(mark) + 1 :] == f"{row} {noun} per notch"


async def test_saving_from_the_dialog_reports_what_was_written(tui_app):
    """Silently closing a modal leaves the user unsure anything was saved."""
    from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog

    app, pilot = tui_app
    app.open_scroll_speed_dialog()
    await pilot.pause()
    dialog = app.screen
    assert isinstance(dialog, ScrollSpeedDialog)
    dialog.action_move(2)
    dialog.action_toggle_acceleration()
    dialog.action_save()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None
    assert "scroll speed" in notice.message
    assert "4 lines per notch" in notice.message
    assert "no acceleration" in notice.message
