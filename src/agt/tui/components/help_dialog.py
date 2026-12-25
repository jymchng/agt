"""The ``?`` / ``/help`` surface: Claude Code's tabbed help dialog (CMD-01).

Claude Code opens one dialog with three tabs::

    Help General Commands Custom commands

    Claude understands your codebase, makes edits with your permission, and
    runs commands - right from your terminal.

    Shortcuts
    ! for shell mode        esc esc to clear input      ctrl+shift+_ to undo
    ...

    For more help: https://code.claude.com/docs/en/overview

    <left/right> to switch - Esc to close

``General`` is the key list from :mod:`agt.tui.shortcuts`, ``Commands`` is every
slash command as a two-line entry (name, then description) with a ``down N
more`` marker when the list does not fit, and ``Custom commands`` lists the
project's own command templates. Left/Right switch tabs, Up/Down scroll the
command list, Esc closes.

The panel used to be OpenCode's two-line modal ("Use / to see all available
commands, / or press ? for shortcuts"), which told a user who had just pressed
``?`` to press ``?``, and had no tab row at all.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from agt.plugins import registry
from agt.tui.commands import suggestions
from agt.tui.components.dialog_keys import DialogKeys
from agt.tui.parts import Section, as_rows, report, say, sections
from agt.tui.shortcuts import NARROW_WIDTH, panel_rows, shortcut_lines
from agt.tui.templates import load_templates
from agt.tui.theme import glyphs, style

__all__ = ["HELP_BODY", "HelpDialog"]

#: The panel's body as plain lines, for callers that only want the text (the pty
#: harness, and the name this module has always exported). It is the registry's
#: own single-column form, so a line can never be in one and not the other.
HELP_BODY = shortcut_lines()

#: The three tabs, in Claude Code's order.
TABS: tuple[str, ...] = ("General", "Commands", "Custom commands")

#: Where the general tab points for more help. Claude Code names its docs; agt
#: names its own project page rather than borrowing Claude's URL.
MORE_HELP = "For more help: https://github.com/agt/agt"

#: The intro line under the tab row, adapted from Claude Code's (product name
#: only): it says what the surface in front of the user can do.
INTRO = (
    "agt understands your codebase, makes edits with your permission, "
    "and runs commands - right from your terminal."
)


class HelpDialog(DialogKeys, Screen):
    """The tabbed help panel behind ``?`` and ``/help``."""

    component_name = "tui.help_dialog"

    BINDINGS: ClassVar[list] = [
        ("escape", "close", "Close"),
        ("q", "close", "Close"),
        ("question_mark", "close", "Close"),
        ("left", "tab(-1)", "Previous tab"),
        ("right", "tab(1)", "Next tab"),
        ("up", "scroll(-1)", "Up"),
        ("down", "scroll(1)", "Down"),
        ("pageup", "scroll(-5)", "Page up"),
        ("pagedown", "scroll(5)", "Page down"),
    ]

    DEFAULT_CSS = """
    HelpDialog { align: center middle; background: ansi_default 40%; }
    HelpDialog #help-box {
        width: auto;
        max-width: 100%;
        height: auto;
        max-height: 100%;
        background: ansi_default;
        border: none;
        padding: 0 1;
    }
    HelpDialog .help-row { height: 1; background: ansi_default; }
    HelpDialog #help-body { height: auto; max-height: 100%; background: ansi_default; }
    HelpDialog #help-gap { height: 1; }
    """

    def __init__(self, app_ref=None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agt_app = app_ref
        self._tab = 0
        #: First command entry drawn on the Commands tab (each entry is 2 rows).
        self._offset = 0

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

    # ── geometry ─────────────────────────────────────────────────────────────

    def _width(self) -> int:
        """The width the panel is drawn at: the terminal's, capped to a panel."""
        try:
            available = self.app.size.width
        except Exception:
            available = 0
        return min(available or NARROW_WIDTH, 96)

    def _height(self) -> int:
        try:
            return max(8, self.app.size.height)
        except Exception:
            return 24

    def _commands(self) -> list[tuple[str, str]]:
        """Every slash command as ``(name, description)``, sorted by name.

        The same registry the ``/`` menu reads (CMD-53), so the help tab cannot
        list a command the menu does not have or miss one it does.
        """
        rows = [(s.syntax, s.description) for s in suggestions("")]
        return sorted(rows, key=lambda row: row[0].casefold())

    def _entry_rows(self) -> int:
        """How many command entries fit: two rows each, after the chrome."""
        # Tab row, blank, intro-less body start, "N more" row, blank, more-help,
        # foot: the list is the only part that grows.
        return max(1, (self._height() - 8) // 2)

    # ── painting ────────────────────────────────────────────────────────────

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
        """``Help General Commands Custom commands`` with the active one lit."""
        del width
        title = Text()
        title.append("Help", style=style("text"))
        for name in self._tabs():
            title.append(" ")
            if name == self._tab_name():
                title.append(name, style=style("accent", bold=True))
            else:
                title.append(name, style=style("muted"))
        return title

    def _body(self, width: int) -> Text:
        name = self._tab_name()
        section = dict(sections(HELP_TABS)).get(name)
        own = _OWN_TABS.get(name)
        if section is not None and section is not own:
            try:
                return Text("\n").join(as_rows(section.render(self, width), width))
            except Exception as exc:
                report(HELP_TABS, name, exc)
        return own.render(self, width) if own is not None else Text("")

    def _tabs(self) -> list[str]:
        return [name for name, _section in sections(HELP_TABS)] or [TABS[0]]

    def _tab_name(self) -> str:
        names = self._tabs()
        return names[self._tab % len(names)]

    def _general_body(self, width: int) -> Text:
        """The intro, the shortcut columns and the more-help line."""
        body = Text()
        body.append("\n")
        for line in _wrap(say(INTRO, "dialog"), max(20, width - 4)):
            body.append("  ")
            body.append(line, style=style("text"))
            body.append("\n")
        body.append("\n")
        body.append("  Shortcuts", style=style("text", bold=True))
        body.append("\n")
        rows, column = panel_rows(width)
        for left, right in rows:
            body.append("  ")
            body.append(left, style=style("text"))
            if right:
                body.append(" " * max(1, column - len(left)))
                body.append(right, style=style("text"))
            body.append("\n")
        body.append("\n")
        body.append("  ")
        body.append(MORE_HELP, style=style("subtle"))
        return body

    def _commands_body(self, width: int) -> Text:
        """Two-line entries: ``/name`` then its description, with a more row."""
        entries = self._commands()
        visible = self._entry_rows()
        # A list that has scrolled past its end after a resize must still show
        # rows, so the offset is clamped here rather than only when a key moves.
        max_offset = max(0, len(entries) - visible)
        self._offset = min(self._offset, max_offset)
        window = entries[self._offset : self._offset + visible]

        body = Text()
        body.append("\n")
        for name, description in window:
            body.append("  ")
            body.append(name, style=style("text", bold=True))
            body.append("\n")
            for line in _wrap(description, max(20, width - 8)):
                body.append("    ")
                body.append(line, style=style("muted"))
                body.append("\n")
        hidden_below = len(entries) - (self._offset + len(window))
        if hidden_below > 0:
            body.append("  ")
            body.append(f"{glyphs().down} {hidden_below} more", style=style("subtle"))
            body.append("\n")
        elif self._offset > 0:
            body.append("  ")
            body.append(f"{glyphs().up} {self._offset} more", style=style("subtle"))
            body.append("\n")
        body.append("\n")
        body.append("  ")
        body.append(MORE_HELP, style=style("subtle"))
        return body

    def _custom_body(self, width: int) -> Text:
        """The project's own command templates, as ``/name`` + description."""
        del width
        # The session's workspace when the page knows it, else the directory the
        # TUI was launched from: a relative `.agt/commands` is only read with a
        # workspace, and a help tab that never showed the project's own
        # commands would be worse than no tab.
        workspace = ""
        screen = getattr(self.agt_app, "screen", None) if self.agt_app else None
        workspace = str(getattr(screen, "_workspace_path", "") or "")
        try:
            found = load_templates(workspace or str(Path.cwd()))
            templates = [found.templates[name] for name in found.names()]
        except Exception:  # a broken directory must not take the dialog down
            templates = []
        body = Text()
        body.append("\n")
        if not templates:
            body.append("  No custom commands in this project.", style=style("muted"))
            body.append("\n")
            body.append("  ")
            body.append(
                "Add one as .agt/commands/<name>.md to run it as /<name>.",
                style=style("subtle"),
            )
            return body
        for template in templates:
            body.append("  ")
            body.append(template.syntax, style=style("text", bold=True))
            body.append("\n")
            body.append("    ")
            body.append(template.detail(), style=style("muted"))
            body.append("\n")
        return body

    def _foot(self, width: int) -> Text:
        """The key hints, in Claude Code's order, centred."""
        g = glyphs()
        if self._tab_name() == "Commands":
            label = f"{g.down} to navigate {g.sep} {g.left}/{g.right} to switch {g.sep} Esc to close"
        else:
            label = f"{g.left}/{g.right} to switch {g.sep} Esc to close"
        left = max(0, (width - len(label)) // 2)
        foot = Text()
        foot.append(" " * left)
        foot.append(label, style=style("subtle"))
        return foot

    def _set(self, widget_id: str, body: Text) -> None:
        try:
            self.query_one(widget_id, Static).update(body)
        except Exception:
            pass

    # ── keys ────────────────────────────────────────────────────────────────

    def action_tab(self, delta: int) -> None:
        self._tab = (self._tab + delta) % len(self._tabs())
        if self._tab_name() == "Commands":
            self._offset = 0
        self._paint()

    def action_scroll(self, delta: int) -> None:
        if self._tab_name() != "Commands":
            return
        entries = self._commands()
        max_offset = max(0, len(entries) - self._entry_rows())
        self._offset = min(max(0, self._offset + delta), max_offset)
        self._paint()

    def action_close(self) -> None:
        self.dismiss()


_OWN_TABS: dict[str, Section] = {
    "General": Section(0, HelpDialog._general_body),
    "Commands": Section(10, HelpDialog._commands_body),
    "Custom commands": Section(20, HelpDialog._custom_body),
}
HELP_TABS = registry(
    "tui.help.tabs", _OWN_TABS, "Tab of the help dialog → Section(order, fn(dialog, width) -> rows)."
)


def _wrap(text: str, width: int) -> list[str]:
    """Greedy word wrap to *width* cells, preserving nothing but the words."""
    words = str(text).split()
    if not words:
        return [""]
    lines: list[str] = []
    line = words[0]
    for word in words[1:]:
        if len(line) + 1 + len(word) > width:
            lines.append(line)
            line = word
        else:
            line = f"{line} {word}"
    lines.append(line)
    return lines
