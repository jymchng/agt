"""Activity page: unified chronological runtime event view (PRD 14.13).

    ── activity ────────────────────────────────────────────────── 12 total ──
     09:41  agent.message   web-refactor   agent-3f2a
     09:41  tool.call       web-refactor   agent-3f2a
     09:40  session.created web-refactor   —
     filter  [agent.                         ]
     r refresh · esc back

Newest events first. The clock column is the timestamp's ``HH:MM`` in the
muted/subtle tokens, the event type carries the row's weight, and session and
agent identifiers stay quiet so the type reads first. The filter at the bottom
submits an event-type prefix (``agent.``) to the runtime.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import DataTable, Input, Static

from agt.tui.formatters import middle_truncate
from agt.tui.pages.base import PageBase
from agt.tui.theme import glyphs, style

__all__ = ["ActivityPage"]

_EMPTY = " no events yet — runtime activity appears here as it happens"


class ActivityPage(PageBase):
    """Chronological runtime event stream with an event-type filter."""

    page_name = "activity"

    BINDINGS: ClassVar[list] = [
        ("r", "refresh", "Refresh"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    ActivityPage { background: ansi_default; }
    ActivityPage #activity-body { height: 1fr; background: ansi_default; }
    ActivityPage #activity-table {
        height: 1fr;
        padding: 0 1;
        background: ansi_default;
        border: none;
    }
    ActivityPage #activity-empty { height: 1; padding: 0 1; background: ansi_default; }
    ActivityPage #activity-hint { height: 1; padding: 0 1; background: ansi_default; }
    ActivityPage #activity-filter {
        height: 1;
        border: none;
        background: ansi_default;
        padding: 0 1;
    }
    ActivityPage #activity-filter:focus { text-style: reverse; }
    """

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="activity-body"):
            yield DataTable(id="activity-table")
            yield Static("", id="activity-empty")
            yield Static("", id="activity-hint")
            yield Input(placeholder="filter by event type (e.g. agent.)…", id="activity-filter")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        table = self.query_one("#activity-table", DataTable)
        table.cursor_type = "row"
        table.show_header = False
        table.add_columns("time", "event", "session", "agent")
        self.query_one("#activity-empty", Static).update(
            Text(_EMPTY, style=style("muted"))
        )
        self._redraw_hint()
        await self.refresh_data()

    def _redraw_hint(self) -> None:
        g = glyphs()
        line = Text(" ")
        for index, (key, label) in enumerate((("r", "refresh"), ("esc", "back"))):
            if index:
                line.append(f" {g.sep} ", style=style("subtle"))
            line.append(key, style=style("accent", bold=True))
            line.append(f" {label}", style=style("muted"))
        try:
            self.query_one("#activity-hint", Static).update(line)
        except Exception:
            pass

    # ── data ─────────────────────────────────────────────────────────────────

    @staticmethod
    def _clock(timestamp: str | None) -> str:
        """``2024-05-01T09:41:07.000Z`` → ``09:41``; anything else → ``""``.

        The events repo stores its timestamp as ``created_at``; this reads the
        ``HH:MM`` out of that ISO-8601 string and leaves the column blank for
        anything shorter than a full timestamp.
        """
        text = timestamp or ""
        if len(text) >= 16 and text[10] in "T ":
            return text[11:16]
        return ""

    async def refresh_data(self) -> None:
        """Ask for the newest (optionally filtered) events and refill the table."""
        query = self.query_one("#activity-filter", Input).value.strip()
        try:
            result = await self.client.request(
                "events.history",
                {
                    "limit": 100,
                    "ascending": False,
                    "event_type": query or None,
                },
            )
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        items = result["items"]
        table = self.query_one("#activity-table", DataTable)
        table.clear()
        for row in items:
            session = row.get("session_name") or row.get("session_id") or "—"
            table.add_row(
                Text(self._clock(row.get("created_at") or row.get("timestamp")),
                     style=style("muted", bold=False)),
                Text(str(row["event_type"]), style=style("text")),
                Text(middle_truncate(str(session), 26), style=style("muted")),
                Text(middle_truncate(str(row.get("agent_id") or "—"), 26), style=style("muted")),
                key=str(row["seq"]),
            )
        self._show_empty(not items)
        self.page_note = f"{len(items)} total"
        self.on_resize()
        self.refresh_status()

    def _show_empty(self, empty: bool) -> None:
        try:
            self.query_one("#activity-empty", Static).update(
                Text(_EMPTY, style=style("muted")) if empty else Text("")
            )
        except Exception:
            pass

    # ── interaction ──────────────────────────────────────────────────────────

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "activity-filter":
            self.agt_app.run_worker(self.refresh_data(), exclusive=False)

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)
        await self.refresh_data()

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
