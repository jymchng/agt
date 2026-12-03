"""Home page: the runtime at a glance, in the TUI's own voice (PRD 14.4).

The page is a short narrative, not a dashboard of tables::

    ◆ agt 0.1.0
      opus-4.8 · safe mode
      ~/python_projects/agt  (web-refactor)

    ── home ────────────────────────────────────────────────────── online ──
     runtime   v0.1.0 · up 4m 12s · 3 sessions stored · ◆ 1 approval waiting

    ── sessions ───────────────────────────────────────────────── 3 total ──
     ● web-refactor        running   2 agents   sess_9f2c
     ● docs-pass           idle      —          sess_1140

    ── recent activity ──────────────────────────────────────────────────────
     14:02  agent.completed    web-refactor
     14:01  tool.execution     web-refactor

The identity block is the shared one (``PageBase.show_header``), so home is the
only screen that carries it, exactly as the reference prints it once.

Keys: ``s`` sessions, ``a`` agents, ``t`` tasks, ``p`` approvals, ``v``
activity, ``w`` workspace, ``c`` settings, ``r`` refresh, ``enter`` open.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from agt.tui.formatters import middle_truncate
from agt.tui.pages.base import PageBase, rule
from agt.tui.theme import glyphs, style

__all__ = ["HomePage"]


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


class HomePage(PageBase):
    page_name = "home"
    #: Home is the landing screen, so it carries the product's identity block.
    show_header = True

    BINDINGS: ClassVar[list] = [
        ("s", "goto('sessions')", "Sessions"),
        ("a", "goto('agents')", "Agents"),
        ("t", "goto('tasks')", "Tasks"),
        ("p", "goto('approvals')", "Approvals"),
        ("v", "goto('activity')", "Activity"),
        ("w", "goto('workspace')", "Workspace"),
        ("c", "goto('settings')", "Settings"),
        ("r", "refresh", "Refresh"),
    ]

    DEFAULT_CSS = """
    HomePage { background: ansi_default; }
    HomePage #home-panel { height: auto; padding: 1 1 0 1; background: ansi_default; }
    HomePage .section { height: 1; padding: 0 1; background: ansi_default; }
    HomePage DataTable {
        height: auto;
        max-height: 8;
        padding: 0 1;
        background: ansi_default;
        border: none;
    }
    HomePage DataTable > .datatable--even-row, HomePage DataTable > .datatable--odd-row {
        background: ansi_default;
    }
    HomePage DataTable > .datatable--header { background: ansi_default; text-style: bold; }
    HomePage DataTable > .datatable--cursor { background: ansi_default; }
    """

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="home-panel"):
            yield Static("", id="home-runtime")
            yield Static(rule("sessions"), id="home-sessions-head", classes="section")
            yield DataTable(id="home-sessions")
            yield Static(rule("recent activity"), id="home-activity-head", classes="section")
            yield DataTable(id="home-activity")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        table = self.query_one("#home-sessions", DataTable)
        table.cursor_type = "row"
        table.add_columns("", "session", "status", "agents")
        table.show_header = False
        activity = self.query_one("#home-activity", DataTable)
        activity.cursor_type = "row"
        activity.show_header = False
        activity.add_columns("time", "event", "session")
        await self.refresh_data()

    def on_resize(self) -> None:
        super().on_resize()
        for ident, title in (
            ("#home-sessions-head", "sessions"),
            ("#home-activity-head", "recent activity"),
        ):
            try:
                heading = self.query_one(ident, Static)
                width = heading.size.width or self.size.width
                heading.update(rule(title, width=width))
            except Exception:
                continue

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        try:
            status = await self.client.request("runtime.status", {})
            result = await self.client.request("session.list", {})
        except Exception:
            self._safe_notify("runtime unreachable", "error")
            try:
                self.query_one("#home-runtime", Static).update(
                    Text("✗ runtime offline", style=style("danger"))
                )
            except Exception:
                pass
            return
        sessions = result["sessions"]
        self.store.runtime_status = status
        self.store.replace_sessions(sessions)
        self.page_note = "online" if self.store.connected else (self.page_note or "")
        self._update_identity(status, sessions)
        self._update_sessions(sessions)
        await self._update_activity()
        self.refresh_status()
        # The header names the model and the session, so it can only be drawn
        # once the runtime has answered (and on every later refresh).
        self.on_resize()

    def _update_identity(self, status: dict, sessions: list[dict]) -> None:
        """One muted summary line: ``runtime  v0.1.0 · up 4m · 3 sessions``.

        The product/version identity lives in the shared header block above the
        title rule; this row only says what the *runtime* is doing, so the two
        do not repeat each other.
        """
        g = glyphs()
        pending = int(status.get("pending_permissions") or 0)
        uptime = int(status.get("uptime_seconds") or 0)
        parts = [
            f"v{status.get('version', '?')}",
            f"up {_duration(uptime)}",
            f"{_plural(len(sessions), 'session')} stored",
        ]
        line = Text()
        line.append(" runtime ", style=style("muted"))
        line.append(f" {g.sep} ".join(parts), style=style("subtle"))
        if pending:
            line.append(f" {g.sep} ", style=style("muted"))
            line.append(f"{g.diamond} {_plural(pending, 'approval')} waiting", style=style("warning"))
        try:
            self.query_one("#home-runtime", Static).update(line)
        except Exception:
            pass

    def _update_sessions(self, sessions: list[dict]) -> None:
        table = self.query_one("#home-sessions", DataTable)
        table.clear()
        for row in sessions:
            token = {
                "running": "success",
                "idle": "info",
                "terminated": "muted",
                "failed": "danger",
            }.get(row.get("status", ""), "muted")
            agents = self._agent_count(row["id"])
            table.add_row(
                Text(glyphs().bullet, style=style(token)),
                row["name"],
                Text(row["status"], style=style(token)),
                _plural(agents, "agent") if agents else Text("—", style=style("muted")),
                key=row["id"],
            )
        try:
            heading = self.query_one("#home-sessions-head", Static)
            heading.update(rule("sessions", width=heading.size.width or self.size.width,
                                note=f"{len(sessions)} total"))
        except Exception:
            pass

    async def _update_activity(self) -> None:
        """Fill the recent-activity table from the runtime's persisted history.

        The store only holds events received live since mount, so the page
        asks ``events.history`` for the newest rows instead. A failed request
        leaves the table empty: home stays quiet.
        """
        table = self.query_one("#home-activity", DataTable)
        table.clear()
        try:
            result = await self.client.request(
                "events.history",
                {"limit": 8, "ascending": False},
            )
            items = result["items"]
        except Exception:
            return
        for row in items:
            session_id = row.get("session_id") or ""
            stored = self.store.sessions.get(session_id) or {}
            session = row.get("session_name") or stored.get("name") or session_id or "—"
            table.add_row(
                Text(_clock(row.get("created_at")), style=style("muted", bold=False)),
                Text(str(row.get("event_type") or "?"), style=style("text")),
                Text(middle_truncate(str(session), 24), style=style("muted")),
                key=str(row["seq"]),
            )

    def _agent_count(self, session_id: str) -> int:
        return sum(
            1
            for agent in self.store.agents.values()
            if agent.get("session_id") == session_id
            and agent.get("status") in self.store.LIVE_AGENT_STATUSES
        )

    # ── interaction ──────────────────────────────────────────────────────────

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "home-sessions" and event.row_key:
            session_id = event.row_key.value
            if session_id:
                self.agt_app.run_worker(
                    self.navigator.navigate("session", session_id=session_id), exclusive=False
                )

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)
        await self.refresh_data()

    def action_goto(self, page: str) -> None:
        self.agt_app.run_worker(self.navigator.navigate(page), exclusive=False)

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)


def _duration(seconds: int) -> str:
    hours, rest = divmod(max(0, seconds), 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def _clock(timestamp: object) -> str:
    """``14:02`` for an ISO-8601 timestamp; ``""`` when it is too short or unknown."""
    text = str(timestamp or "")
    return text[11:16] if len(text) >= 16 else ""
