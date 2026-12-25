"""The settings dialog (CMD-05): ``/status``, with four tabs.

Claude Code's ``/status`` does not print a line: it opens a full-screen dialog
with tabs ``Status · Config · Usage · Stats`` and a footer that reads
``←/→ to switch · Esc to close`` (``cc-parity/captures/tui/25-status-dialog.txt``).
This module is that dialog, and it is deliberately almost empty: the anatomy
lives in :mod:`agt.tui.status_rows` as pure ``list[Text]``, and everything this
screen does is gather the snapshot from the daemon, paint those rows, and move
between tabs.

Why a modal here rather than the settings *page*
------------------------------------------------
``agt.tui.pages.settings.SettingsPage`` is a full-screen page in the page
registry: arriving at it navigates away from the session, and leaving it goes
through the navigator's history. ``/status`` is the opposite gesture — CMD-51
requires it to open *while a turn runs* and to put the user back where they
were, with the turn still going. ``push_screen`` gives exactly that, and the
dialog's own footer (``←/→ to switch · Esc to close``) would collide with the
page's dock (notice row, status line, version corner). So the settings *page*
stays what ``/config`` and F9 open, and this dialog is the settings *dialog* the
row names. Both read the same route, ``config.get``, so they cannot disagree.

Every row comes from a daemon route; where a route is absent the tab says so
instead of drawing a plausible-looking panel.
"""

from __future__ import annotations

import logging
import os
from typing import ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Static

from agt import __version__
from agt.plugins import build, points
from agt.tui.status_rows import TABS, dialog_rows

logger = logging.getLogger(__name__)

__all__ = ["NEEDED_METHODS", "SettingsDialog", "open_settings_dialog"]

SNAPSHOT = points.declare(
    "tui.status.snapshot", "filter", "What /status draws, as read from the daemon (context: app). May be async."
)

#: The routes this dialog reads. A daemon that lacks one is named in the
#: ``Features:`` row, so "no permission mode" reads as a stale daemon rather
#: than as a session with no mode.
NEEDED_METHODS: tuple[str, ...] = (
    "runtime.status",
    "runtime.capabilities",
    "config.get",
    "session.mode",
    "instructions.list",
    "session.usage",
    "runtime.stats",
)


class SettingsDialog(Screen):
    """The ``Settings`` dialog, opened on a tab by ``/status`` (and its aliases)."""

    BINDINGS: ClassVar[list] = [
        Binding("right", "next_tab", "Next tab", show=False),
        Binding("left", "previous_tab", "Previous tab", show=False),
        Binding("tab", "next_tab", "Next tab", show=False),
        Binding("shift+tab", "previous_tab", "Previous tab", show=False),
        Binding("escape", "close", "Close"),
        # First letters of the tabs: a convenience on top of ←/→, which stay
        # the keys the footer advertises.
        Binding("s", "show('Status')", "Status tab", show=False),
        Binding("e", "show('Config')", "Config tab", show=False),
        Binding("u", "show('Usage')", "Usage tab", show=False),
        Binding("y", "show('Stats')", "Stats tab", show=False),
        Binding("q", "close", "Close", show=False),
    ]

    DEFAULT_CSS = """
    SettingsDialog { background: ansi_default; }
    SettingsDialog #settings-dialog-body {
        height: 1fr;
        background: ansi_default;
        border: none;
        padding: 0;
    }
    SettingsDialog #settings-dialog-text { height: auto; background: ansi_default; }
    """

    def __init__(
        self,
        app_ref: App | None = None,
        *,
        tab: str = "Status",
        session_id: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.agt_app: App | None = app_ref
        self.tab = tab if tab in TABS else "Status"
        self.session_id = session_id or None
        #: The rows currently painted, for tests and for ``on_resize``.
        self.rows: list[Text] = []
        self.snapshot: dict = {}

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="settings-dialog-body"):
            yield Static(Text(""), id="settings-dialog-text")

    async def on_mount(self) -> None:
        self._paint()
        await self.refresh_data()

    def on_resize(self) -> None:
        self._paint()

    def width_for_rows(self) -> int:
        """The width the rows are laid out at: the dialog's own, less nothing.

        Claude Code's dialog runs the full width of the terminal, so the rows
        are not inset; only the two-cell left indent every row carries.
        """
        try:
            width = self.query_one("#settings-dialog-body", VerticalScroll).size.width
        except Exception:
            width = 0
        return width or self.size.width or 80

    def _paint(self) -> None:
        width = self.width_for_rows()
        self.rows = dialog_rows(self.tab, self.snapshot, width)
        body = Text()
        for index, row in enumerate(self.rows):
            if index:
                body.append("\n")
            body.append_text(row)
        self._set_text(body)

    def _set_text(self, body: Text) -> None:
        try:
            self.query_one("#settings-dialog-text", Static).update(body)
        except Exception:
            pass

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        """Read the snapshot from the daemon and repaint."""
        self.snapshot = await points.apply_async(SNAPSHOT, await self.read_snapshot(), app=self.agt_app)
        self._paint()

    async def read_snapshot(self) -> dict:
        """Everything the four tabs draw, or as much of it as the daemon answers.

        Each route is tried on its own: a daemon that predates ``session.usage``
        still fills the ``Status`` tab, and the gap is reported in
        ``Features:`` rather than blanking the dialog.
        """
        client = getattr(self.agt_app, "runtime", None)
        snapshot: dict = {
            "agt_version": __version__,
            "session_id": self.session_id,
            "cwd": os.getcwd(),
            "verbose": bool(getattr(self.agt_app, "detailed_transcript", False)),
            "daemon": {"connected": bool(getattr(client, "connected", False)), "socket": ""},
        }
        if client is None:
            snapshot["missing_methods"] = list(NEEDED_METHODS)
            return snapshot

        snapshot["missing_methods"] = client.missing_methods(NEEDED_METHODS)
        capabilities = getattr(client, "methods", None)
        snapshot["capabilities"] = sorted(capabilities) if capabilities else []

        status = await self._request(client, "runtime.status", {})
        snapshot["daemon"].update(
            {
                "version": str((status or {}).get("version") or ""),
                "socket": str(
                    (status or {}).get("socket_path")
                    or getattr(client, "socket_path", "")
                    or ""
                ),
            }
        )

        snapshot["config"] = (await self._request(client, "config.get", {}) or {}).get("config") or {}

        # Where this client came from, for ``Attached as:`` and (verbose) the
        # client row. The welcome payload is the daemon's own answer to that.
        welcome = getattr(getattr(client, "client", None), "welcome", None) or {}
        snapshot["attached_as"] = str(welcome.get("client_kind") or "")
        pid = welcome.get("peer_pid")
        snapshot["client_id"] = f"pid {pid}" if pid else ""

        if not self.session_id:
            return snapshot

        session = await self._request(client, "session.get", {"session_id": self.session_id})
        if session and session.get("session"):
            row = dict(session["session"])
            row["mode"] = str(
                (
                    await self._request(
                        client, "session.mode", {"session_id": self.session_id}
                    )
                    or {}
                ).get("mode")
                or ""
            )
            snapshot["session"] = row
            snapshot["cwd"] = await self._workspace_path(client, row) or snapshot["cwd"]

        if "instructions.list" not in snapshot["missing_methods"]:
            instructions = await self._request(
                client, "instructions.list", {"session_id": self.session_id}
            )
            if instructions is not None:
                snapshot["instructions"] = instructions.get("instructions") or []

        usage = await self._request(client, "session.usage", {"session_id": self.session_id})
        if usage is not None:
            snapshot["usage"] = usage.get("usage")
        return snapshot

    @staticmethod
    async def _request(client, method: str, payload: dict) -> dict | None:
        """One route, or ``None`` — a dialog must survive a partial daemon."""
        try:
            return await client.request(method, payload)
        except Exception as exc:
            logger.debug("settings dialog: %s failed: %s", method, exc)
            return None

    @staticmethod
    async def _workspace_path(client, session: dict) -> str:
        """The session's workspace path, which is the ``cwd:`` row's source.

        agt binds a session to one workspace at creation and confines its tools
        to it, so that directory *is* the session's working directory.
        """
        workspace_id = session.get("workspace_id")
        if not workspace_id:
            return ""
        try:
            workspaces = (await client.request("workspace.list", {}))["workspaces"]
        except Exception:
            return ""
        for row in workspaces:
            if row.get("id") == workspace_id:
                return str(row.get("path") or "")
        return ""

    async def load_stats(self) -> None:
        """Read the ``Stats`` tab's aggregate lazily, the first time it is shown."""
        if "stats" in self.snapshot:
            return
        client = getattr(self.agt_app, "runtime", None)
        if client is None:
            return
        stats = await self._request(client, "runtime.stats", {})
        if stats is None:
            return
        self.snapshot["stats"] = stats
        if self.tab == "Stats":
            self._paint()

    # ── tabs ─────────────────────────────────────────────────────────────────

    def _move(self, step: int) -> None:
        index = (TABS.index(self.tab) + step) % len(TABS)
        self.show_tab(TABS[index])

    def action_next_tab(self) -> None:
        self._move(1)

    def action_previous_tab(self) -> None:
        self._move(-1)

    def action_show(self, tab: str) -> None:
        """``s``/``e``/``u``/``y`` jump straight to a tab (a convenience, not a CC key)."""
        self.show_tab(tab)

    def show_tab(self, tab: str) -> None:
        """Switch to *tab*, reading what it needs (``/usage`` and ``/stats`` call this)."""
        self.tab = tab if tab in TABS else "Status"
        self._paint()
        if self.tab == "Stats" and self.agt_app is not None:
            self.agt_app.run_worker(self.load_stats(), exclusive=False)

    def action_close(self) -> None:
        self.dismiss()


async def open_settings_dialog(app, tab: str = "Status", session_id: str | None = None):
    """Open the dialog on *tab* for the session in view (``/status``, ``/usage``…).

    The one call site for the whole command family, so ``/status``, ``/usage``,
    ``/cost`` and ``/stats`` cannot each invent their own session resolution.
    """
    dialog = build("tui.settings_dialog", SettingsDialog, app, tab=tab, session_id=session_id)
    app.push_screen(dialog)
    return dialog
