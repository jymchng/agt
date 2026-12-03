"""Home page: a quiet landing screen in the style of ``codex`` (PRD 14.4).

The reference is a *welcome*, not a dashboard: one centred identity, one short
line about the runtime, and the prompt right there — you start work without
navigating anywhere. Detail lives on the pages that own it, and home stays
legible at a glance::

                         ◆ agt
                  autonomous coding agent
               v0.1.0 · up 4m 12s · online

        ── start a session ────────────────────────────────────

             s   sessions        3 total
             a   agents          1 running
             t   tasks           —
             p   approvals       1 waiting

    ── recent activity ────────────────────────────────────────────────────
     14:02  agent.completed    web-refactor
     14:01  tool.execution     web-refactor

     ● Idle · opus-4.8 · ctx 12% ▰▱▱▱▱ · 3 sessions · main*   ? shortcuts

Everything is composed from theme tokens and glyphs, so a theme switch
restyles the landing screen with the rest of the TUI. The centred block is
re-laid out on every resize: at narrow widths the tagline and the runtime line
drop, and the key hints stack instead of sitting in two columns.

Keys: ``s`` sessions, ``a`` agents, ``t`` tasks, ``p`` approvals, ``v``
activity, ``w`` workspace, ``c`` settings, ``r`` refresh, ``enter`` open.
"""

from __future__ import annotations

from typing import ClassVar

from rich.cells import cell_len
from rich.text import Text
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from agt.tui.formatters import middle_truncate
from agt.tui.pages.base import PageBase, rule
from agt.tui.theme import glyphs, style

__all__ = ["HomePage"]

#: The landing screen's key map, in display order: (key, label, page).
SHORTCUTS: tuple[tuple[str, str, str], ...] = (
    ("s", "sessions", "sessions"),
    ("a", "agents", "agents"),
    ("t", "tasks", "tasks"),
    ("p", "approvals", "approvals"),
)
#: Below this width the identity block drops its tagline.
NARROW_BELOW = 60
#: Below this width the shortcut hints become one column.
STACK_BELOW = 44
#: The cell width of the first shortcut column in the two-column layout.
KEY_COLUMN = 34


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


class HomePage(PageBase):
    page_name = "home"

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
    HomePage #home-panel { height: 1fr; padding: 1 1 0 1; background: ansi_default; }
    HomePage #home-identity { height: auto; background: ansi_default; }
    HomePage .section { height: 1; padding: 0 1; background: ansi_default; }
    HomePage #home-keys { height: auto; padding: 1 1; background: ansi_default; }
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
            yield Static("", id="home-identity")
            yield Static(rule("start a session"), id="home-keys-head", classes="section")
            yield Static("", id="home-keys")
            yield Static(rule("recent activity"), id="home-activity-head", classes="section")
            yield DataTable(id="home-activity")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        activity = self.query_one("#home-activity", DataTable)
        activity.cursor_type = "row"
        activity.show_header = False
        activity.add_columns("time", "event", "session")
        await self.refresh_data()

    def on_resize(self) -> None:
        super().on_resize()
        for ident, title in (
            ("#home-keys-head", "start a session"),
            ("#home-activity-head", "recent activity"),
        ):
            try:
                heading = self.query_one(ident, Static)
                width = heading.size.width or self.size.width
                heading.update(rule(title, width=width))
            except Exception:
                continue
        self._redraw_identity()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        try:
            status = await self.client.request("runtime.status", {})
            result = await self.client.request("session.list", {})
        except Exception:
            self._safe_notify("runtime unreachable", "error")
            self._render_identity({}, [])
            try:
                self.query_one("#home-keys", Static).update(
                    Text("runtime offline — start it with agt daemon", style=style("danger"))
                )
            except Exception:
                pass
            return
        sessions = result["sessions"]
        self.store.runtime_status = status
        self.store.replace_sessions(sessions)
        self.page_note = "online" if self.store.connected else (self.page_note or "")
        self._render_identity(status, sessions)
        self._render_keys(status, sessions)
        await self._update_activity()
        self.refresh_status()

    def _redraw_identity(self) -> None:
        status = self.store.runtime_status or {}
        sessions = list(self.store.sessions.values())
        self._render_identity(status, sessions)

    def _width(self, ident: str = "#home-identity") -> int:
        try:
            widget = self.query_one(ident, Static)
            return widget.size.width or self.size.width or 80
        except Exception:
            return self.size.width or 80

    def _render_identity(self, status: dict, sessions: list[dict]) -> None:
        """The centred block: ``◆ agt``, the tagline and the runtime line.

        Centring is done on the *rendered* cells, so the block stays centred as
        the terminal resizes and degrades by dropping lines, never by wrapping.
        """
        width = self._width()
        g = glyphs()
        version = status.get("version")
        online = bool(self.store.connected)
        token = "success" if online else "danger"
        state_word = "online" if online else "offline"

        rows: list[Text] = []

        # Line 1: the mark and the product name, the loudest thing on screen.
        wordmark = Text()
        wordmark.append(f"{g.diamond} ", style=style("agent"))
        wordmark.append("agt", style=style("accent", bold=True))
        rows.append(wordmark)

        # Line 2: what agt is, in one phrase (dropped when the frame is narrow).
        if width >= NARROW_BELOW:
            rows.append(Text("autonomous coding agent", style=style("muted")))

        # Line 3: the runtime facts, separated by the theme's separator.
        facts = [f"v{version}" if version else "", f"up {_duration(int(status.get('uptime_seconds') or 0))}"]
        facts = [fact for fact in facts if fact]
        line = Text()
        line.append(f" {g.sep} ".join(facts), style=style("subtle"))
        line.append(f" {g.sep} " if facts else "", style=style("subtle"))
        line.append(f"{g.bullet} {state_word}" if online else f"{g.fail} {state_word}",
                    style=style(token))
        rows.append(line)

        block = Text(no_wrap=True, overflow="crop")
        for index, row in enumerate(rows):
            if index:
                block.append("\n")
            pad = max(0, (width - cell_len(row.plain)) // 2)
            block.append(" " * pad)
            block.append_text(row)
        try:
            self.query_one("#home-identity", Static).update(block)
        except Exception:
            pass

    def _render_keys(self, status: dict, sessions: list[dict]) -> None:
        """The shortcut hints, each with the count that makes it worth pressing.

        Two columns when the frame allows it, one otherwise; each column is
        padded to an exact cell width so the labels line up whatever the counts
        are.
        """
        counts = {
            "sessions": _plural(len(sessions), "session"),
            "agents": _plural(int(status.get("running_agents") or self._live_agents()), "agent"),
            "tasks": _plural(int(status.get("pending_tasks") or 0), "task"),
            "approvals": (
                _plural(int(status.get("pending_permissions") or 0), "approval") + " waiting"
                if int(status.get("pending_permissions") or 0)
                else "nothing waiting"
            ),
        }
        width = self._width("#home-keys")
        two_columns = width >= STACK_BELOW
        units: list[Text] = []
        for key, label, _page in SHORTCUTS:
            unit = Text()
            unit.append(f" {glyphs().diamond} ", style=style("subtle"))
            unit.append(f"{key} ", style=style("accent", bold=True))
            unit.append(f"{label:<12}", style=style("text"))
            unit.append(counts.get(label, ""), style=style("muted"))
            units.append(unit)

        lines = Text(no_wrap=True, overflow="crop")
        if not two_columns:
            for index, unit in enumerate(units):
                if index:
                    lines.append("\n")
                lines.append_text(unit)
        else:
            # Two columns, each a fixed cell width so the second starts in the
            # same place on every row: that is what makes the list scannable.
            for index in range(0, len(units), 2):
                if index:
                    lines.append("\n")
                left = units[index]
                pad = max(2, KEY_COLUMN - left.cell_len)
                lines.append_text(left)
                if index + 1 < len(units):
                    lines.append(" " * pad)
                    lines.append_text(units[index + 1])
        try:
            self.query_one("#home-keys", Static).update(lines)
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
                Text(_clock(row.get("created_at")), style=style("muted")),
                Text(str(row.get("event_type") or "?"), style=style("text")),
                Text(middle_truncate(str(session), 24), style=style("muted")),
                key=str(row["seq"]),
            )

    def _live_agents(self) -> int:
        return sum(
            1
            for agent in self.store.agents.values()
            if agent.get("status") in self.store.LIVE_AGENT_STATUSES
        )

    # ── interaction ──────────────────────────────────────────────────────────

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id == "home-activity" and event.row_key:
            return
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
