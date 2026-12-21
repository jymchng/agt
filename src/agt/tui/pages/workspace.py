"""Workspace page: workspaces, their active worktrees and git detail (PRD 14.11).

    ── workspace ────────────────────────────────────────────────────── main ──
     ── workspaces ────────────────────────────────────────────── 2 total ────
     ▸ agt                    /srv/code/agt
     ▸ scratch                /tmp/scratch
     ── worktrees ─────────────────────────────────────────── 1 active ──────
     feature/tui    agent-3f2a   /srv/code/agt/.worktrees/tui
     ── detail ──────────────────────────────────────────── ws_9f2c ─────────
     ◆ workspace.diff
     ◆ notes.txt untracked
           @@ -0,0 +1,2 @@
       1 + first line
       2 + second line
     ◆ README.md
       1   demo
       2 - old line
       2 + new line
     ...
     enter diff · s status · l log · r refresh · esc back

The two tables are selection sources: picking a workspace in the upper table
reloads the worktree list for it, and the worktree cursor decides which path
``enter``/``s``/``l`` ask the runtime about. The detail pane below renders the
reply: a ``workspace.diff`` body goes through :func:`agt.tui.diff.render_diff`,
so it arrives numbered, banded and word-emphasised (REND-08) rather than as raw
``+``/``-`` lines; ``workspace.status`` and ``workspace.log`` are plain lines,
additions in the success token and removals in danger.

An untracked file is part of that reply (STANCE-08): the daemon synthesises its
addition diff, flags it in ``files[].untracked``, and this page hands those
paths to the renderer, so the file's header row carries the ``untracked`` badge
the reference shows. A diff the daemon had to cut, or one with more untracked
files than its cap, ends with a note saying so — a partial answer is never drawn
as a complete one.
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from agt.tui.diff import render_diff
from agt.tui.pages.base import PageBase, rule
from agt.tui.theme import glyphs, style
from agt.tui.widgets import fit

__all__ = ["WorkspacePage"]

_EMPTY_DIFF = " select a worktree to see its diff"


def _untracked_paths(result: dict) -> set[str]:
    """The paths ``workspace.diff`` flagged as untracked, for the badge.

    ``files[].untracked`` is the daemon's answer (``DiffResult.to_dict``), so a
    renderer badges exactly the files git has never seen — and nothing when an
    older daemon answers without ``files`` at all.
    """
    return {
        str(entry.get("path") or "")
        for entry in (result or {}).get("files") or []
        if isinstance(entry, dict) and entry.get("untracked") and entry.get("path")
    }


def _diff_notes(result: dict) -> str:
    """The closing note for a diff reply: what was cut, never just silence.

    A truncated diff and a diff with more untracked files than the cap are both
    *partial* answers; a page that drew them as complete would let a reader
    believe they had seen every change.
    """
    notes: list[str] = []
    omitted = int((result or {}).get("untracked_omitted") or 0)
    if omitted:
        notes.append(f"{omitted} more untracked file(s) not shown")
    if (result or {}).get("truncated"):
        notes.append("diff truncated by the daemon's size cap")
    return "; ".join(notes)


def _commit_line(entry: dict) -> str:
    """One commit as ``abc1234  2026-12-21  Jane Doe  subject``."""
    stamp = entry.get("timestamp")
    when = ""
    if stamp is not None:
        try:
            when = datetime.fromtimestamp(int(stamp)).strftime("%Y-%m-%d")
        except (TypeError, ValueError, OSError, OverflowError):
            when = ""
    return "  ".join(
        part
        for part in (
            str(entry.get("hash") or ""),
            when,
            str(entry.get("author") or ""),
            str(entry.get("subject") or ""),
        )
        if part
    )


class WorkspacePage(PageBase):
    """Workspace list, active worktrees, and the git reply for the selection."""

    page_name = "workspace"

    BINDINGS: ClassVar[list] = [
        ("enter", "show_diff", "Diff"),
        ("s", "status", "Git status"),
        ("l", "log", "Log"),
        ("r", "refresh", "Refresh"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    WorkspacePage { background: ansi_default; }
    WorkspacePage #workspace-body { height: 1fr; background: ansi_default; }
    WorkspacePage .section { height: 1; color: $text-muted; background: ansi_default; }
    WorkspacePage #workspaces-table {
        height: 1fr;
        padding: 0 1;
        background: ansi_default;
        border: none;
    }
    WorkspacePage #worktrees-table {
        height: 1fr;
        padding: 0 1;
        background: ansi_default;
        border: none;
    }
    WorkspacePage #workspace-detail {
        height: 1fr;
        padding: 0 1;
        background: ansi_default;
    }
    WorkspacePage #workspace-hint { height: 1; padding: 0 1; background: ansi_default; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self.workspace_id: str | None = (params or {}).get("workspace_id")
        self._workspaces: list[dict] = []
        self._worktrees: list[dict] = []

    # ── chrome ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="workspace-body"):
            yield Static("", id="workspaces-heading", classes="section")
            yield DataTable(id="workspaces-table")
            yield Static("", id="worktrees-heading", classes="section")
            yield DataTable(id="worktrees-table")
            yield Static("", id="detail-heading", classes="section")
            yield Static(Text(_EMPTY_DIFF, style=style("muted")), id="workspace-detail", markup=False)
            yield Static("", id="workspace-hint")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        workspaces = self.query_one("#workspaces-table", DataTable)
        workspaces.cursor_type = "row"
        workspaces.show_header = False
        workspaces.add_columns("", "name", "path")
        worktrees = self.query_one("#worktrees-table", DataTable)
        worktrees.cursor_type = "row"
        worktrees.show_header = False
        worktrees.add_columns("branch", "agent", "path")
        self._redraw_hint()
        await self.refresh_data()

    def _width(self) -> int:
        try:
            return self.query_one("#workspace-body", Vertical).size.width or self.size.width
        except Exception:
            return 80

    def on_resize(self) -> None:
        super().on_resize()
        width = self._width()
        self._set_section(
            "workspaces-heading",
            "workspaces",
            width,
            note=f"{len(self._workspaces)} total" if self._workspaces else "",
        )
        self._set_section(
            "worktrees-heading", "worktrees", width, note=f"{len(self._worktrees)} active"
        )
        self._set_section(
            "detail-heading", "detail", width, note=self.workspace_id or "no selection"
        )

    def _set_section(self, widget_id: str, title: str, width: int, *, note: str = "") -> None:
        try:
            self.query_one(f"#{widget_id}", Static).update(rule(title, width=width, note=note))
        except Exception:
            pass

    def _redraw_hint(self) -> None:
        g = glyphs()
        line = Text(" ")
        for index, (key, label) in enumerate(
            (("enter", "diff"), ("s", "status"), ("l", "log"), ("r", "refresh"), ("esc", "back"))
        ):
            if index:
                line.append(g.sep, style=style("subtle"))
            line.append(f" {key}", style=style("accent", bold=True))
            line.append(f" {label} ", style=style("muted"))
        try:
            self.query_one("#workspace-hint", Static).update(line)
        except Exception:
            pass

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        """Fill both tables from the runtime, then redraw the headings."""
        try:
            result = await self.client.request("workspace.list", {})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        workspaces = result["workspaces"]
        self._workspaces = list(workspaces)
        g = glyphs()
        table = self.query_one("#workspaces-table", DataTable)
        table.clear()
        for row in workspaces:
            table.add_row(
                Text(g.folder, style=style("accent")),
                row["name"],
                Text(row["path"], style=style("muted")),
                key=row["id"],
            )
        if self.workspace_id is None and workspaces:
            self.workspace_id = workspaces[0]["id"]
        self.page_note = self._selected_workspace_name()

        self._worktrees = []
        worktree_table = self.query_one("#worktrees-table", DataTable)
        worktree_table.clear()
        if self.workspace_id:
            try:
                reply = await self.client.request(
                    "workspace.worktrees", {"workspace_id": self.workspace_id}
                )
                for row in reply["worktrees"]:
                    if row.get("status") != "active":
                        continue
                    self._worktrees.append(row)
                    worktree_table.add_row(
                        row.get("branch") or "—",
                        row.get("agent_id") or "—",
                        Text(row["path"], style=style("muted")),
                        key=row["path"],
                    )
            except Exception:
                pass

        self.on_resize()
        self.refresh_status()

    def _selected_workspace_name(self) -> str:
        """The selected workspace's name for the title rule; ``""`` when none."""
        for row in self._workspaces:
            if row.get("id") == self.workspace_id:
                return str(row.get("name") or "")
        return ""

    # ── interaction ──────────────────────────────────────────────────────────

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        if event.data_table.id != "workspaces-table":
            return
        if event.row_key is None or not event.row_key.value:
            return
        self.workspace_id = event.row_key.value
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)

    def _selected_worktree_path(self) -> str | None:
        try:
            table = self.query_one("#worktrees-table", DataTable)
        except Exception:
            return None
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        return key.value if key else None

    def action_show_diff(self) -> None:
        self.agt_app.run_worker(self._show("workspace.diff"), exclusive=False)

    def action_status(self) -> None:
        self.agt_app.run_worker(self._show("workspace.status"), exclusive=False)

    def action_log(self) -> None:
        self.agt_app.run_worker(self._show("workspace.log"), exclusive=False)

    async def _show(self, request_type: str) -> None:
        """Render the runtime's reply for the selected worktree into the detail pane."""
        path = self._selected_worktree_path()
        if not path:
            self._safe_notify("select a worktree first", "error")
            return
        try:
            result = await self.client.request(request_type, {"path": path})
        except Exception as exc:
            self._safe_notify(f"{request_type} failed: {exc}", "error")
            return
        if request_type == "workspace.diff":
            data = result.get("diff")
        else:
            data = result.get("log") or result.get("status")
        body = Text()
        header = Text()
        header.append(f"{glyphs().diamond} {request_type}", style=style("accent", bold=True))
        header.append(f"  {fit(path, max(8, self._width() - len(request_type) - 4))}", style=style("muted"))
        body.append_text(header)
        body.append("\n")
        if request_type == "workspace.log" and isinstance(data, list):
            # The daemon returns commit dicts; str(list) drew a Python repr.
            text = "\n".join(
                _commit_line(entry) if isinstance(entry, dict) else str(entry)
                for entry in data
            )
        else:
            text = str(data or "")
        width = max(20, self._width() - 2)
        if request_type == "workspace.diff":
            # REND-08: a diff is numbered, banded and word-emphasised rather
            # than printed as raw `+`/`-` lines. `tool_execution._result_rows`
            # uses the same renderer for an edit result. STANCE-08: the files
            # the daemon flagged as untracked get the `untracked` badge on their
            # header row, from `files[].untracked` — the badge is data, not a
            # guess at git's headers (a staged new file has `new file mode` too).
            rows = render_diff(text, width, untracked=_untracked_paths(result))
            if rows:
                body.append_text(Text("\n").join(rows))
                body.append("\n")
            else:
                body.append(_EMPTY_DIFF, style=style("muted"))
            notes = _diff_notes(result)
            if notes:
                body.append(f" {glyphs().ellipsis} {notes}", style=style("warning"))
            try:
                self.query_one("#workspace-detail", Static).update(body)
            except Exception:
                pass
            return
        lines = text.splitlines()
        if not lines:
            body.append(_EMPTY_DIFF, style=style("muted"))
        for line in lines:
            if line.startswith("+"):
                token = "success"
            elif line.startswith("-"):
                token = "danger"
            else:
                token = "muted"
            body.append(fit(line, width), style=style(token))
            body.append("\n")
        try:
            self.query_one("#workspace-detail", Static).update(body)
        except Exception:
            pass

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
