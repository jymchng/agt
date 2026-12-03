"""Approvals page: review pending permission requests (PRD 14.12).

    ── approvals ──────────────────────────────────────────── 1 waiting ──
     !  exec                      filesystem   main
        reason: write outside the workspace

     ! Bash("rm -rf build")  ·  category exec  ·  agent main
       reason  write outside the workspace

    y approve · n reject · enter inspect · r refresh · esc back

A request is an attention item, so its marker is ``!`` in the ``warning``
token; the detail pane explains the one selected request in plain words.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import DataTable, Static

from agt.tui.pages.base import PageBase, rule
from agt.tui.theme import glyphs, style
from agt.tui.widgets import kv_rows

__all__ = ["ApprovalsPage"]


def _args_summary(args) -> str:
    """A request's arguments as one short phrase."""
    if isinstance(args, dict):
        for key in ("command", "path", "pattern", "url", "operation"):
            if args.get(key):
                return str(args[key])
        return " ".join(f"{k}={v}" for k, v in list(args.items())[:2])
    return str(args or "")


class ApprovalsPage(PageBase):
    page_name = "approvals"

    BINDINGS: ClassVar[list] = [
        ("enter,space", "inspect", "Inspect"),
        ("y", "approve", "Approve"),
        ("n", "reject", "Reject"),
        ("r", "refresh", "Refresh"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    ApprovalsPage { background: ansi_default; }
    ApprovalsPage #approvals-table {
        height: 1fr; padding: 0 1; background: ansi_default; border: none;
    }
    ApprovalsPage #approval-detail {
        height: auto; max-height: 8; padding: 0 1; background: ansi_default;
    }
    ApprovalsPage #approvals-hint { height: 1; padding: 0 1; background: ansi_default; }
    """

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="approvals-body"):
            yield DataTable(id="approvals-table")
            yield Static(rule("request"), id="approval-detail-head", classes="section")
            yield Static("", id="approval-detail")
            yield Static("", id="approvals-hint")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        table = self.query_one("#approvals-table", DataTable)
        table.cursor_type = "row"
        table.show_header = False
        table.add_columns("", "operation", "category", "agent")
        self._redraw_hint()
        await self.refresh_data()

    async def refresh_data(self) -> None:
        try:
            result = await self.client.request("permission.pending", {})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        requests = result["requests"]
        self.store.replace_approvals(requests)
        table = self.query_one("#approvals-table", DataTable)
        table.clear()
        for row in requests:
            table.add_row(
                Text(glyphs().warn, style=style("warning", bold=True)),
                row.get("operation", "?"),
                Text(row.get("category", "?") or "?", style=style("muted")),
                Text(row.get("agent_id") or "-", style=style("muted")),
                key=row["id"],
            )
        self.page_note = f"{len(requests)} waiting" if requests else ""
        self.on_resize()
        self._update_detail(requests)
        self.refresh_status()

    def _update_detail(self, requests: list[dict]) -> None:
        detail = self.query_one("#approval-detail", Static)
        if not requests:
            detail.update(Text(" no pending approvals", style=style("muted")))
            return
        request_id = self._selected_request()
        row = next((r for r in requests if r["id"] == request_id), requests[0])
        summary = _args_summary(row.get("args"))
        head = Text(" ")
        head.append(glyphs().warn, style=style("warning", bold=True))
        head.append(f" {row.get('operation', '?')}", style=style("text", bold=True))
        if summary:
            head.append(f"({summary})", style=style("accent"))
        body = Text("\n")
        body.append_text(
            kv_rows(
                [
                    ("category", row.get("category") or "—"),
                    ("agent", row.get("agent_id") or "—"),
                    ("session", row.get("session_id") or "—"),
                    ("reason", row.get("reason") or "—"),
                    ("request", row["id"]),
                ],
                max(20, self.size.width - 2),
            )
        )
        detail.update(Text.assemble(head, body))

    def _redraw_hint(self) -> None:
        g = glyphs()
        line = Text(" ")
        for key, verb, last in (
            ("y", " approve", False),
            ("n", " reject", False),
            ("enter", " inspect", False),
            ("r", " refresh", False),
            ("esc", " back", True),
        ):
            line.append(key, style=style("accent", bold=True))
            line.append(verb, style=style("muted"))
            if not last:
                line.append(f" {g.sep} ", style=style("subtle"))
        try:
            self.query_one("#approvals-hint", Static).update(line)
        except Exception:
            pass

    def on_resize(self) -> None:
        super().on_resize()
        try:
            heading = self.query_one("#approval-detail-head", Static)
            heading.update(rule("request", width=heading.size.width or self.size.width))
        except Exception:
            pass

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)
        await self.refresh_data()

    def _selected_request(self) -> str | None:
        table = self.query_one("#approvals-table", DataTable)
        if not table.row_count:
            return None
        key = table.coordinate_to_cell_key(table.cursor_coordinate).row_key
        return key.value if key else None

    def on_data_table_row_highlighted(self, _event: DataTable.RowHighlighted) -> None:
        try:
            self._update_detail(list(self.store.approvals.values()))
        except Exception:
            pass

    def action_inspect(self) -> None:
        request_id = self._selected_request()
        if not request_id:
            return
        row = self.store.approvals.get(request_id)
        if row:
            self._update_detail([row])

    def action_approve(self) -> None:
        self._respond(True)

    def action_reject(self) -> None:
        self._respond(False)

    def _respond(self, approve: bool) -> None:
        request_id = self._selected_request()
        if not request_id:
            self._safe_notify("no request selected", "error")
            return
        self.agt_app.run_worker(self._do_respond(request_id, approve), exclusive=False)

    async def _do_respond(self, request_id: str, approve: bool) -> None:
        try:
            await self.client.request(
                "permission.respond", {"request_id": request_id, "approve": approve}
            )
            self.show_notice("success", f"request {'approved' if approve else 'rejected'}")
            await self.refresh_data()
        except Exception as exc:
            self._safe_notify(f"response failed: {exc}", "error")

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
