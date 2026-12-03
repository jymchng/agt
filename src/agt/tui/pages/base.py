"""Page base class shared by all agt pages.

Pages are full-screen frames in the TUI's own layout: a rule-headed title row,
the page body, and the chrome every screen shares at the bottom — the notice
row and the single status line::

    ── sessions ──────────────────────────────────────────── 3 total ──
     name        status   agents
     ...
     ! 2 approvals are waiting.
     ● Idle · opus-4.8 · ctx 12% ▰▱▱▱▱ · 3 sessions · main*   ? shortcuts

The title row and the status dock come from :meth:`compose_base`, which every
page yields first. Sections inside a page are introduced by a rule with the
title set into it (:func:`rule`), matching the rest of the chrome.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from rich.cells import cell_len
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Static

from agt.tui.components.status_bar import StatusBar
from agt.tui.theme import glyphs, style
from agt.tui.welcome import WelcomeInfo, claim_label, git_branch, render_welcome

__all__ = ["PageBase", "claim_label", "fit_width", "rule"]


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


def rule(title: str = "", *, width: int = 0, note: str = "", token: str = "muted") -> Text:
    """A rule with *title* set into its left and *note* right-aligned.

    ``── sessions ─────────────── 3 total ──`` — the shape every section
    heading in the TUI uses. With no *title* it is a plain divider.

    The result is always exactly *width* cells: a title or note too long for
    the row is shortened (with the theme's ellipsis) rather than allowed to
    push the rule past the panel, which is what the reference does.
    """
    g = glyphs()
    ellipsis = g.ellipsis
    if not width:
        # No width given: draw the parts as they are, with a single rule tail.
        note_part = f" {note} " if note else ""
        head = f"{g.rule}{g.rule} {title} " if title else ""
        line = Text(no_wrap=True, overflow="ellipsis")
        if head:
            line.append(head, style(token))
        if note_part:
            line.append(note_part, style("subtle"))
        line.append(g.rule, style(token))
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
        line.append(head, style(token))
    line.append(g.rule * fill, style(token))
    if note_part:
        line.append(note_part, style("subtle"))
    line.append(g.rule, style(token))
    return line


class PageBase(Screen):
    """Base screen for every agt page.

    Pages receive constructor params (resource ids), refresh data from the
    runtime API on mount, and are notified of runtime events by the app.
    """

    page_name = "base"
    #: What the title row says after the page's name (``3 total``).
    page_note = ""
    #: Draw the product's identity block above the title rule (home only: the
    #: reference prints it once, over the landing screen, not on every page).
    show_header = False

    def __init__(self, app_ref, params: dict[str, Any] | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agt_app = app_ref
        self.params = params or {}

    # ── chrome ───────────────────────────────────────────────────────────────

    def compose_base(self) -> ComposeResult:
        """The session header, then the page's title rule. Yield this first."""
        if self.show_header:
            yield Static(self.header_block(), id="welcome")
        yield Static(self.title_row(), id="page-title", classes="page-title")

    def compose_dock(self) -> ComposeResult:
        """The chrome every page shares, docked to the bottom: yield this last.

        Order matters and matches the reference: the status line is the last
        row of the frame and a notice sits *below* it, never above.
        """
        with Vertical(id="status-dock") as dock:
            dock.styles.dock = "bottom"
            dock.styles.height = "auto"
            yield StatusBar(self.agt_app.status_state() if self.agt_app else None)
            yield Static("", id="notice-row")

    def header_block(self) -> Text:
        """The identity block: product, model, mode and working directory."""
        app = self.agt_app
        status = (getattr(app.state, "runtime_status", None) or {}) if app else {}
        session = self._current_session()
        info = WelcomeInfo(
            version=str(getattr(app, "version", "")),
            state="online" if getattr(app.state, "connected", False) else "offline",
            model=str(status.get("model") or ""),
            mode=getattr(getattr(app, "state", None), "mode", "Safe"),
            directory=self._workdir(),
            home=Path.home(),
            branch=git_branch(self._workdir()),
            session=str(session.get("name") or ""),
            detail=claim_label(session) if session else "",
        )
        try:
            width = self.size.width or self.app.size.width
        except Exception:
            width = 80
        rows = render_welcome(info, width).renderables
        block = Text()
        for index, row in enumerate(rows):
            if index:
                block.append("\n")
            block.append_text(row)
        return block

    def _current_session(self) -> dict[str, Any]:
        """The session this page is about, when it has one."""
        session_id = self.params.get("session_id")
        if not session_id:
            return {}
        return dict(self.store.sessions.get(session_id) or {})

    def _workdir(self) -> Path:
        session = self._current_session()
        path = session.get("workspace_path")
        return Path(path) if path else Path.cwd()

    async def focus_composer(self) -> None:
        """Put the cursor in this page's composer, if it has one.

        Both ``SessionPage`` and ``AgentPage`` override this; every other page
        inherits a no-op so navigation can call it unconditionally.
        """

    def title_row(self) -> Text:
        """``── sessions ────────────────────────────────── 3 total ──``."""
        try:
            width = self.size.width or self.app.size.width
        except Exception:
            width = 80
        return rule(self.page_name, width=width, note=self.page_note)

    def on_resize(self) -> None:
        try:
            self.query_one("#page-title", Static).update(self.title_row())
        except Exception:
            pass
        if self.show_header:
            try:
                self.query_one("#welcome", Static).update(self.header_block())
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
