"""How much animation the TUI draws (A11Y-01).

Three levels, the same three ``tui-design.md`` §4.7 specifies:

``full``
    Everything animates: the tool spinner, the working meter, the elapsed
    tickers, the hub's row spinner.

``reduced``
    Every *decorative* mark is frozen to a still glyph — the tool spinner
    becomes one braille cell, the working meter becomes its resting form, the
    hub's spinner becomes a dot — while the elapsed counters keep ticking once
    a second. Elapsed time is information, and one digit per second is the
    minimum motion that can carry it; Claude Code stopped the tickers entirely
    in reduced mode, which the design notes record as a deliberate deviation
    (``tui-design.md`` §4.7, marked ``[I]``).

``off``
    As ``reduced``, and nothing repaints on its own: a counter changes only
    when another change repaints the row. That is Claude Code's reduced
    behaviour, and it is the reason the level is a three-way setting rather
    than a boolean.

The level lives here, in a module that imports no renderer, because *every* renderer has to ask the same question — the transcript's tool
rows, the footer's meter, the hub's rows, the app's tick. A renderer that read
the setting itself would drift from the others the first time a new surface was
added.

``AGT_TUI_REDUCED_MOTION`` is read here too, so a shell profile can ask for
reduced motion without editing ``config.toml``: any value but ``0``/``false``
lowers ``full`` to ``reduced``. It can only *lower* the level — a user who set
``off`` in the file is not talked back up by an environment variable that only
claims reduction.
"""

from __future__ import annotations

import os

from agt.config.models import Motion
from agt.plugins import points
from agt.tui.parts import filtered

__all__ = [
    "MOTION_ENV",
    "Motion",
    "level_from_config",
    "motion_level",
    "pulses",
    "set_motion",
    "still_marks",
    "ticks",
]

LEVEL = points.declare(
    "tui.motion", "filter", "How much the TUI animates, as it starts: `full`, `reduced` or `off`."
)

#: The environment key that lowers motion for one shell.
MOTION_ENV = "AGT_TUI_REDUCED_MOTION"


#: The level in force. ``full`` until the app applies the configuration: a
#: renderer used outside an app (a unit test, a one-off script) gets the
#: behaviour the product documents as the default.
_level: Motion = Motion.FULL


def level_from_config(value: str | None, *, env: dict[str, str] | None = None) -> Motion:
    """The configured level, lowered by ``AGT_TUI_REDUCED_MOTION`` when set.

    An unknown value keeps ``full`` rather than guessing: the config model
    validates the key, so a bad value here is a caller's bug, and silently
    freezing the UI for it would hide the bug.
    """
    environ = os.environ if env is None else env
    try:
        level = Motion(str(value or Motion.FULL).strip().casefold())
    except ValueError:
        level = Motion.FULL
    flag = str(environ.get(MOTION_ENV, "")).strip().casefold()
    if flag and flag not in {"0", "false", "no", "off"} and level is Motion.FULL:
        level = Motion.REDUCED
    return filtered(LEVEL, level, lambda value: Motion(str(value).strip().casefold()))


def set_motion(level: Motion | str) -> Motion:
    """Make *level* active; returns it, so a caller can report what it did."""
    global _level
    try:
        _level = Motion(str(level).strip().casefold())
    except ValueError:
        _level = Motion.FULL
    return _level


def motion_level() -> Motion:
    """The level every renderer should draw at."""
    return _level


def still_marks() -> bool:
    """Whether decorative marks must be frozen (``reduced`` and ``off``)."""
    return _level is not Motion.FULL


def ticks() -> bool:
    """Whether elapsed counters may repaint on their own.

    False at ``off`` only: at ``reduced`` a counter still advances once a
    second, because the elapsed time is what the row exists to report.
    """
    return _level is not Motion.OFF


def pulses() -> bool:
    """Whether a colour may breathe or a row may flash (``full`` only)."""
    return _level is Motion.FULL
