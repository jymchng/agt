"""The help modal, matching OpenCode's literally.

OpenCode's ``/help`` does not list keys. It shows a two-line modal that points at
the command palette, because the palette is the real index of everything the app
can do::

    Help                                         esc/enter

    Press ctrl+p to see all available actions and commands
    in any context.

                                                 ok enter

Parity means reproducing that, not improving on it: the earlier full help page
duplicated the palette and drifted from it. Anything a user needs to *find* is in
the palette, and the modal's only job is to say so.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from agt.tui.theme import style

__all__ = ["HELP_BODY", "HelpDialog"]

#: The modal's body, wrapped the way OpenCode wraps it (two lines at ~52 cols).
HELP_BODY = (
    "Press ctrl+p to see all available actions and commands",
    "in any context.",
)


class HelpDialog(Screen):
    """The ``/help`` modal: where to find everything, in two lines."""

    BINDINGS: ClassVar[list] = [
        ("escape", "close", "Close"),
        ("enter", "close", "Close"),
        ("question_mark", "close", "Close"),
    ]

    DEFAULT_CSS = """
    HelpDialog { align: center middle; background: ansi_default 40%; }
    HelpDialog #help-box {
        width: 56;
        height: auto;
        background: ansi_default;
        border: none;
        padding: 0 1;
    }
    HelpDialog .help-row { height: 1; background: ansi_default; }
    /* The body is two lines: a one-row Static would crop the second. */
    HelpDialog #help-body { height: 2; }
    """

    def __init__(self, app_ref=None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agt_app = app_ref

    def compose(self) -> ComposeResult:
        with Vertical(id="help-box"):
            yield Static("", id="help-title", classes="help-row")
            yield Static(Text(""), id="help-gap", classes="help-row")
            yield Static(self._body(), id="help-body", classes="help-row")
            yield Static(Text(""), id="help-gap2", classes="help-row")
            yield Static("", id="help-foot", classes="help-row")

    def on_mount(self) -> None:
        self._paint()

    def on_resize(self) -> None:
        self._paint()

    def _width(self) -> int:
        try:
            return self.query_one("#help-box", Vertical).size.width or 54
        except Exception:
            return 54

    def _paint(self) -> None:
        width = self._width()
        title = Text()
        title.append("Help", style=style("accent", bold=True))
        title.append(" " * max(1, width - 4 - len("esc/enter")))
        title.append("esc/enter", style=style("subtle"))
        self._set("#help-title", title)
        self._set("#help-foot", self._foot(width))

    def _body(self) -> Text:
        body = Text()
        for index, line in enumerate(HELP_BODY):
            if index:
                body.append("\n")
            body.append(line, style=style("text"))
        return body

    def _foot(self, width: int) -> Text:
        """``ok enter`` centred, the convention every OpenCode dialog footer uses."""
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
