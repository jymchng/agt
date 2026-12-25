"""Auto-follow: whether new output should move the viewport, and what to say.

Claude Code follows the end of the transcript until the user scrolls up, and
then it *stops*: new output does not yank the viewport away from what the user
is reading. While the view is paused a pill sits at the right edge of the last
visible row (``TERM-04``)::

    ● Bash(python -m pytest -q)
      ⎿........................ Jump to bottom (ctrl+End) ↓

``Ctrl+End`` jumps back to the bottom and resumes following.

The rules are pure so they can be tested without a terminal; the session page
owns the widget and the scroll calls.
"""

from __future__ import annotations

from agt.tui.parts import declare_limit, limit, part

__all__ = [
    "JUMP_PILL",
    "NEW_PILL",
    "follows",
    "new_content_pill",
    "pill_text",
]

#: What the pill says when the view is paused (``TERM-04``, verbatim).
JUMP_PILL = "Jump to bottom (ctrl+End) ↓"
#: The same pill with a count, which is agt's addition to the row.
NEW_PILL = "{count} new {noun} (ctrl+End) ↓"

#: How close to the bottom still counts as "at the bottom". Textual's scroll
#: offsets are floats and the last row is often a partial one, so an exact
#: comparison would report "paused" on a view that is visually at the end.
FOLLOW_SLACK = declare_limit("follow.slack", 1.0)


def follows(*, scroll_y: float, viewport_height: int, max_scroll_y: float) -> bool:
    """Whether the viewport sits at (or within a row of) the end of the content."""
    if max_scroll_y <= 0:
        # Everything fits: there is nowhere to be but the bottom.
        return True
    del viewport_height  # the offset and the maximum already account for it
    return scroll_y >= max_scroll_y - limit("follow.slack", FOLLOW_SLACK)


def new_content_pill(count: int) -> str:
    """``N new messages (ctrl+End) ↓``, singular when there is one."""
    if count <= 0:
        return JUMP_PILL
    noun = "message" if count == 1 else "messages"
    return NEW_PILL.format(count=count, noun=noun)


@part("follow.pill", "text")
def pill_text(*, paused: bool, new_count: int = 0) -> str:
    """The pill to draw, or ``""`` when the view is following."""
    if not paused:
        return ""
    return new_content_pill(new_count)
