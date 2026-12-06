"""The ``?`` shortcut panel (COMP-22).

Claude Code's ``?`` opens a panel of the keys that work, in two columns on a
real terminal and one column below 80 columns. The content comes from
:mod:`agt.tui.shortcuts`, which is a registry with a test behind it: every entry
names a binding or a slash command the app really has, so the panel cannot
advertise a key that does nothing.

The panel used to be OpenCode's two-line modal ("Use / to see all available
commands, / or press ? for shortcuts"), which told a user who had just pressed
``?`` to press ``?``. ``/help`` opens the same panel: one index of the keys, in
one place, so the two cannot disagree.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from agt.tui.shortcuts import NARROW_WIDTH, panel_rows, shortcut_lines
from agt.tui.theme import style

__all__ = ["HELP_BODY", "HelpDialog"]

#: The panel's body as plain lines, for callers that only want the text (the pty
#: harness, and the name this module has always exported). It is the registry's
#: own single-column form, so a line can never be in one and not the other.
HELP_BODY = shortcut_lines()


class HelpDialog(Screen):
    """The ``?`` shortcut panel."""

    BINDINGS: ClassVar[list] = [
        ("escape", "close", "Close"),
        ("enter", "close", "Close"),
        ("question_mark", "close", "Close"),
        ("q", "close", "Close"),
    ]

    DEFAULT_CSS = """
    HelpDialog { align: center middle; background: ansi_default 40%; }
    HelpDialog #help-box {
        width: auto;
        max-width: 100%;
        height: auto;
        background: ansi_default;
        border: none;
        padding: 0 1;
    }
    HelpDialog .help-row { height: 1; background: ansi_default; }
    /* The body is one row per shortcut (two columns halve the count, but the
       row count is still the registry's): a fixed height here would silently
       crop every line after the first, which is exactly the bug the pty found
       the first time this dialog was written. */
    HelpDialog #help-body { height: auto; max-height: 100%; background: ansi_default; }
    HelpDialog #help-gap { height: 1; }
    """

    def __init__(self, app_ref=None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agt_app = app_ref

    def compose(self) -> ComposeResult:
        with Vertical(id="help-box"):
            yield Static("", id="help-title", classes="help-row")
            yield Static(Text(""), id="help-gap")
            yield Static("", id="help-body", classes="help-row")
            yield Static(Text(""), id="help-gap2")
            yield Static("", id="help-foot", classes="help-row")

    def on_mount(self) -> None:
        self._paint()

    def on_resize(self) -> None:
        self._paint()

    def _width(self) -> int:
        """The width the panel is drawn at: the terminal's, capped to a panel.

        Two columns need the room; the cap keeps a 200-column terminal from
        spreading two short columns across the whole screen, which is harder to
        read than the panel is meant to be.
        """
        try:
            available = self.app.size.width
        except Exception:
            available = 0
        return min(available or NARROW_WIDTH, 96)

    def _paint(self) -> None:
        width = self._width()
        self._set("#help-title", self._title(width))
        self._set("#help-body", self._body(width))
        self._set("#help-foot", self._foot(width))
        try:
            self.query_one("#help-box", Vertical).styles.width = width + 2
        except Exception:
            pass

    def _title(self, width: int) -> Text:
        """``Shortcuts`` on the left, the way out on the right."""
        label = "esc to close"
        title = Text()
        title.append("Shortcuts", style=style("accent", bold=True))
        # The gap is what is left after both ends, minus two columns of slack:
        # the box's own padding and the column a scrolling container keeps for
        # its bar. One column short is the difference between `esc to close` and
        # `esc to`, which is what a 120-column terminal showed before this.
        title.append(" " * max(1, width - len("Shortcuts") - len(label) - 2))
        title.append(label, style=style("subtle"))
        return title

    def _body(self, width: int) -> Text:
        """The registry's rows, in one column below 80 and two above it."""
        rows, column = panel_rows(width)
        body = Text()
        for index, (left, right) in enumerate(rows):
            if index:
                body.append("\n")
            body.append(left, style=style("text"))
            if right:
                body.append(" " * max(1, column - len(left)))
                body.append(right, style=style("text"))
        return body

    def _foot(self, width: int) -> Text:
        """``ok enter`` centred, the convention every dialog footer uses."""
        label = "ok enter"
        left = max(0, (width - len(label)) // 2)
        foot = Text()
        foot.append(" " * left)
        foot.append("ok ", style=style("muted"))
        foot.append("enter", style=style("accent", bold=True))
        return foot

    def _set(self, widget_id: str, body: Text) -> None:
        try:
            self.query_one(widget_id, Static).update(body)
        except Exception:
            pass

    def action_close(self) -> None:
        self.dismiss()
