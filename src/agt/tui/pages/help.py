"""Help page: the keys and commands, readable and complete (PRD 14.15).

The composer's ``/help`` used to answer with one notice line, which is where a
reference goes to be unreadable: thirteen commands and twenty keys wrapped
across two rows of a 24-row terminal, then vanished after a few seconds. A
reference the user has to squint at, and cannot scroll back to, is not a
reference.

The page is static content, generated from the same tables the rest of the TUI
obeys — :data:`agt.tui.theme.BINDINGS`-style key lists here, and
:mod:`agt.tui.commands` for the command namespace — so it cannot drift from
what actually works::

    ── help ───────────────────────────────────────────────────── esc back ──
     ── pages ─────────────────────────────────────────────────────────────
      f2  home          f3  sessions      f4  agents
      f5  tasks         f6  workspace     f7  approvals
      f8  activity      f9  settings      f10 theme
     ── composer ──────────────────────────────────────────────────────────
      enter          send the prompt
      ctrl+enter     insert a newline
      up / down      move through the slash menu
      tab            complete the highlighted command
      escape         close the menu
     ── commands ──────────────────────────────────────────────────────────
      /home  /sessions  /agents  /tasks  /workspace  /approvals
      /activity  /settings  /help  /theme  /refresh  /back  /new

Every row is composed from the live tables, so adding a command in
:mod:`agt.tui.commands` is enough to make it appear here.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import VerticalScroll
from textual.widgets import Static

from agt.tui.commands import ACTIONS, NAVIGATION
from agt.tui.pages.base import PageBase, rule
from agt.tui.theme import style
from agt.tui.widgets import kv_rows

__all__ = ["HelpPage"]

#: The page keys, in the order the F-row reads on screen.
PAGE_KEYS: list[tuple[str, str]] = [
    ("f2", "home"),
    ("f3", "sessions"),
    ("f4", "agents"),
    ("f5", "tasks"),
    ("f6", "workspace"),
    ("f7", "approvals"),
    ("f8", "activity"),
    ("f9", "settings"),
    ("f10", "theme"),
]

#: Composer keys: the binding, then what it does.
COMPOSER_KEYS: list[tuple[str, str]] = [
    ("enter", "send the prompt"),
    ("ctrl+enter", "insert a newline"),
    ("ctrl+s", "send the prompt (alternate)"),
    ("ctrl+up / ctrl+down", "walk the input history"),
    ("up / down", "move through the slash menu"),
    ("tab", "complete the highlighted command"),
    ("escape", "close the slash menu"),
    ("ctrl+p", "command palette"),
    ("@name text", "address an agent in this session"),
]

_SECTIONS = ("pages", "composer", "commands")


def _names_without_aliases() -> list[str]:
    """The canonical command names, one per page, plus the app actions.

    :data:`agt.tui.commands.NAVIGATION` carries aliases (``/session`` for
    ``/sessions``) so a singular reads naturally. Listing both would double the
    table for no gain, so only the first name that reaches each page is shown.
    """
    seen: set[str] = set()
    names: list[str] = []
    for name, page in NAVIGATION.items():
        if page in seen:
            continue
        seen.add(page)
        names.append(f"/{name}")
    names.extend(f"/{name}" for name in ACTIONS)
    return names


class HelpPage(PageBase):
    """A scrollable reference for the keys and the command namespace."""

    page_name = "help"

    BINDINGS: ClassVar[list] = [
        ("e", "edit", "Back to the prompt"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    HelpPage { background: ansi_default; }
    HelpPage #help-body { height: 1fr; padding: 0 1; background: ansi_default; }
    HelpPage .section { height: 1; background: ansi_default; }
    HelpPage .rows { height: auto; padding: 0 1; background: ansi_default; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self._rows: dict[str, Text] = {}

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with VerticalScroll(id="help-body"):
            for section in _SECTIONS:
                yield Static("", id=f"help-heading-{section}", classes="section")
                yield Static(Text(""), id=f"help-{section}", classes="rows", markup=False)
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        self.on_resize()

    def on_resize(self) -> None:
        super().on_resize()
        width = self._width()
        for section in _SECTIONS:
            self._heading(f"help-heading-{section}", section, width)
        # The tables are width-dependent (columns, wrapping), so they are rebuilt
        # rather than merely re-painted: a table built at 84 columns then shown at
        # 56 wrapped its labels onto the following line.
        self._build(width)
        for section, body in self._rows.items():
            try:
                self.query_one(f"#help-{section}", Static).update(body)
            except Exception:
                pass

    def _width(self) -> int:
        """The cells available inside the pane's padding.

        ``size.width`` includes the pane's own ``padding: 0 1``; drawing a rule
        at that width pushed it two cells past the frame at narrow sizes.
        """
        try:
            pane = self.query_one("#help-body", VerticalScroll)
            return max(20, (pane.size.width or self.size.width) - 2)
        except Exception:
            return 78

    def _heading(self, widget_id: str, title: str, width: int) -> None:
        try:
            self.query_one(f"#{widget_id}", Static).update(rule(title, width=width))
        except Exception:
            pass

    # ── content ──────────────────────────────────────────────────────────────

    def _build(self, width: int) -> None:
        """Compose the three sections at *width*."""
        self._rows = {
            "pages": self._key_table(PAGE_KEYS, width),
            "composer": kv_rows(COMPOSER_KEYS, width),
            "commands": self._command_list(width),
        }

    def _key_table(self, pairs: list[tuple[str, str]], width: int) -> Text:
        """``key  page`` pairs in two columns, or one when they will not fit.

        Two columns need room for the widest cell twice over; below that a
        second column would be truncated, so the table falls back to a list.
        """
        cells = [f" {key.ljust(4)} {label}" for key, label in pairs]
        widest = max(len(cell) for cell in cells)
        columns = 2 if widest * 2 + 2 <= width else 1
        out = Text()
        for index, cell in enumerate(cells):
            if index:
                newline = columns == 1 or index % 2 == 0
                out.append("\n" if newline else "  ")
            if columns == 2:
                out.append(cell.ljust(widest), style=style("text"))
            else:
                out.append(cell, style=style("text"))
        return out

    def _command_list(self, width: int) -> Text:
        """The commands, wrapped to *width* with a hanging indent."""
        names = _names_without_aliases()
        width = max(20, width - 2)
        out = Text()
        line = ""
        for name in names:
            piece = name if not line else f"  {name}"
            if len(line) + len(piece) > width:
                out.append(f" {line}\n", style=style("text"))
                line = name
            else:
                line += piece
        if line:
            out.append(f" {line}", style=style("text"))
        # Kept short: at 56 columns a longer sentence wrapped and left its last
        # word hanging under a single space.
        hint = Text()
        hint.append("\n\n ")
        hint.append("aliases ", style=style("muted"))
        hint.append("/session /agent /task", style=style("subtle"))
        out.append_text(hint)
        return out

    # ── interaction ──────────────────────────────────────────────────────────

    def action_edit(self) -> None:
        """Return to where the prompt is, so ``e`` closes the reference."""
        self.go_back()
