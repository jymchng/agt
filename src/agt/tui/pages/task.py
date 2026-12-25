"""Task detail page: one task's identity, its key/value facts and its timeline.

    ── task ─────────────────────────────────────────────────────── running ──
     ◆ refactor auth                           running
       agent        agent_41
       parent       task_0007
       depends on   task_0002, task_0003
       progress     40%
       result       —
       failure reason —

      created 2024-05-01T10:00:00 · started 2024-05-01T10:00:04 · completed —

     x cancel · b back

The heading is the task's title in bold with the accent diamond in front and
its status in the status's own token to the right. The facts below it are
aligned ``label   value`` rows, ``—`` standing in for anything absent, and the
last line is the task's short timeline joined by ``·``. An unknown task id
still paints the heading — ``✗ task not found <task_id>`` — so the page is
never blank.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Static

from agt.tui.formatters import status_token
from agt.tui.pages.base import PageBase
from agt.tui.theme import glyphs, style
from agt.tui.widgets import kv_rows

__all__ = ["TaskPage"]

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


class TaskPage(PageBase):
    """One task: its title, its facts and the timestamps that bracket its life."""

    page_name = "task"

    BINDINGS: ClassVar[list] = [
        ("x", "cancel", "Cancel task"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    TaskPage { background: ansi_default; }
    TaskPage #task-body { height: 1fr; background: ansi_default; }
    TaskPage #task-title { height: auto; padding: 0 1; background: ansi_default; }
    TaskPage #task-detail { height: auto; padding: 0 1; background: ansi_default; }
    TaskPage #task-timeline { height: auto; padding: 0 1; background: ansi_default; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self.task_id = (params or {}).get("task_id", "")

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="task-body"):
            yield Static("", id="task-title")
            yield Static("", id="task-detail")
            yield Static("", id="task-timeline")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        await self.refresh_data()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        """Re-read the task and repaint the heading, the facts and the timeline."""
        try:
            result = await self.client.request("task.get", {"task_id": self.task_id})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            self._show_missing()
            return
        task = result["task"]
        self.store.tasks[task["id"]] = task
        status = task.get("status", "")
        self.page_note = status
        self.on_resize()
        width = max(20, self._width() - 2)
        self._set("#task-title", self._title_line(task, status))
        self._set("#task-detail", self._detail(task, width))
        self._set("#task-timeline", self._timeline(task))

    def _width(self) -> int:
        try:
            return self.size.width or self.app.size.width or 80
        except Exception:
            return 80

    def _set(self, selector: str, renderable: Text) -> None:
        try:
            self.query_one(selector, Static).update(renderable)
        except Exception:
            pass

    def _show_missing(self) -> None:
        """No such task: the heading still says what was asked for, nothing else."""
        g = glyphs()
        self.page_note = ""
        self.on_resize()
        line = Text(" ")
        line.append(g.fail, style=style("danger"))
        line.append(" task not found", style=style("muted"))
        if self.task_id:
            line.append(f" {self.task_id}", style=style("muted"))
        self._set("#task-title", line)
        self._set("#task-detail", Text(""))
        self._set("#task-timeline", Text(""))

    def _title_line(self, task: dict, status: str) -> Text:
        g = glyphs()
        token = status_token(status, _STATUS_TOKENS.get(status, "muted"))
        line = Text(" ")
        line.append(g.diamond, style=style("accent"))
        line.append(f" {task.get('title') or task.get('id', '?')}", style=style("text", bold=True))
        line.append(f"   {status}", style=style(token))
        return line

    def _detail(self, task: dict, width: int) -> Text:
        depends = task.get("depends_on") or []
        if isinstance(depends, (list, tuple)):
            depends_text = ", ".join(str(item) for item in depends)
        else:
            depends_text = str(depends)
        pairs = [
            ("agent", task.get("agent_id") or ""),
            ("parent", task.get("parent_task_id") or ""),
            ("depends on", depends_text),
            ("progress", f"{task.get('progress') or 0:.0f}%"),
            ("result", str(task.get("result") or "")),
            ("failure reason", task.get("failure_reason") or ""),
        ]
        return kv_rows(pairs, width)

    def _timeline(self, task: dict) -> Text:
        g = glyphs()
        line = Text(" ")
        marks = (
            ("created", task.get("created_at")),
            ("started", task.get("started_at")),
            ("completed", task.get("completed_at")),
        )
        for index, (label, value) in enumerate(marks):
            if index:
                line.append(f" {g.sep} ", style=style("subtle"))
            line.append(f" {label} ", style=style("muted"))
            line.append(str(value) if value else "—", style=style("subtle") if not value else style("text"))
        return line

    # ── interaction ──────────────────────────────────────────────────────────

    async def on_runtime_event(self, envelope: dict) -> None:
        payload = envelope.get("payload") or {}
        if payload.get("task_id") == self.task_id:
            self.store.apply_event(envelope)
            await self.refresh_data()

    def action_cancel(self) -> None:
        self.agt_app.run_worker(self._cancel(), exclusive=False)

    async def _cancel(self) -> None:
        try:
            await self.client.request("task.cancel", {"task_id": self.task_id})
            self.show_notice("success", "task cancelled")
            await self.refresh_data()
        except Exception as exc:
            self._safe_notify(f"cancel failed: {exc}", "error")
