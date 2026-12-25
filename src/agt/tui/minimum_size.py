"""``Terminal too small``: the guard below the minimum usable size (TERM-11).

The TUI is a fixed frame - title row, transcript, composer, footer - and below
a certain size there is no honest way to draw it: the composer and the footer
would be cropped, and a permission prompt that cannot be read is worse than no
prompt at all. Claude Code's answer (and the design's, ``tui-design.md`` §M6) is
to stop laying the frame out and say so, while the session keeps running::

      Terminal too small: 36×9
      agt needs at least 40×10

      The session keeps running.
      ctrl+c twice to exit

The terminal is not resized and nothing is re-laid-out; the daemon is untouched,
so the conversation is current when the window grows back. Keys still reach the
app (Ctrl+C twice, Ctrl+D, Ctrl+Z), which is what the last line is for: the way
out is always available, even when the frame is not.

Every string here is a pure function of the size, so the guard is testable
without a terminal.
"""

from __future__ import annotations

from agt.tui.parts import declare_limit, limit, part

__all__ = [
    "MIN_COLUMNS",
    "MIN_ROWS",
    "TOO_SMALL_BODY",
    "TOO_SMALL_FOOTER",
    "is_too_small",
    "too_small_lines",
    "too_small_text",
]

#: The smallest terminal agt lays its frame out in. The design's mockup says
#: "at least 40×12"; agt's frame needs 40 columns and 10 rows (title 1,
#: transcript 1, composer 3, notice 1, footer 2, two rows of slack).
MIN_COLUMNS = declare_limit("minimum.columns", 40)
MIN_ROWS = declare_limit("minimum.rows", 10)

TOO_SMALL_BODY = "The session keeps running."
TOO_SMALL_FOOTER = "ctrl+c twice to exit"

#: The notice sits two columns in, like every other row of the frame.
INDENT = "  "


def is_too_small(width: int, height: int) -> bool:
    """Whether *width* × *height* is below the size the frame needs."""
    return width < limit("minimum.columns", MIN_COLUMNS) or height < limit("minimum.rows", MIN_ROWS)


def too_small_lines(width: int, height: int) -> list[str]:
    """The notice's rows for a terminal of *width* × *height*.

    Empty when the terminal is big enough, so a caller can use
    ``if lines := too_small_lines(w, h):`` rather than repeat the predicate.
    The numbers are the *live* size, not the minimum: ``Terminal too small:
    36×9`` tells the user how far off they are.
    """
    if not is_too_small(width, height):
        return []
    return [
        f"{INDENT}Terminal too small: {width}×{height}",
        f"{INDENT}agt needs at least {limit('minimum.columns', MIN_COLUMNS)}×{limit('minimum.rows', MIN_ROWS)}",
        "",
        f"{INDENT}{TOO_SMALL_BODY}",
        f"{INDENT}{TOO_SMALL_FOOTER}",
    ]


@part("minimum.notice", "text")
def too_small_text(width: int, height: int) -> str:
    """The whole notice as one string (the rows joined with newlines)."""
    return "\n".join(too_small_lines(width, height))
