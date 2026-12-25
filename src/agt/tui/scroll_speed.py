"""Wheel scrolling: the multiplier and the acceleration curve (CMD-42).

Claude Code's ``/scroll-speed`` sets two things: how far one wheel notch scrolls,
and whether a fast flick covers more than the slow notches before it. Both are
terminal-quality issues — a mouse whose one notch is three lines on the user's
desktop crawls or jumps here — so both are a *display* setting, like the theme,
and live in ``[ui]`` rather than in daemon state: they change what this client
draws, not what any agent does.

The arithmetic is here, as pure functions, because the interesting part is not
the multiplication:

* **One row per unit.** The value is what the dialog's row says — ``3`` means
  three lines per notch, exactly — because a setting whose label disagrees with
  its effect is worse than no setting. The default is Textual's own two-row
  notch, so a user who never opens ``/scroll-speed`` scrolls as before.
* **A flick accelerates.** A notch that arrives within :data:`ACCEL_WINDOW`
  seconds of the previous one is part of a flick, and each consecutive notch in
  a flick adds one notch's worth of rows, up to :data:`ACCEL_MAX` notches. A
  flick therefore covers ``rows·(1 + 2 + … + n)`` lines, which is what makes a
  hard flick reach the top of a transcript without a hundred separate notches.
* **A pause ends the flick.** The first notch after a pause carries no
  acceleration, so a user who scrolls once, reads, then scrolls again never gets
  a jump — the common case, and the one a naive accumulator ruins.
* **Both are bounded.** An unbounded curve turns one flick into a lost place in
  the transcript, and a notch of a thousand lines is indistinguishable from a
  jump to a random point.
"""

from __future__ import annotations

from dataclasses import dataclass

from agt.plugins import points

__all__ = [
    "ACCEL_MAX",
    "ACCEL_STEP",
    "ACCEL_WINDOW",
    "DEFAULT_SPEED",
    "MAX_SPEED",
    "MIN_SPEED",
    "ScrollSpeed",
    "clamp_speed",
    "rows_for_notch",
    "streak_after",
]

#: The lowest and highest number of rows one notch scrolls. Below 1 a notch is
#: invisible; above 10 one notch is half a screen, which is what the
#: acceleration is for.
MIN_SPEED = 1
MAX_SPEED = 10

#: Rows per notch when the user has never chosen. Two is Textual's own default,
#: so the setting reads as "times a normal notch" and choosing nothing changes
#: nothing.
DEFAULT_SPEED = 2

#: Notches closer together than this are one flick. A trackpad emits notches
#: every few milliseconds while a finger moves, a deliberate single click is far
#: slower, and 150 ms sits between them.
ACCEL_WINDOW = 0.15

#: Extra rows each consecutive notch in a flick adds: one notch's worth, so the
#: curve is linear rather than multiplicative and stays predictable.
ACCEL_STEP = 1

#: How many notches' worth of acceleration a flick can accumulate. Twelve is
#: about four hard flicks of a wheel: enough to cross a long transcript, small
#: enough that a flick still lands where the user aimed.
ACCEL_MAX = 12


ROWS = points.declare(
    "tui.scroll.rows", "filter", "Rows one wheel notch scrolls (context: speed, streak, since_last, acceleration)."
)


@dataclass(frozen=True)
class ScrollSpeed:
    """The persisted setting: rows per notch and whether a flick accelerates."""

    speed: int = DEFAULT_SPEED
    acceleration: bool = True

    def clamped(self) -> ScrollSpeed:
        """The same setting with the multiplier inside its range."""
        return ScrollSpeed(speed=clamp_speed(self.speed), acceleration=self.acceleration)


def clamp_speed(speed: int | str) -> int:
    """*speed* as a multiplier inside ``MIN_SPEED..MAX_SPEED``.

    An unparseable value becomes :data:`DEFAULT_SPEED` rather than raising: this
    reads a dialog's row and a command's argument, and neither is a reason to
    take the app down. A number out of range is clamped, and every caller that
    writes it back says so — silently turning 99 into 10 would leave the user
    believing the setting is 99.
    """
    try:
        value = int(speed)
    except (TypeError, ValueError):
        return DEFAULT_SPEED
    return max(MIN_SPEED, min(MAX_SPEED, value))


def rows_for_notch(
    speed: int = DEFAULT_SPEED,
    *,
    streak: int = 0,
    since_last: float | None = None,
    acceleration: bool = True,
) -> int:
    """How many rows one wheel notch scrolls.

    *speed* is rows per notch; *streak* is how many notches immediately preceded
    this one inside :data:`ACCEL_WINDOW`; *since_last* is the time since the
    previous notch, or ``None`` for the first of a flick. The result is
    ``speed × (1 + streak)``, with the streak capped at :data:`ACCEL_MAX` — a
    bounded curve, so a flick cannot overshoot past what the user meant.
    """
    multiplier = clamp_speed(speed)
    extra = 0
    if acceleration and since_last is not None and since_last <= ACCEL_WINDOW:
        extra = min(max(0, streak), ACCEL_MAX) * ACCEL_STEP
    rows = multiplier * (1 + extra)
    return points.apply(
        ROWS, rows, speed=speed, streak=streak, since_last=since_last, acceleration=acceleration
    )


def streak_after(streak: int, since_last: float | None) -> int:
    """The streak to carry into the next notch.

    A notch that arrived too late starts a new flick, so the count goes back to
    zero rather than building on a pause the user took to read.
    """
    if since_last is None or since_last > ACCEL_WINDOW:
        return 0
    return min(streak + 1, ACCEL_MAX)
