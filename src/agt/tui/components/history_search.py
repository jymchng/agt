"""Ctrl+R history search: reverse incremental search over sent prompts.

Claude Code's ``Ctrl+R`` filters the prompts already used in the session and
puts the chosen one back in the composer. This screen is deliberately small —
an input line, the matches and a hint row — because it is a key-driven overlay,
not a page.
"""

from __future__ import annotations

from typing import ClassVar

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Input, Static

from agt.tui.components.dialog_keys import DialogKeys


class HistorySearch(DialogKeys, ModalScreen):
    """Filter the prompt history and hand the chosen prompt back."""

    component_name = "tui.history_search"

    BINDINGS: ClassVar[list] = [
        Binding("escape", "dismiss_search", "Cancel"),
        Binding("enter", "choose", "Use prompt"),
        Binding("up", "previous", "Previous", show=False),
        Binding("down", "next", "Next", show=False),
    ]

    DEFAULT_CSS = """
    HistorySearch { align: center middle; background: ansi_default 60%; }
    HistorySearch #history-box {
        width: 80%;
        max-width: 100;
        height: auto;
        max-height: 60%;
        border: round $accent;
        background: ansi_default;
        padding: 0 1;
    }
    HistorySearch #history-input { height: 1; border: none; background: ansi_default; }
    HistorySearch #history-rows { height: auto; max-height: 18; }
    HistorySearch #history-hint { height: 1; color: $text-muted; }
    """

    def __init__(self, composer, history: list[str]) -> None:
        super().__init__()
        self.composer = composer
        # Newest first: the prompt just used is the most likely repeat.
        self.history = list(reversed(history))
        self.matches: list[str] = list(self.history)
        self.index = 0

    def compose(self) -> ComposeResult:
        with Vertical(id="history-box"):
            yield Input(placeholder="search history", id="history-input")
            yield Static("", id="history-rows", markup=False)
            yield Static("enter use · esc cancel · ↑/↓ move", id="history-hint")

    def on_mount(self) -> None:
        # The first paint happens *after* mounting, never inside ``compose``:
        # querying ``#history-rows`` from ``compose`` raises ``NoMatches`` and
        # the overlay dies on the key that opened it. Drawing from mount is also
        # the Textual contract — compose builds the tree, mount uses it.
        self._render_rows()
        self.query_one("#history-input", Input).focus()

    def on_input_changed(self, event: Input.Changed) -> None:
        needle = event.value.strip().lower()
        self.matches = [
            prompt for prompt in self.history if needle in prompt.lower()
        ] if needle else list(self.history)
        self.index = 0
        self._render_rows()

    def _render_rows(self) -> None:
        rows = self.query_one("#history-rows", Static)
        if not self.matches:
            rows.update("  (no matching prompts)")
            return
        lines = []
        for position, prompt in enumerate(self.matches[:12]):
            marker = "❯" if position == self.index else " "
            first = prompt.splitlines()[0]
            lines.append(f"{marker} {first[:100]}")
        rows.update("\n".join(lines))

    def action_previous(self) -> None:
        if self.matches:
            self.index = (self.index - 1) % len(self.matches)
            self._render_rows()

    def action_next(self) -> None:
        if self.matches:
            self.index = (self.index + 1) % len(self.matches)
            self._render_rows()

    def on_input_submitted(self, _event: Input.Submitted) -> None:
        self.action_choose()

    def action_choose(self) -> None:
        chosen = self.selected_prompt()
        if chosen is not None:
            self.composer.set_text(chosen)
        self.dismiss(True)

    def selected_prompt(self) -> str | None:
        """The highlighted prompt, or ``None`` when nothing matches.

        Split out from :meth:`action_choose` so the selection logic can be
        tested without a running Textual app (``dismiss`` needs one).
        """
        if not self.matches:
            return None
        index = min(max(self.index, 0), len(self.matches) - 1)
        return self.matches[index]

    def action_dismiss_search(self) -> None:
        self.dismiss(False)
