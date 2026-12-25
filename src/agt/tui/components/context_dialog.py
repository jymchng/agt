"""The ``/context`` surface (SESS-12), as a Textual screen.

Claude Code prints ``/context`` as a block in the transcript; agt opens it as a
modal because the block is *tall* — a 20×10 grid, up to eight category rows, a
detail section and a suggestion line is more than a one-line notice can carry,
and the alternative (dumping it into the transcript) would push the running
conversation off the screen. The gesture stays Claude Code's: ``/context`` shows
the report, ``esc`` closes, and closing puts the user back exactly where they
were with a running turn still running (the same rule as ``/status``).

The anatomy is :mod:`agt.tui.context_rows`'s; this screen gathers the report,
paints those rows and owns two keys: ``a`` toggles the expanded detail sections
(the reference's ``/context all``) and ``r`` re-reads the report, because usage
moves every turn and a dialog that cannot refresh is stale the moment the model
answers.

The screen never invents a number. When the route fails it says so in one line;
when the daemon reports a category as missing it stays missing, and the
daemon's own ``unaccounted`` list is drawn dimmed so the gap is visible.
"""

from __future__ import annotations

import logging
from typing import ClassVar

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import Screen
from textual.widgets import Static

from agt.tui.components.dialog_keys import DialogKeys
from agt.tui.context_rows import context_rows
from agt.tui.parts import construct

logger = logging.getLogger(__name__)

__all__ = ["ContextDialog", "open_context_dialog"]

#: The route this dialog needs. A daemon that does not serve it gets one honest
#: line rather than an empty grid.
CONTEXT_ROUTE = "session.usage"


class ContextDialog(DialogKeys, Screen):
    """``Context usage`` — the grid, the category rows and the detail sections."""

    component_name = "tui.context_dialog"

    BINDINGS: ClassVar[list] = [
        Binding("escape", "close", "Close"),
        Binding("q", "close", "Close", show=False),
        # ``a`` is the reference's ``all`` argument: expand the detail sections.
        Binding("a", "toggle_expanded", "Expand", show=False),
        Binding("r", "refresh", "Refresh", show=False),
    ]

    DEFAULT_CSS = """
    ContextDialog { align: center middle; background: ansi_default; }
    ContextDialog #context-dialog-body {
        height: auto;
        max-height: 100%;
        background: ansi_default;
        border: none;
        padding: 0;
    }
    ContextDialog #context-dialog-text { height: auto; background: ansi_default; }
    """

    def __init__(self, app_ref: App | None = None, *, session_id: str | None = None, **kwargs) -> None:
        super().__init__(**kwargs)
        self.agt_app: App | None = app_ref
        self.session_id = session_id or None
        #: The daemon's answer, or ``{}`` when it did not answer.
        self.report: dict = {}
        #: ``/context all``: list the memory/instruction files behind the number.
        self.expanded = False
        #: The last failure, so the screen can say why it is empty.
        self.error = ""
        #: The rows currently painted, for tests and for ``on_resize``.
        self.rows: list[Text] = []

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="context-dialog-body"):
            yield Static(Text(""), id="context-dialog-text")

    async def on_mount(self) -> None:
        self._paint()
        await self.refresh_data()

    def on_resize(self) -> None:
        self._paint()

    def width_for_rows(self) -> int:
        """The width the rows are laid out at (the dialog's own, inset by nothing).

        Falls back to 80 when the screen is not mounted: the same function is
        called by ``refresh_data`` before the first paint (and by tests), and a
        width is a layout detail, never a reason to fail a report.
        """
        try:
            width = self.query_one("#context-dialog-body", VerticalScroll).size.width
        except Exception:
            width = 0
        if width:
            return width
        try:
            return self.size.width or 80
        except Exception:
            return 80

    def _paint(self) -> None:
        self.rows = context_rows(self.report, self.width_for_rows(), expanded=self.expanded)
        body = Text()
        for index, row in enumerate(self.rows):
            if index:
                body.append("\n")
            body.append_text(row)
        self._set_text(body)

    def _set_text(self, body: Text) -> None:
        try:
            self.query_one("#context-dialog-text", Static).update(body)
        except Exception:
            logger.debug("context dialog: no body to paint into", exc_info=True)

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> dict:
        """Read ``session.usage``'s ``context`` report and repaint."""
        client = getattr(self.agt_app, "runtime", None)
        if client is None:
            self.error = "no daemon connection"
            self.report = {}
            self._paint()
            return self.report
        if not self.session_id:
            self.error = "no session open"
            self.report = {}
            self._paint()
            return self.report
        try:
            answer = await client.request(CONTEXT_ROUTE, {"session_id": self.session_id})
        except Exception as exc:
            logger.debug("context dialog: %s failed: %s", CONTEXT_ROUTE, exc)
            self.error = str(exc)
            self.report = {}
            self._paint()
            return self.report
        self.error = ""
        self.report = dict((answer or {}).get("context") or {})
        self._paint()
        return self.report

    # ── keys ─────────────────────────────────────────────────────────────────

    def action_toggle_expanded(self) -> None:
        self.expanded = not self.expanded
        self._paint()

    def set_expanded(self, expanded: bool) -> None:
        """Show or hide the detail sections (``/context all`` calls this).

        A method rather than a public attribute the caller then repaints: the
        screen owns its painting, so a caller cannot set a flag and leave a stale
        body on the display.
        """
        self.expanded = bool(expanded)
        self._paint()

    def action_refresh(self) -> None:
        if self.agt_app is not None:
            self.agt_app.run_worker(self.refresh_data(), exclusive=False)

    def action_close(self) -> None:
        self.dismiss()


async def open_context_dialog(app, session_id: str | None = None) -> ContextDialog:
    """Open the ``/context`` screen for *session_id* (``/context`` does this)."""
    dialog = construct("tui.context_dialog", ContextDialog, app, session_id=session_id)
    app.push_screen(dialog)
    return dialog
