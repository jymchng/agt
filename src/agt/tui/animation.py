"""The animation primitives every surface shares (REND-18).

One clock, several marks. The requirement is a short list, and each item is here
as a pure function so the *timing* can be asserted without a terminal:

**A spinner while a turn runs.** :func:`spinner_frame` turns a frame count into a
glyph. The caller keeps the clock; this only says which frame is showing.

**A steady marker while a tool waits for approval.** :func:`tool_marker` draws
the marker still when the call is blocked on the user, and keeps the spinner
when it is working. That distinction is the point of the primitive: *any* moving
mark claims work is progressing, and a tool waiting for an approval is not
progressing. :func:`blink_on` remains available as an on/off phase for a surface
whose mark cannot spin; the transcript's running marker spins instead, because a
mark that blinks and spins at once is harder to read, not more informative.

**A brief completion flash.** :func:`flash_token` returns the token that fades a
finished row back to normal over a few frames, so a completion is visible without
a bell.

**All of it time-based.** Every function takes the *frame* the app's single clock
produced, never a per-widget counter. A late frame therefore shows the later
state rather than making a widget drift behind the others — the requirement's
"a late frame shows the later phase".

**Each has a static equivalent.** :func:`still_mark` is what every animated mark
becomes at ``reduced`` and ``off`` (A11Y-01), so no surface has to invent its own
frozen form.

**Nothing animates while replaying.** :func:`animating` is the one question a
renderer asks: a replayed transcript is history, and history does not move.
"""

from __future__ import annotations

from agt.plugins import points
from agt.tui.motion import pulses, still_marks

__all__ = [
    "BLINK_FRAMES",
    "FLASH_FRAMES",
    "animating",
    "blink_on",
    "flash_token",
    "spinner_frame",
    "still_mark",
    "tool_marker",
]

#: Frames a running tool's marker spends on, then off. At the app's 80 ms clock
#: that is a ~0.6 s blink: fast enough to read as "working", slow enough not to
#: flicker in a corner of the screen.
BLINK_FRAMES = 4

#: Frames a finished row stays tinted before it settles. Six frames is about
#: half a second — long enough to catch the eye on a row the user was not
#: looking directly at, short enough that a burst of completions does not paint
#: the transcript.
FLASH_FRAMES = 6


MARKER = points.declare(
    "tui.animation.marker", "filter", "A running tool's marker (context: frame, awaiting, replaying)."
)
FLASH = points.declare(
    "tui.animation.flash", "filter", "The theme token a just-finished row is tinted with; NONE for no tint (context: frame, since)."
)


def animating(*, replaying: bool = False) -> bool:
    """Whether decorative motion may run at all.

    False in a replayed transcript, which is history rather than a live turn:
    the row already has a duration and a result, so a spinner over it would be
    motion that means nothing. Also False at motion level ``off``, where the app
    does not advance its frame at all.
    """
    if replaying:
        return False
    return not still_marks()


def spinner_frame(frame: int, frames: tuple[str, ...]) -> str:
    """The *frame*th glyph of *frames*, wrapping. Empty *frames* yields ``""``.

    A tuple rather than a widget, so a test can assert the cycle without an app;
    and ``frame % len(frames)`` rather than a modulo the caller precomputes, so
    every surface uses the same phase rule and they stay in step.
    """
    if not frames:
        return ""
    return frames[frame % len(frames)]


def blink_on(frame: int) -> bool:
    """Whether the blinking marker is lit at *frame*: four on, four off."""
    return (frame // BLINK_FRAMES) % 2 == 0


def still_mark(live: str, rest: str) -> str:
    """*live* while motion is allowed, *rest* when it is not (A11Y-01).

    The static equivalent the requirement asks for: at ``reduced`` a looping mark
    becomes the still glyph the row would show if it had finished animating,
    rather than freezing on whatever frame it happened to reach — a frozen
    arbitrary frame looks like a bug, a deliberate still mark looks like a state.
    """
    return rest if still_marks() else live


def tool_marker(
    marker: str,
    *,
    frame: int,
    awaiting: bool = False,
    rest: str = "",
    replaying: bool = False,
    blink: bool = False,
) -> str:
    """A running tool's marker: steady while it waits, else *marker* as given.

    *awaiting* is true when the tool is blocked on the user — an approval or a
    question. Then the marker is drawn steady and in full, because every animated
    form of it is a claim that work is progressing, and that claim is false. This
    is the row's central distinction, and the one a reader of the screen depends
    on: a moving mark means "still busy, leave it", a still one means "this is
    waiting for you".

    *blink* asks for the on/off phase from :func:`blink_on`. It is off by
    default because the transcript's running marker is a *spinning* glyph, and a
    mark that blinks and spins at once is not more informative than one that
    spins — it is only harder to read, and it blanks the column on alternate
    frames. The blink is kept as its own channel for a surface with a mark that
    cannot spin.

    *rest* is the static equivalent used at ``reduced``/``off``, while replaying,
    and while awaiting; it defaults to the marker itself.
    """
    if awaiting or not animating(replaying=replaying):
        marker = rest or marker
    elif blink and not blink_on(frame):
        marker = " "
    return points.apply(MARKER, marker, frame=frame, awaiting=awaiting, replaying=replaying) or ""


def flash_token(frame: int, *, since: int = 0) -> str | None:
    """The theme token a just-finished row is tinted with, or ``None``.

    *since* is the frame the row finished on. The flash decays in three steps so
    it reads as a fade rather than a cut, and it is ``None`` once spent — the row
    then draws in its normal token, so nothing has to be told to stop.

    Under reduced motion there is no flash: a colour that appears and fades on
    its own is exactly the motion the setting asks to stop, and the row's
    duration and result already say it finished.
    """
    return points.apply(FLASH, _flash(frame, since), frame=frame, since=since)


def _flash(frame: int, since: int) -> str | None:
    if not pulses():
        return None
    elapsed = max(0, frame - since)
    if elapsed >= FLASH_FRAMES:
        return None
    if elapsed < FLASH_FRAMES // 2:
        return "success"
    return "text"
