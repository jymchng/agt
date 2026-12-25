"""Which rows of the ``/`` menu are on screen, and how many are not.

The picker lists ninety-odd commands and a terminal shows about eight, so the
composer needs a *window* over the candidate list. Two things go wrong without
one, and both were live bugs found in tmux (COMP-12):

* the highlight moves through rows that are not drawn — press ↓ four times past
  the fold and the selection is invisible, so Enter runs a command nobody saw;
* nothing says the list continues, so the eight page jumps look like the whole
  menu when eighty-two commands are below them.

Claude Code announces the overhang with a trailing row that counts it::

    ↓ 107 more

(``cc-parity/captures/tui/05-slash-suggestions.txt``, and ``↓ 117 more`` at
60×20). agt does the same, and adds the mirror row when the window has scrolled
past the top — the reference capture only shows the list at its head, so the
upper count is unavoidable if the highlight is to follow the selection upward at
all.

The rule is here rather than in the widget because it is arithmetic, not
drawing: :func:`window_rows` is testable without a terminal, and the composer is
left with painting what it returns.
"""

from __future__ import annotations

from dataclasses import dataclass

from agt.tui.parts import declare_limit, limit

__all__ = ["MENU_VISIBLE_ROWS", "MenuWindow", "more_rows", "window_rows"]

#: How many *candidate* rows the menu shows at once. With up to two indicator
#: rows around them this is ten lines — the ``#composer-menu`` ``max-height`` —
#: which still leaves the transcript, the prompt and the footer on screen at 24
#: lines.
MENU_VISIBLE_ROWS = declare_limit("menu.rows", 8)


@dataclass(frozen=True)
class MenuWindow:
    """The slice of a candidate list that is on screen, and what is hidden.

    ``first``/``last`` are a half-open range of candidate indices, so
    ``rows[window.first : window.last]`` is exactly what to draw.
    """

    first: int
    last: int
    above: int
    below: int

    @property
    def empty(self) -> bool:
        """Whether there is nothing to draw."""
        return self.last <= self.first


def window_rows(total: int, selected: int, visible: int | None = None) -> MenuWindow:
    """The window over *total* candidates that keeps *selected* on screen.

    The list scrolls only as far as it must: at the head it pins to the top (so
    row 0 is the first thing read, as in the reference capture), and it starts
    moving one row at a time once the selection passes the last visible slot.
    Centring the selection would move the list on every keystroke, which makes
    the row a user just read jump away.

    A selection outside the list is clamped rather than raising: the caller is a
    key handler, and a stale index must not turn a keystroke into a traceback.
    """
    total = max(0, int(total))
    visible = max(1, limit("menu.rows", MENU_VISIBLE_ROWS) if visible is None else int(visible))
    if total <= 0:
        return MenuWindow(0, 0, 0, 0)
    selected = min(max(0, int(selected)), total - 1)
    first = 0 if selected < visible else selected - visible + 1
    # Never scroll past the end: a short list stays pinned to the head.
    first = min(first, max(0, total - visible))
    last = min(total, first + visible)
    return MenuWindow(first, last, first, total - last)


def more_rows(above: int, below: int) -> list[str]:
    """The indicator labels for a window, upper first (``[]`` when it all fits).

    Singular reads ``↓ 1 more`` — the reference's plural is the only form a
    capture shows, and a count of one is the same sentence with the article the
    number already supplies.
    """
    labels: list[str] = []
    if above > 0:
        labels.append(f"↑ {above} more")
    if below > 0:
        labels.append(f"↓ {below} more")
    return labels
