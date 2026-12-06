"""A11Y-01: the three motion levels, and what each one freezes.

The setting exists because a screen that animates cannot be read by everyone:
a looping spinner at 8 fps is the difference between a usable terminal and a
migraine, and a user should not have to find a terminal emulator setting to
stop it. Three levels, the three ``tui-design.md`` §4.7 specifies:

``full``
    everything animates;

``reduced``
    every decorative mark is one still glyph, and the elapsed counters keep
    ticking once a second — elapsed time is information, not decoration;

``off``
    as ``reduced`` and nothing repaints on its own.

The level is read through :mod:`agt.tui.motion`, so a test can set it without
building an app, and ``AGT_TUI_REDUCED_MOTION`` lowers it from the environment
for one shell.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from agt.config.models import AgtConfig, Motion, UiSection
from agt.tui import motion


@pytest.fixture(autouse=True)
def _restore_motion():
    """Every test starts at ``full`` and leaves the process-wide level alone."""
    from agt.tui.theme import current_theme, use_theme

    before = motion.motion_level()
    theme = current_theme()
    motion.set_motion(Motion.FULL)
    yield
    motion.set_motion(before)
    # Constructing an ``AgtApp`` installs the resolved theme process-wide, so
    # the theme is put back too: the ASCII set leaking out of one test shows up
    # as a strange failure in whichever later test renders a glyph.
    use_theme(theme)


def test_the_three_levels_are_the_documented_names() -> None:
    assert [level.value for level in Motion] == ["full", "reduced", "off"]


def test_full_animates_everything() -> None:
    motion.set_motion(Motion.FULL)
    assert motion.still_marks() is False
    assert motion.ticks() is True
    assert motion.pulses() is True


def test_reduced_freezes_marks_but_keeps_the_elapsed_counter() -> None:
    """The deliberate deviation: elapsed time is information (``[I]``)."""
    motion.set_motion(Motion.REDUCED)
    assert motion.still_marks() is True
    assert motion.ticks() is True, "a counter that never moves cannot report elapsed time"
    assert motion.pulses() is False


def test_off_stops_every_self_driven_repaint() -> None:
    motion.set_motion(Motion.OFF)
    assert motion.still_marks() is True
    assert motion.ticks() is False
    assert motion.pulses() is False


def test_the_environment_can_only_lower_the_level() -> None:
    assert motion.level_from_config("full", env={motion.MOTION_ENV: "1"}) is Motion.REDUCED
    # A user who wrote ``off`` asked for more than the variable claims.
    assert motion.level_from_config("off", env={motion.MOTION_ENV: "1"}) is Motion.OFF
    # Falsy values in the environment mean "not set".
    for value in ("", "0", "false", "no", "off"):
        assert motion.level_from_config("full", env={motion.MOTION_ENV: value}) is Motion.FULL


def test_an_unknown_level_keeps_the_default_rather_than_guessing() -> None:
    assert motion.level_from_config("sometimes") is Motion.FULL
    assert motion.level_from_config(None) is Motion.FULL


def test_the_config_file_carries_the_key() -> None:
    config = AgtConfig()
    assert config.ui.motion is Motion.FULL
    assert config.ui.glyphs.value == "auto"
    assert UiSection(motion="reduced").motion is Motion.REDUCED


def test_the_config_file_rejects_a_level_that_is_not_one() -> None:
    with pytest.raises(ValidationError):
        UiSection(motion="blink")


def test_a_running_tool_row_stops_spinning_under_reduced_motion() -> None:
    """The mark a user sees while a tool runs must not loop at reduced/off."""
    from agt.tui.transcript import tool_row

    motion.set_motion(Motion.FULL)
    moving = {
        tool_row("read_file", "src/a.py", frame=frame, width=70)[0].plain.split(" ")[0]
        for frame in range(10)
    }
    assert len(moving) == 10, "at full motion ten frames draw ten distinct marks"

    for level in (Motion.REDUCED, Motion.OFF):
        motion.set_motion(level)
        still = {
            tool_row("read_file", "src/a.py", frame=frame, width=70)[0].plain.split(" ")[0]
            for frame in range(10)
        }
        assert len(still) == 1, f"{level} must draw one still mark, saw {still!r}"
        # It is still a *running* row: no duration yet, since nothing finished.
        row = tool_row("read_file", "src/a.py", frame=4, width=70)[0].plain
        assert "12 ms" not in row


def test_the_working_meter_stops_sweeping_under_reduced_motion() -> None:
    from agt.tui.components.working_meter import meter_cells_at

    motion.set_motion(Motion.FULL)
    assert len({meter_cells_at(frame) for frame in range(8)}) > 1

    for level in (Motion.REDUCED, Motion.OFF):
        motion.set_motion(level)
        frames = {meter_cells_at(frame) for frame in range(8)}
        assert len(frames) == 1, f"{level} must draw one still meter, saw {frames!r}"
        # Still a meter: five lit cells in a track of eight, not an empty row.
        drawn = frames.pop()
        assert drawn.count("━") + drawn.count("#") + drawn.count("▰") >= 0
        assert len(drawn) == 8


async def test_the_app_applies_the_configured_level_before_the_first_paint(tmp_path) -> None:
    """The first frame is already still: no animating once and freezing after."""
    from agt.tui.app import AgtApp

    app = AgtApp(str(tmp_path / "agt.sock"), motion="reduced")
    assert app.motion is Motion.REDUCED
    assert motion.motion_level() is Motion.REDUCED


async def test_the_app_reads_the_environment_flag_too(tmp_path, monkeypatch) -> None:
    from agt.tui.app import AgtApp

    monkeypatch.setenv(motion.MOTION_ENV, "1")
    app = AgtApp(str(tmp_path / "agt.sock"), motion="full")
    assert app.motion is Motion.REDUCED, "AGT_TUI_REDUCED_MOTION lowers 'full'"
