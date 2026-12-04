"""Page base class shared by all agt pages.

Pages are full-screen frames in the TUI's own layout: a title row, the page
body, and the chrome every screen shares at the bottom — the notice row and the
two footer rows::

    ── sessions ──────────────────────────────────────────── 3 total ──
     name        status   agents
     ...
     ! 2 approvals are waiting.
      /tmp/craft-rewrite             17.0K (8%)  ? for shortcuts
                                                      0.1.0

The title row and the status dock come from :meth:`compose_base`, which every
page yields first. Sections inside a page are introduced by a rule with the
title set into it (:func:`rule`), matching the rest of the chrome.
"""

from __future__ import annotations

from typing import Any

from rich.cells import cell_len
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from agt.tui.components.status_bar import StatusBar
from agt.tui.theme import glyphs, style

__all__ = ["PageBase", "centred_rule", "fit_width", "rule"]


def fit_width(text: str, width: int) -> str:
    """*text* cut to *width* cells with an ellipsis when it does not fit."""
    if cell_len(text) <= width:
        return text
    ellipsis = glyphs().ellipsis
    room = max(1, width - cell_len(ellipsis))
    out: list[str] = []
    used = 0
    for character in text:
        size = cell_len(character)
        if used + size > room:
            break
        out.append(character)
        used += size
    return "".join(out).rstrip() + ellipsis


def centred_rule(title: str, width: int, *, token: str = "muted", title_token: str = "accent") -> Text:
    """*title* centred in a rule of exactly *width* cells.

    ``────────── session ──────────`` — a heading that reads as a title rather
    than as a labelled divider, which is what a page's first row should be.
    A title too wide for the row is shortened with the theme's ellipsis.
    """
    g = glyphs()
    width = max(1, width)
    label = f" {title} "
    if cell_len(label) > width:
        room = max(0, width - 2 - cell_len(g.ellipsis))
        label = f" {fit_width(title, room)}{g.ellipsis} " if room > 0 else ""
    left = max(0, (width - cell_len(label)) // 2)
    right = max(0, width - cell_len(label) - left)
    line = Text(no_wrap=True, overflow="crop")
    line.append(g.rule * left, style=style(token))
    if label:
        line.append(label, style=style(title_token))
    line.append(g.rule * right, style=style(token))
    return line


def rule(title: str = "", *, width: int = 0, note: str = "", token: str = "muted") -> Text:
    """A rule with *title* set into its left and *note* right-aligned.

    ``── sessions ─────────────── 3 total ──`` — the shape every section
    heading in the TUI uses. With no *title* it is a plain divider.

    The result is always exactly *width* cells: a title or note too long for
    the row is shortened (with the theme's ellipsis) rather than allowed to
    push the rule past the panel.
    """
    g = glyphs()
    ellipsis = g.ellipsis
    if not width:
        # No width given: draw the parts as they are, with a single rule tail.
        note_part = f" {note} " if note else ""
        head = f"{g.rule}{g.rule} {title} " if title else ""
        line = Text(no_wrap=True, overflow="ellipsis")
        if head:
            line.append(head, style=style(token))
        if note_part:
            line.append(note_part, style=style("subtle"))
        line.append(g.rule, style=style(token))
        return line

    # Fixed cost: "── " before a title, " " + note + " " after, and a rule tail.
    fixed = cell_len(f"{g.rule}{g.rule} ") + cell_len(g.rule)
    note_room = cell_len(note) if note else 0
    title_room = max(0, width - fixed - (note_room + 2 if note else 0) - 1)
    if note and cell_len(note) > max(4, (width - fixed) // 2):
        # The note never eats more than half the row.
        note = note[: max(1, (width - fixed) // 2 - 1 - cell_len(ellipsis))] + ellipsis
        note_room = cell_len(note)
        title_room = max(0, width - fixed - (note_room + 2) - 1)
    if title and cell_len(title) > title_room:
        keep = max(0, title_room - cell_len(ellipsis))
        title = title[:keep].rstrip() + ellipsis if keep else ""
    note_part = f" {note} " if note else ""
    head = f"{g.rule}{g.rule} {title} " if title else ""
    fill = max(0, width - cell_len(head) - cell_len(note_part) - cell_len(g.rule))
    line = Text(no_wrap=True, overflow="crop")
    if head:
        line.append(head, style=style(token))
    line.append(g.rule * fill, style=style(token))
    if note_part:
        line.append(note_part, style=style("subtle"))
    line.append(g.rule, style=style(token))
    return line


class PageBase(Screen):
    """Base screen for every agt page.

    Pages receive constructor params (resource ids), refresh data from the
    runtime API on mount, and are notified of runtime events by the app.
    """

    page_name = "base"
    #: What the title row says after the page's name (``3 total``).
    page_note = ""

    def __init__(self, app_ref, params: dict[str, Any] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agt_app = app_ref
        self.params = params or {}

    # ── chrome ───────────────────────────────────────────────────────────────

    def compose_base(self) -> ComposeResult:
        """The page's title row. Yield this first.

        There is no product banner above it: the frame opens straight into the
        page the user is on, and the status line carries the runtime state.
        """
        yield Static(self.title_row(), id="page-title", classes="page-title")

    def compose_dock(self) -> ComposeResult:
        """The chrome every page shares, docked to the bottom: yield this last.

        Order matters and matches the reference: the footer is a single row and
        the version sits beneath it, in the bottom-right corner. A notice is
        drawn *above* the footer and only while there is one, so the composer
        and the footer stay adjacent as they do in the reference.
        """
        with Vertical(id="status-dock") as dock:
            dock.styles.dock = "bottom"
            dock.styles.height = "auto"
            yield Static("", id="notice-row")
            yield StatusBar(self.agt_app.status_state() if self.agt_app else None)

    async def focus_composer(self) -> None:
        """Put the cursor in this page's composer, if it has one.

        Both ``SessionPage`` and ``AgentPage`` override this; every other page
        inherits a no-op so navigation can call it unconditionally.
        """

    @property
    def composer(self):
        """This page's composer, when it has one (the Claude Code keys use it)."""
        return None

    def publish_session(self, session_id: str | None) -> None:
        """Tell the app which session this page shows.

        The Claude Code keys (Esc, Ctrl+T, Shift+Tab) act on "what the user is
        looking at", and only the page knows that. Publishing it here means the
        app never has to guess or keep a second copy in sync.
        """
        app = self.agt_app
        if app is not None:
            app.current_session_id = session_id or None

    def publish_mode(self, mode: str) -> None:
        """Report the permission mode the footer's pill should name.

        Like :meth:`publish_session`, only the page knows which session it is
        showing, so only the page can say what mode that session is in. A page
        with no session publishes ``""`` and the footer shows no pill.
        """
        app = self.agt_app
        if app is not None:
            app.permission_mode = mode or ""

    def title_row(self) -> Text:
        """The page header: a centred title rule.

        ``─── session ───────────────────────────────────────────────────``

        No diamond and no trailing status: the page name alone, set into the
        rule, is what the frame's first row says. State lives on the status
        line, where it is always visible and never competes with the title.
        """
        try:
            width = self.size.width or self.app.size.width
        except Exception:
            width = 80
        return centred_rule(self.page_name, width)

    def on_resize(self) -> None:
        try:
            self.query_one("#page-title", Static).update(self.title_row())
        except Exception:
            pass

    # ── accessors ────────────────────────────────────────────────────────────

    @property
    def client(self):
        return self.agt_app.runtime

    @property
    def store(self):
        return self.agt_app.state

    @property
    def navigator(self):
        return self.agt_app.navigator

    async def refresh_data(self) -> None:
        """Re-read the page's data from the runtime; pages override this."""

    async def on_runtime_event(self, envelope: dict) -> None:
        """Handle a runtime event; pages override this."""

    def refresh_status(self) -> None:
        """Repaint this page's status line and notice row from the app's state."""
        try:
            self.agt_app.redraw_status()
        except Exception:
            pass

    def show_notice(self, severity: str, message: str) -> None:
        """A transient line above the status row, for this page's own actions."""
        try:
            self.agt_app.show_notice(severity, message)
        except Exception:
            pass

    def go_back(self) -> None:
        self.agt_app.run_worker(self.navigator.back(), exclusive=False)

    def notify_info(self, message: str) -> None:
        self._safe_notify(message, "information")

    def notify_error(self, message: str) -> None:
        self._safe_notify(message, "error")

    def _safe_notify(self, message: str, severity: str) -> None:
        """Notifications must never crash pages (e.g. during app teardown)."""
        try:
            self.agt_app.notify(message, severity=severity, timeout=4)
        except Exception:
            pass
