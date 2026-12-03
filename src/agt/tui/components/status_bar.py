"""The app's single status row: a thin Textual wrapper around :class:`StatusLine`.

Every screen draws the same one-row status line under its content, so the
runtime's state, the model, the context fill and anything that needs the user
are always in the same place. The row itself is rendered by
:class:`agt.tui.statusline.StatusLine`, which owns the segment priorities: a
narrow terminal drops segments instead of cutting them.
"""

from __future__ import annotations

from typing import Any

from textual.widget import Widget
from textual.widgets import Static

from agt.tui.statusline import StatusLine, StatusState

__all__ = ["StatusBar"]


class StatusBar(Widget):
    """Bottom status line: state, model, context, counts and the key hint."""

    DEFAULT_CSS = """
    StatusBar {
        height: 1;
        padding: 0;
        background: ansi_default;
    }
    StatusBar #status-text { height: 1; background: ansi_default; }
    """

    def __init__(self, state: StatusState | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.model = state or StatusState()

    def compose(self):
        yield Static("", id="status-text")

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
        """The legacy two-argument update: connection state and a summary."""
        self.model.state = "idle" if connected else "offline"
        if summary:
            self.model.detail = summary
        self.redraw()

    def redraw(self) -> None:
        """Re-render the row at the width it has now."""
        width = self.size.width or (self.app.size.width if self.is_attached else 80)
        try:
            self.query_one("#status-text", Static).update(StatusLine(self.model).render(width))
        except Exception:  # not mounted yet, or tearing down
            return
