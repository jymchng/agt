"""The ``/goal`` status dialog (CMD-27), as a Textual screen.

The rows come from :mod:`agt.tui.goal_prompt`; this module only puts them on
a screen. It reads nothing itself: the command page fetched the goal and its
stats from the daemon and passes them in, so the dialog cannot hold a second
opinion about the session's goal.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Static

from agt.tui.components.dialog_keys import DialogKeys
from agt.tui.goal_prompt import goal_lines
from agt.tui.parts import say
from agt.tui.theme import style

__all__ = ["GoalDialog"]


class GoalDialog(DialogKeys, ModalScreen):
    """``Goal``, its summary, state and condition, and the way out."""

    component_name = "tui.goal_dialog"

    BINDINGS: ClassVar[list] = [
        Binding("escape", "close", "Close"),
        Binding("q", "close", "Close", show=False),
        Binding("enter", "close", "Close", show=False),
    ]

    DEFAULT_CSS = """
    GoalDialog { align: center middle; background: ansi_default 40%; }
    GoalDialog #goal-box {
        width: 72;
        max-width: 100%;
        height: auto;
        max-height: 100%;
        background: ansi_default;
        border: none;
        padding: 0 2;
    }
    GoalDialog #goal-text { height: auto; background: ansi_default; }
    """

    def __init__(
        self, goal: dict, stats: dict | None = None, reason: str = "", **kwargs
    ) -> None:
        super().__init__(**kwargs)
        self.goal = dict(goal or {})
        self.stats = dict(stats or {})
        self.reason = str(reason or "")

    def compose(self) -> ComposeResult:
        with Vertical(id="goal-box"):
            yield Static(self.render_text(), id="goal-text")

    def render_text(self) -> Text:
        text = Text()
        for index, (line, token) in enumerate(
            goal_lines(self.goal, self.stats, self.reason)
        ):
            if index:
                text.append("\n")
            text.append(say(line, "dialog"), style=style(token, bold=index == 0))
        return text

    def action_close(self) -> None:
        self.dismiss(None)
