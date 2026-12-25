"""The marquee that marks a running turn, in OpenCode's shape.

While the agent works, OpenCode draws an eight-cell meter above the footer's
bottom rule and slides a five-cell lit run through it, rightwards and wrapping:

    ⬝⬝⬝■■■■■ esc interrupt
    ■■■■■⬝⬝⬝ esc interrupt
    ⬝■■■■■⬝⬝ esc interrupt

It is a *marquee*, not a fill gauge: the number of lit cells stays constant and
the run's position advances. When the turn ends the meter disappears entirely —
there is no idle state, no placeholder row and no zeroed bar.

The row also carries two right-aligned facts, both from the runtime's usage
report: how many tokens the context holds (``15.9K (8%)``) and the key that
shows the shortcut hint (``? for shortcuts``).

Everything here is pure: :func:`meter_cells_at` and :func:`working_row` take a
frame number and a width and return text. The widget that drives them lives in
:mod:`agt.tui.components.status_bar`; nothing in this module needs a terminal.
"""

from __future__ import annotations

from rich.text import Text

from agt.tui.motion import still_marks
from agt.tui.parts import part, say
from agt.tui.theme import glyphs, style

__all__ = [
    "FRAME_INTERVAL",
    "LIT_CELLS",
    "METER_CELLS",
    "interrupt_label",
    "meter_cells_at",
    "usage_segment",
    "working_row",
]

#: Cells in the meter. OpenCode draws exactly eight.
METER_CELLS = 8

#: Lit cells in the travelling run. The run's length never changes.
LIT_CELLS = 5

#: Seconds between frames. The meter is slower than the braille spinner.
FRAME_INTERVAL = 0.12

#: What the meter is followed by while the root agent runs.
INTERRUPT_LABEL = "esc interrupt"

#: The shortcut hint Claude Code puts at the right edge of the working row.
COMMANDS_HINT = "? for shortcuts"


def _compact(count: int) -> str:
    """``15900`` -> ``15.9K``: OpenCode's upper-case token units, one decimal."""
    count = max(0, count)
    if count < 1_000:
        return str(count)
    for unit in ("K", "M", "B", "T"):
        divisor = 1_000 ** ("KMBT".index(unit) + 1)
        if count < divisor * 1_000 or unit == "T":
            tenths = (count * 10 + divisor // 2) // divisor
            whole, decimal = divmod(tenths, 10)
            if decimal == 0:
                return f"{whole}{unit}"
            return f"{whole}.{decimal}{unit}"
    return str(count)


@part("meter.cells", "text")
def meter_cells_at(frame: int, cells: int = METER_CELLS, lit: int = LIT_CELLS) -> str:
    """The meter at *frame*: a run of *lit* cells that moves right and wraps.

    Cell ``i`` is filled when ``(i - frame) % cells < lit``, so the run travels
    one cell per frame and reappears on the left after it leaves the right. A
    lit run of the full width therefore stays full, which is the honest
    degenerate case rather than a special one.

    Under reduced motion the run does not travel (A11Y-01): the meter is drawn
    at frame 0, so it is still a meter — lit cells in a track — but it no
    longer sweeps.
    """
    lit = max(0, min(lit, cells))
    if lit == 0:
        return glyphs().working_track * cells
    filled, empty = glyphs().working_fill, glyphs().working_track
    position = 0 if still_marks() else frame % cells
    return "".join(
        filled if (i - position) % cells < lit else empty for i in range(cells)
    )


@part("meter.usage", "text")
def usage_segment(tokens: int, window: int) -> str:
    """``15.9K (8%)`` — the context the working row reports, or ``""`` without a window."""
    if window <= 0:
            return _compact(tokens) if tokens > 0 else ""
    percent = min(100, round(tokens * 100 / window))
    return f"{_compact(tokens)} ({percent}%)"


def interrupt_label() -> str:
    """The words after the meter (``esc interrupt``)."""
    return say(INTERRUPT_LABEL, "meter")


@part("meter.row", "row")
def working_row(
    frame: int,
    width: int,
    *,
    tokens: int = 0,
    window: int = 0,
    hint: str = COMMANDS_HINT,
    label: str | None = None,
) -> Text:
    """The whole working row at *width*: meter, label, and the right-aligned facts.

    The left half is ``" <meter> <label>"`` — one leading space, exactly as
    OpenCode draws it. The right half is the usage segment followed by the
    palette hint. When the row is too narrow for both, the right half is
    dropped before the label is shortened, and the label is cut rather than
    allowed to push the meter off the row.
    """
    meter = meter_cells_at(frame)
    left = f" {meter} {label if label is not None else interrupt_label()}"
    right = "  ".join(part for part in (usage_segment(tokens, window), hint) if part)

    row = Text()
    if not right or len(left) + 1 + len(right) > width:
        # No room for the right half: the meter and its label win the row.
        row.append(left[:width], style=style("text"))
        return row

    row.append(left, style=style("text"))
    row.append(" " * (width - len(left) - len(right)), style=style("text"))
    row.append(right, style=style("subtle"))
    return row
