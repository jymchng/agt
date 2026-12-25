"""Sessions page: browse, create and manage sessions (PRD 14.5).

    ── sessions ─────────────────────────────────────────────────── 3 total ──
     ● web-refactor    running    2 agents   sess_9f2c
     ● docs-pass       idle       1 agent    sess_1140
     · old-spike       terminated —          sess_0031

    n new · x terminate · d delete · a archive · r resume · enter open

A row's marker is the status's glyph in the status's token: ``●`` running or
idle, ``·`` finished, ``✗`` failed. The filter at the bottom narrows by name.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import DataTable, Input, Static

from agt.agents.models import ACTIVE_STATUSES
from agt.tui.components.workspace_trust import WorkspaceTrustDialog
from agt.tui.formatters import middle_truncate, status_token
from agt.tui.pages.base import PageBase
from agt.tui.parts import construct
from agt.tui.theme import glyphs, style

__all__ = ["SessionsPage"]

_STATUS_TOKENS = {
    "running": "success",
    "active": "success",
    "idle": "info",
    "completed": "muted",
    "terminated": "muted",
    "archived": "muted",
    "failed": "danger",
}


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


class SessionsPage(PageBase):
    page_name = "sessions"

    BINDINGS: ClassVar[list] = [
        ("n", "new_session", "New session"),
        ("x", "terminate", "Terminate"),
        ("d", "delete", "Delete"),
        ("a", "archive", "Archive"),
        ("r", "resume", "Resume"),
        ("f5", "refresh", "Refresh"),
    ]

    DEFAULT_CSS = """
    SessionsPage { background: ansi_default; }
    SessionsPage #sessions-table {
        height: 1fr;
        padding: 0 1;
        background: ansi_default;
        border: none;
    }
    SessionsPage #sessions-hint { height: 1; padding: 0 1; background: ansi_default; }
    SessionsPage #sessions-filter {
        height: 1;
        border: none;
        background: ansi_default;
        padding: 0 1;
    }
    SessionsPage #sessions-filter:focus { text-style: reverse; }
    """

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="sessions-body"):
            yield DataTable(id="sessions-table")
            yield Static("", id="sessions-hint")
            yield Input(placeholder="filter by name…", id="sessions-filter")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        table = self.query_one("#sessions-table", DataTable)
        table.cursor_type = "row"
        table.show_header = False
        table.add_columns("", "name", "status", "agents", "id")
        await self.refresh_data()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        try:
            result = await self.client.request("session.list", {})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        sessions = result["sessions"]
        self.store.replace_sessions(sessions)
        query = self.query_one("#sessions-filter", Input).value.strip().lower()
        shown = [row for row in sessions if not query or query in row["name"].lower()]
        table = self.query_one("#sessions-table", DataTable)
        table.clear()
        for row in shown:
            token = status_token(row.get("status", ""), _STATUS_TOKENS.get(row.get("status", ""), "muted"))
            marker = glyphs().fail if token == "danger" else (
                glyphs().bullet if token in ("success", "info") else glyphs().info
            )
            count = self._agent_count(row["id"])
            table.add_row(
                Text(marker, style=style(token)),
                row["name"],
                Text(row["status"], style=style(token)),
                Text(_plural(count, "agent")) if count else Text("—", style=style("muted")),
                Text(middle_truncate(row["id"], 26), style=style("subtle")),
                key=row["id"],
            )
        self.page_note = f"{len(sessions)} total"
        self._redraw_hint(len(shown), len(sessions))
        self.on_resize()

    def _redraw_hint(self, shown: int, total: int) -> None:
        g = glyphs()
        line = Text(" ")
        line.append("n", style=style("accent", bold=True))
        line.append(" new ", style=style("muted"))
        line.append(g.sep, style=style("subtle"))
        line.append(" enter", style=style("accent", bold=True))
        line.append(" open ", style=style("muted"))
        line.append(g.sep, style=style("subtle"))
        line.append(" x", style=style("accent", bold=True))
        line.append(" terminate ", style=style("muted"))
        line.append(g.sep, style=style("subtle"))
        line.append(" d", style=style("accent", bold=True))
        line.append(" delete ", style=style("muted"))
        line.append(g.sep, style=style("subtle"))
        line.append(" a", style=style("accent", bold=True))
        line.append(" archive ", style=style("muted"))
        line.append(g.sep, style=style("subtle"))
        line.append(" r", style=style("accent", bold=True))
        line.append(" resume", style=style("muted"))
        if shown != total:
            line.append(f"   {shown} of {total} shown", style=style("subtle"))
        try:
            self.query_one("#sessions-hint", Static).update(line)
        except Exception:
            pass

    def _agent_count(self, session_id: str) -> int:
        return sum(
            1
            for agent in self.store.agents.values()
            if agent.get("session_id") == session_id
            and agent.get("status") in ACTIVE_STATUSES
        )

    # ── interaction ──────────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "sessions-filter":
            self.agt_app.run_worker(self.refresh_data(), exclusive=False)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.row_key and event.row_key.value:
            self.agt_app.run_worker(
                self.navigator.navigate("session", session_id=event.row_key.value),
                exclusive=False,
            )

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)
        await self.refresh_data()

    def _selected_session(self) -> str | None:
        table = self.query_one("#sessions-table", DataTable)
        if not table.row_count:
            return None
        return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value

    def action_new_session(self) -> None:
        self.agt_app.run_worker(self._create_session(), exclusive=False)

    async def _create_session(self) -> None:
        try:
            workspace_path = str(Path.cwd().resolve())
            payload = {
                "name": f"session-{len(self.store.sessions) + 1}",
                # A new session from this page belongs to the directory the
                # TUI is running in, or `@` has no tree to offer.
                "workspace_path": workspace_path,
            }
            try:
                result = await self.client.request("session.create", payload)
            except Exception as exc:
                if getattr(exc, "code", None) != "WORKSPACE_TRUST_REQUIRED":
                    raise
                details = getattr(exc, "details", None) or {}
                workspace_path = str(details.get("workspace_path") or workspace_path)
                if not await self.agt_app.push_screen_wait(
                    construct("tui.trust_dialog", WorkspaceTrustDialog, workspace_path)
                ):
                    self._safe_notify(f"workspace not trusted · {workspace_path}", "warning")
                    return
                await self.client.request("trust.set", {"workspace_path": workspace_path})
                payload["workspace_path"] = workspace_path
                result = await self.client.request("session.create", payload)
            session = result["session"]
            self.show_notice("success", f"created {session['name']}")
            await self.refresh_data()
            await self.navigator.navigate("session", session_id=session["id"])
        except Exception as exc:
            self._safe_notify(f"session creation failed: {exc}", "error")

    def action_terminate(self) -> None:
        self._lifecycle("session.terminate")

    def action_archive(self) -> None:
        self._lifecycle("session.archive")

    def action_resume(self) -> None:
        self._lifecycle("session.resume")

    def action_delete(self) -> None:
        self._lifecycle("session.delete", {"confirm": True})

    def _lifecycle(self, request_type: str, extra: dict | None = None) -> None:
        session_id = self._selected_session()
        if not session_id:
            self._safe_notify("no session selected", "error")
            return
        self.agt_app.run_worker(
            self._do_lifecycle(request_type, session_id, extra or {}), exclusive=False
        )

    async def _do_lifecycle(self, request_type: str, session_id: str, extra: dict) -> None:
        try:
            await self.client.request(request_type, {"session_id": session_id, **extra})
            self.show_notice("success", f"{request_type.split('.')[-1]} ok")
            await self.refresh_data()
        except Exception as exc:
            self._safe_notify(f"{request_type} failed: {exc}", "error")

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
