"""The app's footer rows: one status line and the version under it.

Every screen draws the same two rows at the bottom, so the working directory,
the context meter and the keys never move::

      /tmp/craft-rewrite                                 17.0K (8%)  ? for shortcuts

                                                                         2.4.3

Both rows are rendered by :class:`agt.tui.statusline.StatusLine`, which owns
the layout: the version is a row of its own in the reference, right-aligned
and otherwise alone, and it keeps that position here.
"""

from __future__ import annotations

from typing import Any

from textual.widget import Widget
from textual.widgets import Static

from agt.plugins.components import COMPONENTS
from agt.tui.parts import construct, report
from agt.tui.statusline import StatusLine, StatusState, second_row

__all__ = ["StatusBar"]


class StatusBar(Widget):
    """The footer: cwd and keys, with the version right-aligned beneath."""

    DEFAULT_CSS = """
    StatusBar {
        height: 2;
        padding: 0;
        background: ansi_default;
    }
    StatusBar #status-text { height: 1; background: ansi_default; }
    StatusBar #status-version { height: 1; background: ansi_default; }
    """

    def __init__(self, state: StatusState | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.model = state or StatusState()

    def compose(self):
        yield Static("", id="status-text")
        yield Static("", id="status-version")

    def on_mount(self) -> None:
        self.redraw()

    def on_resize(self) -> None:
        self.redraw()

    # ── updates ──────────────────────────────────────────────────────────────

    def set_state(self, **fields: Any) -> None:
        """Update any :class:`StatusState` field and redraw."""
        for name, value in fields.items():
            if hasattr(self.model, name):
                setattr(self.model, name, value)
        self.redraw()

    def update_status(self, connected: bool, summary: str = "") -> None:
        """The legacy two-argument update: connection state and a summary.

        *summary* is kept as the working directory when nothing else has set
        one, so a caller written against the old status bar still says
        something true.
        """
        self.model.state = "idle" if connected else "offline"
        if summary and not self.model.cwd:
            self.model.cwd = summary
        self.redraw()

    def redraw(self) -> None:
        """Re-render both rows at the width they have now.

        The second row is *reserved but blank* (``status.second_row``): the build number
        left the frame at the owner's request, and keeping the row means the composer, the
        transcript and the footer keep the sizes they had (a row appearing or
        disappearing on a rebind would move the prompt). A page that has
        something to put there can still say so — ``#status-version`` exists.
        """
        width = self.size.width or (self.app.size.width if self.is_attached else 80)
        line = construct("tui.status_line", StatusLine, self.model)
        try:
            row = line.render(width)
        except Exception as exc:
            if type(line) is StatusLine:
                raise
            report(COMPONENTS, "tui.status_line", exc)
            row = StatusLine(self.model).render(width)
        try:
            self.query_one("#status-text", Static).update(row)
        except Exception:  # not mounted yet, or tearing down
            return
        try:
            self.query_one("#status-version", Static).update(second_row(self.model, width))
        except Exception:
            return
