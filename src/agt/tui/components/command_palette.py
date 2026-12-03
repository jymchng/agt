"""Command palette: fuzzy-filterable navigation and commands (PRD 14.3).

A centred overlay, sized to a column of its own and framed in the accent::

     ─ ╭──────────────────────────────────────────────────────────────╮
       │ ── commands ──────────────────────────────────────────────── │
       │  ❯ set                                                     │
       │ ── suggested ─────────────────────────────────────────────── │
       │ ▌ settings         Go to Settings                           │
       │   sessions         Go to Sessions                           │
       │                                             1 of 1 · ↑↓ ⏎    │
       ╰──────────────────────────────────────────────────────────────╯

The rule above the list names the section; the row under the list counts the
matches and names the keys. The selected row is marked by an accent bar and an
accent background, so the eye lands on what ``⏎`` will run.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Input, OptionList, Static

from agt.tui.theme import glyphs, style
from agt.tui.widgets import rule_text

__all__ = ["CommandPalette"]


class CommandPalette(Screen):
    """Modal palette listing navigation targets and slash commands."""

    BINDINGS: ClassVar[list] = [("escape", "close", "Close")]

    COMMANDS: ClassVar[list[tuple[str, str]]] = [
        ("home", "Go to Home"),
        ("sessions", "Go to Sessions"),
        ("agents", "Go to Agents"),
        ("tasks", "Go to Tasks"),
        ("workspace", "Go to Workspace"),
        ("approvals", "Go to Approvals"),
        ("activity", "Go to Activity"),
        ("settings", "Go to Settings"),
        ("/help", "Show help"),
    ]

    DEFAULT_CSS = """
    CommandPalette { align: center middle; background: ansi_default 40%; }
    CommandPalette #palette-box {
        width: 64;
        height: auto;
        max-height: 18;
        background: ansi_default;
        border: round $accent;
        padding: 0 1;
    }
    CommandPalette #palette-rule { height: 1; background: ansi_default; }
    CommandPalette #palette-input {
        height: 1;
        border: none;
        background: ansi_default;
        padding: 0 1;
    }
    CommandPalette #palette-input:focus { background: ansi_default; }
    CommandPalette #palette-list {
        height: auto;
        max-height: 10;
        background: ansi_default;
        border: none;
        padding: 0;
        scrollbar-size-vertical: 1;
    }
    CommandPalette OptionList > .option-list--option-highlighted {
        text-style: reverse;
        color: $accent;
        text-style: bold;
    }
    CommandPalette #palette-foot { height: 1; background: ansi_default; }
    """

    def __init__(self, app_ref, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agt_app = app_ref

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self):
        with Vertical(id="palette-box"):
            yield Static("", id="palette-rule")
            yield Input(placeholder="type a command or page…", id="palette-input")
            yield OptionList(*[label for _command, label in self.COMMANDS], id="palette-list")
            yield Static("", id="palette-foot")

    def on_mount(self) -> None:
        self.query_one("#palette-input", Input).focus()
        self._redraw_chrome()

    def on_resize(self) -> None:
        self._redraw_chrome()

    def _redraw_chrome(self) -> None:
        """The rule above the list and the count-and-keys row beneath it."""
        try:
            rule_widget = self.query_one("#palette-rule", Static)
            width = rule_widget.size.width or 60
            rule_widget.update(rule_text(width, title="commands"))
        except Exception:
            pass
        try:
            option_list = self.query_one("#palette-list", OptionList)
            shown = option_list.option_count
        except Exception:
            shown = len(self.COMMANDS)
        self._update_foot(shown, len(self.COMMANDS))

    def _update_foot(self, shown: int, total: int) -> None:
        g = glyphs()
        line = Text(" ")
        line.append(f"{shown} of {total}", style=style("muted"))
        line.append(f" {g.sep} ", style=style("subtle"))
        line.append("↑↓ ⏎", style=style("muted"))
        try:
            self.query_one("#palette-foot", Static).update(line)
        except Exception:
            pass

    # ── filtering ────────────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        option_list = self.query_one("#palette-list", OptionList)
        query = event.value.strip().lower()
        option_list.clear_options()
        for command, label in self.COMMANDS:
            if not query or query in command.lower() or query in label.lower():
                option_list.add_option(label)
        option_list.highlighted = 0
        self._update_foot(option_list.option_count, len(self.COMMANDS))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        self._execute_highlighted()

    def on_option_list_option_selected(self, event) -> None:
        self._execute(event.option.prompt)

    # ── execution ────────────────────────────────────────────────────────────

    def _execute_highlighted(self) -> None:
        try:
            option_list = self.query_one("#palette-list", OptionList)
        except Exception:
            return
        index = option_list.highlighted or 0
        try:
            option = option_list.get_option_at_index(index)
        except Exception:
            return
        self._execute(option.prompt)

    def _execute(self, label: str) -> None:
        wanted = str(label)
        for command, command_label in self.COMMANDS:
            if command_label == wanted:
                if command.startswith("/"):
                    self.agt_app.run_worker(
                        self.agt_app.run_slash_command(command), exclusive=False
                    )
                else:
                    self.agt_app.run_worker(
                        self.agt_app.navigator.navigate(command), exclusive=False
                    )
                break
        self.dismiss()

    def action_close(self) -> None:
        self.dismiss()
