"""The footer row, in the OpenCode shape: a working directory and a few keys.

One row at the bottom of every screen, with the frame's facts at the left and
the keys at the right::

      /tmp/craft-rewrite                                17.6K (9%)  ctrl+p commands

While a turn runs the *left* segment is swapped for the working meter — it is
not a row of its own, so nothing the user was reading moves::

      ⬝⬝⬝■■■■■ esc interrupt                            15.9K (8%)  ctrl+p commands

Both forms come from :mod:`agt.tui.components.working_meter`, so the marquee's
frame count, its cell run and the usage segment have exactly one definition.

Below that row sits the version, alone and right-aligned, exactly as the
reference draws it. Nothing else goes here: the reference footer is a working
directory, a context meter and the keys, and adding to it would push the
transcript up for information the pages already show.

Every colour is a theme token and every character a theme glyph.
"""

from __future__ import annotations

from dataclasses import dataclass

from rich.cells import cell_len
from rich.text import Text

from agt.tui.components.working_meter import usage_segment, working_row
from agt.tui.formatters import context_percent, middle_truncate
from agt.tui.theme import style

__all__ = ["StatusLine", "StatusState", "status_sentence"]

#: The states that swap the footer's left segment for the working meter.
_RUNNING = frozenset({"working", "thinking", "recovering"})


@dataclass
class StatusState:
    """What the footer draws: fed by the app from the runtime and the store."""

    #: ``idle``, ``working``, ``thinking``, ``recovering``, ``waiting``,
    #: ``error``, ``offline``, ``connecting``.
    state: str = "connecting"
    #: A short word for *what* is running (``read_file``), unused by the footer.
    detail: str = ""
    model: str = ""
    context_tokens: int = 0
    context_window: int = 0
    #: The directory the session works in; the footer's left-hand fact.
    cwd: str = ""
    version: str = ""
    #: The keys advertised at the right edge.
    hint: str = "ctrl+p commands"
    #: The working meter's frame; the app advances it while work runs.
    frame: int = 0
    animated: bool = True
    screen_reader: bool = False
    #: A transient notice, drawn above this row by the app (never here).
    notice: str = ""


class StatusLine:
    """The footer row and the version row, laid out at the width they are given."""

    def __init__(self, state: StatusState | None = None) -> None:
        self.state = state or StatusState()

    def running(self) -> bool:
        """Whether the footer swaps the working directory for the working meter."""
        return self.state.state.casefold() in _RUNNING

    def render(self, cols: int) -> Text:
        """The footer at *cols*, never wider: either the working or the idle form."""
        cols = max(1, cols)
        if self.state.screen_reader:
            return Text(status_sentence(self.state), style=style("muted"), no_wrap=True)
        if self.running():
            # One column of gutter, as the composer's heavy bar has.
            row = working_row(
                self.state.frame,
                cols - 1,
                tokens=self.state.context_tokens,
                window=self.state.context_window,
                hint=self.state.hint,
                label="esc interrupt" if self.state.animated else "",
            )
            return Text(" ") + row
        return self._idle_row(cols)

    def _idle_row(self, cols: int) -> Text:
        """``  <cwd>`` at the left, ``<usage>  <hint>`` at the right.

        Two columns of margin, matching the working row's: one for the
        composer's gutter and one for its inset. The right half is what the
        working row would report, so the two forms cannot disagree about how
        many tokens are in the context.
        """
        right = "  ".join(
            part
            for part in (
                usage_segment(self.state.context_tokens, self.state.context_window),
                self.state.hint,
            )
            if part
        )
        room = cols - 3 - cell_len(right) - 1
        if room <= 0:
            return Text(middle_truncate(right, max(1, cols - 1)), style=style("subtle"))
        left = middle_truncate(self.state.cwd or "", room)
        line = Text()
        line.append("  ")
        line.append(left, style=style("muted"))
        line.append(" " * max(2, cols - 2 - cell_len(left) - cell_len(right)))
        line.append(right, style=style("subtle"))
        return line

    def render_version(self, cols: int) -> Text:
        """The version, alone and right-aligned: the last row of the frame."""
        version = self.state.version
        if not version:
            return Text("")
        pad = max(0, cols - 1 - cell_len(version))
        return Text(" " * pad + version, style=style("subtle"), no_wrap=True, overflow="crop")


def status_sentence(state: StatusState) -> str:
    """The footer as a screen reader hears it: ``Idle. gpt-6-luna. Context 8 percent.``"""
    words = ["Working" if state.state.casefold() in _RUNNING else "Idle"]
    if state.model:
        words.append(state.model)
    percent = context_percent(state.context_tokens, state.context_window)
    if percent is not None:
        words.append(f"Context {percent} percent")
    if state.hint:
        words.append(state.hint)
    return ". ".join(words) + "."
