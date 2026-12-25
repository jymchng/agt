"""Tasks page: delegated work across sessions (PRD 14.9).

    ── tasks ────────────────────────────────────────────────────── 3 total ──
     ● refactor auth      ━━━━━━━─    running    agent_41
     ● write docs         ━━━━━━━━━   completed  agent_07
     ✗ migrate schema     ━━━───────  failed     agent_12

     enter open · c new · r refresh · b back

A row's marker is the status's glyph in the status's token: ``●`` pending,
running or completed, ``✗`` failed, ``·`` cancelled. The third column is an
eight-cell progress bar, the status the task's word in its own token, and the
last column the agent that owns the work. With no tasks the hint row carries a
single muted sentence pointing at ``c``.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from agt.tui.formatters import status_token
from agt.tui.pages.base import PageBase
from agt.tui.theme import glyphs, style

__all__ = ["TasksPage"]

#: How many cells the row's progress bar draws.
_BAR_CELLS = 8

_STATUS_TOKENS = {
    "pending": "muted",
    "queued": "muted",
    "running": "info",
    "in_progress": "info",
    "completed": "success",
    "done": "success",
    "failed": "danger",
    "cancelled": "muted",
    "canceled": "muted",
}


class TasksPage(PageBase):
    """The task list: one row per task, filtered by the session it was opened from."""

    page_name = "tasks"

    BINDINGS: ClassVar[list] = [
        ("enter", "open_task", "Open task"),
        ("c", "create_task", "Create task"),
        ("r", "refresh", "Refresh"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    TasksPage { background: ansi_default; }
    TasksPage #tasks-body { height: 1fr; background: ansi_default; }
    TasksPage #tasks-table {
        height: 1fr;
        padding: 0 1;
        background: ansi_default;
        border: none;
    }
    TasksPage #tasks-hint { height: 1; padding: 0 1; background: ansi_default; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self.session_filter = (params or {}).get("session_id")

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="tasks-body"):
            yield DataTable(id="tasks-table")
            yield Static("", id="tasks-hint")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        table = self.query_one("#tasks-table", DataTable)
        table.cursor_type = "row"
        table.show_header = False
        table.add_columns("", "title", "progress", "status", "agent")
        await self.refresh_data()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        """Re-read the task list and repaint every row."""
        try:
            result = await self.client.request(
                "task.list", {"session_id": self.session_filter}
            )
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        tasks = result["tasks"]
        self.store.replace_tasks(tasks)
        table = self.query_one("#tasks-table", DataTable)
        table.clear()
        for row in tasks:
            token = status_token(row.get("status", ""), _STATUS_TOKENS.get(row.get("status", ""), "muted"))
            marker = self._marker(token)
            table.add_row(
                Text(marker, style=style(token)),
                Text(self._title(row), style=style("text")),
                self._progress_bar(row.get("progress") or 0),
                Text(row.get("status", "?"), style=style(token)),
                Text(row.get("agent_id") or "—", style=style("subtle")),
                key=row["id"],
            )
        self.page_note = f"{len(tasks)} total"
        self._redraw_hint(bool(tasks))
        self.on_resize()

    def _marker(self, token: str) -> str:
        g = glyphs()
        if token == "danger":
            return g.fail
        if token in ("success", "info"):
            return g.bullet
        return g.info

    def _title(self, row: dict) -> str:
        return row.get("title") or row.get("id") or "?"

    def _progress_bar(self, progress: float) -> Text:
        """The eight-cell bar: ``━━━━━───`` in the accent and frame tokens."""
        g = glyphs()
        try:
            value = float(progress)
        except (TypeError, ValueError):
            value = 0.0
        filled = max(0, min(_BAR_CELLS, round(value / 100 * _BAR_CELLS)))
        bar = Text()
        bar.append(g.progress_fill * filled, style=style("accent"))
        bar.append(g.progress_track * (_BAR_CELLS - filled), style=style("frame"))
        return bar

    def _redraw_hint(self, has_tasks: bool) -> None:
        g = glyphs()
        line = Text(" ")
        if not has_tasks:
            line.append("no tasks yet — press c to create one", style=style("muted"))
            self._set_hint(line)
            return
        for key, verb in (("enter", " open"), ("c", " new"), ("r", " refresh"), ("b", " back")):
            if line.cell_len > 1:
                line.append(g.sep, style=style("subtle"))
            line.append(f" {key}", style=style("accent", bold=True))
            line.append(f" {verb.strip()} ", style=style("muted"))
        self._set_hint(line)

    def _set_hint(self, line: Text) -> None:
        try:
            self.query_one("#tasks-hint", Static).update(line)
        except Exception:
            pass

    # ── interaction ──────────────────────────────────────────────────────────

    def _open_task(self, task_id: str | None) -> None:
        if not task_id:
            return
        self.agt_app.run_worker(
            self.navigator.navigate("task", task_id=task_id), exclusive=False
        )

    def _cursor_task_id(self) -> str | None:
        try:
            table = self.query_one("#tasks-table", DataTable)
        except Exception:
            return None
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        return key.value if key and key.value else None

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.row_key and event.row_key.value:
            self._open_task(event.row_key.value)

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)
        await self.refresh_data()

    def action_open_task(self) -> None:
        self._open_task(self._cursor_task_id())

    def action_create_task(self) -> None:
        if not self.session_filter:
            self._safe_notify("open a session first to create tasks", "error")
            return
        self.agt_app.run_worker(self._create_task(), exclusive=False)

    async def _create_task(self) -> None:
        title = f"task-{len(self.store.tasks) + 1}"
        try:
            await self.client.request(
                "task.create", {"session_id": self.session_filter, "title": title}
            )
            self.show_notice("success", "task created")
            await self.refresh_data()
        except Exception as exc:
            self._safe_notify(f"task creation failed: {exc}", "error")

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
