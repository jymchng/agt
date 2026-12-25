"""The hub page: every session, grouped by what needs you.

This is Claude Code's agent hub (``claude-code-parity/docs/cc-parity/
agent-hub-research.md``): the fleet view reached with ``/agents`` or Left on an
empty composer, where ``Needs input`` sits above ``Working`` and ``Completed``,
Space peeks at a session without attaching, and Enter opens it.

The model — grouping, counts, row geometry, selection — lives in
:mod:`agt.tui.hub`; this page is paint, data fetching and key wiring.
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Input, Static

from agt.agents.models import ACTIVE_STATUSES
from agt.tui.components.external_imports import ask_external_imports
from agt.tui.components.workspace_trust import WorkspaceTrustDialog
from agt.tui.hub import GROUPS, SESSIONS, Hub, HubGroup, HubSession, counts_line
from agt.tui.pages.base import PageBase
from agt.tui.parts import construct, filtered, list_of, lookup
from agt.tui.theme import glyphs, style

__all__ = ["HubPage"]

#: How long the hint line shows "← for agents" before the waiting count takes
#: over, matching the footer's ten-second courtesy.
HINT_GRACE = 10.0


def _age_seconds(value) -> float:
    """Seconds since *value*, which may be a unix stamp, an ISO string or None."""
    if value is None or value == "":
        return 0.0
    if isinstance(value, (int, float)):
        stamp = float(value)
        # A value that looks like milliseconds (13 digits) is one.
        if stamp > 1e11:
            stamp /= 1000.0
        return max(0.0, time.time() - stamp)
    try:
        from datetime import datetime

        text = str(value).replace("Z", "+00:00")
        return max(0.0, time.time() - datetime.fromisoformat(text).timestamp())
    except Exception:
        return 0.0


class HubPage(PageBase):
    """The fleet view: grouped sessions, peek, dispatch and attention routing."""

    page_name = "hub"

    BINDINGS: ClassVar[list] = [
        ("space", "peek", "Peek"),
        ("alt+up", "previous_group", "Previous group"),
        ("alt+down", "next_group", "Next group"),
        ("ctrl+t", "toggle_pin", "Pin"),
        ("ctrl+x", "stop_or_remove", "Stop"),
        ("ctrl+f", "find", "Find"),
        ("f5", "refresh", "Refresh"),
    ]

    DEFAULT_CSS = """
    HubPage { background: ansi_default; }
    HubPage #hub-counts { height: 1; padding: 0 1; background: ansi_default; }
    HubPage #hub-list { height: 1fr; padding: 0 1; background: ansi_default; }
    HubPage #hub-peek {
        height: auto;
        max-height: 9;
        padding: 0 1;
        border-top: solid #30363d;
        background: ansi_default;
    }
    HubPage #hub-hint { height: 1; padding: 0 1; background: ansi_default; }
    HubPage #hub-input {
        height: 1;
        border: none;
        background: ansi_default;
        padding: 0 1;
    }
    HubPage #hub-input:focus { text-style: reverse; }
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.hub = Hub()
        self._peeking = False
        self._started = time.time()
        self._find = ""

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="hub-body"):
            yield Static("", id="hub-counts")
            yield Static("", id="hub-list")
            yield Static("", id="hub-peek")
            yield Static("", id="hub-hint")
            yield Input(placeholder="describe a task for a new session", id="hub-input")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        self._paint()
        await self.refresh_data()
        self._focus_input()

    def _focus_input(self) -> None:
        try:
            self.query_one("#hub-input", Input).focus()
        except Exception:
            pass

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        try:
            result = await self.client.request("session.list", {})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        rows = [self._to_session(row) for row in result["sessions"]]
        rows = filtered(SESSIONS, rows, list_of(HubSession), rows=result["sessions"])
        self.store.replace_sessions(result["sessions"])
        self.hub.replace(rows)
        if not self.hub.selected:
            self.hub.select(self.hub.first_row_id())
        self._paint()

    def _to_session(self, row: dict) -> HubSession:
        status = str(row.get("status") or "completed")
        state = {
            "running": "working",
            "active": "working",
            "idle": "completed",
            "completed": "completed",
            "terminated": "stopped",
            "archived": "stopped",
            "failed": "failed",
        }.get(status, "completed")
        # A session whose own state says it is waiting on the user outranks the
        # coarser process status: that is what the group is *for*.
        if row.get("needs_input"):
            state = "needs_input"
        if row.get("pull_request"):
            state = "review"
        return HubSession(
            id=str(row.get("id") or ""),
            name=str(row.get("name") or ""),
            state=state,
            activity=str(row.get("activity") or row.get("last_activity") or ""),
            age=_age_seconds(row.get("updated_at") or row.get("last_active_at")),
            agents=self._agent_count(str(row.get("id") or "")),
            color=str(row.get("color") or ""),
            pull=str(row.get("pull_request") or ""),
        )

    def _agent_count(self, session_id: str) -> int:
        return sum(
            1
            for agent in self.store.agents.values()
            if agent.get("session_id") == session_id
            and agent.get("status") in ACTIVE_STATUSES
        )

    # ── paint ────────────────────────────────────────────────────────────────

    def _paint(self) -> None:
        width = max(20, self.size.width)
        try:
            self.query_one("#hub-counts", Static).update(
                Text(counts_line(self.hub.sessions), style=style("subtle"))
            )
        except Exception:
            return
        rows = self.hub.rows()
        lines: list[Text] = []
        seen: set[str] = set()
        for title, session in rows:
            if session is None:
                if title in seen:
                    continue
                seen.add(title)
                group = next((g for g in self.hub.groups() if g[0] == title), (title, []))
                lines.append(self.hub.header_text(title, len(group[1]), width))
                if not group[1]:
                    blurb = lookup(GROUPS, title, HubGroup(0), HubGroup).blurb
                    if blurb:
                        lines.append(Text(f"  {blurb}", style=style("subtle")))
                continue
            lines.append(self.hub.row_text(session, width))
        if not lines:
            lines = [
                Text("Nothing is running yet.", style=style("text")),
                Text(
                    "Describe a task below to start a session; it keeps working "
                    "when you leave.",
                    style=style("subtle"),
                ),
            ]
        try:
            self.query_one("#hub-list", Static).update(Text("\n").join(lines))
        except Exception:
            pass
        self._paint_peek(width)
        self._paint_hint()
        self.page_note = counts_line(self.hub.sessions)

    def _paint_peek(self, width: int) -> None:
        try:
            peek = self.query_one("#hub-peek", Static)
        except Exception:
            return
        session = self.hub.selected_session()
        if not self._peeking or session is None:
            peek.update(Text(""))
            peek.styles.display = "none"
            return
        peek.styles.display = "block"
        g = glyphs()
        header = Text()
        header.append(f"{g.diamond} ", style=style("agent"))
        header.append(session.name, style=style("text", bold=True))
        header.append(f"  {session.activity_text()}", style=style("muted"))
        body = [header]
        if session.agents:
            body.append(
                Text(f"  {session.agents} agent(s) live", style=style("subtle"))
            )
        body.append(
            Text(
                "  enter attach · r reply · a approve · s skip · esc close",
                style=style("subtle"),
            )
        )
        peek.update(Text("\n").join(body))

    def _paint_hint(self) -> None:
        g = glyphs()
        line = Text(" ")
        for key, label in (
            ("enter", "open"),
            ("space", "peek"),
            ("tab", "agent"),
            ("ctrl+x", "stop"),
            ("?", "shortcuts"),
        ):
            line.append(key, style=style("accent", bold=True))
            line.append(f" {label} ", style=style("muted"))
            line.append(g.sep, style=style("subtle"))
        waiting = sum(1 for s in self.hub.sessions if s.needs_you)
        if waiting:
            line.append(f" {waiting} need you", style=style("warning"))
        elif time.time() - self._started < HINT_GRACE:
            line.append(" ← for agents", style=style("subtle"))
        try:
            self.query_one("#hub-hint", Static).update(line)
        except Exception:
            pass

    # ── interaction ──────────────────────────────────────────────────────────

    def on_key(self, event) -> None:
        """Arrows move the cursor; the input keeps every other key.

        The hub has no table widget, so the cursor is the model's, and the
        arrows must work while the composer has focus — otherwise the user has
        to leave the input to look around.
        """
        key = getattr(event, "key", "")
        if key in ("up", "down", "pageup", "pagedown", "home", "end"):
            step = {"up": -1, "down": 1, "pageup": -8, "pagedown": 8}.get(key, 0)
            if key == "home":
                self.hub.select(self.hub.first_row_id())
            elif key == "end":
                rows = [r.id for _t, r in self.hub.rows() if r is not None]
                if rows:
                    self.hub.select(rows[-1])
            else:
                self.hub.move(step)
            self._paint()
            event.stop()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "hub-input":
            return
        text = event.value.strip()
        if not text:
            # Enter on an empty input opens the selected row, as the hub does.
            self.agt_app.run_worker(self._open_selected(), exclusive=False)
            return
        if self._find:
            self._find = text
            self._paint()
            return
        self.agt_app.run_worker(self._dispatch(text), exclusive=False)

    async def _dispatch(self, text: str) -> None:
        """``!cmd`` is a shell job; anything else starts a session."""
        if text.startswith("!"):
            await self._dispatch_shell(text[1:].strip())
            return
        if len(text) < 4:
            self._safe_notify("a task needs at least four characters", "warning")
            return
        try:
            workspace_path = str(Path.cwd().resolve())
            payload = {"name": text[:40], "workspace_path": workspace_path}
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
            # Before the task: its first request already carries the instructions.
            await ask_external_imports(self.agt_app, self.client, session_id=session["id"])
            self.show_notice("success", f"started {session['name']}")
            try:
                await self.client.request(
                    "turn.submit",
                    {"session_id": session["id"], "prompt": text},
                )
            except Exception as exc:
                # The session exists; say that the prompt did not land rather
                # than pretending the whole dispatch failed.
                self._safe_notify(f"session started but the task was not sent: {exc}", "warning")
            self.query_one("#hub-input", Input).value = ""
            await self.refresh_data()
            self.hub.select(session["id"])
            self._paint()
        except Exception as exc:
            self._safe_notify(f"dispatch failed: {exc}", "error")

    async def _dispatch_shell(self, command: str) -> None:
        if not command:
            return
        try:
            result = await self.client.request(
                "process.start", {"command": command, "session_id": None}
            )
            self.show_notice("success", f"shell job {result.get('process_id', 'started')}")
            self.query_one("#hub-input", Input).value = ""
        except Exception as exc:
            self._safe_notify(f"shell job failed: {exc}", "error")

    async def _open_selected(self) -> None:
        session = self.hub.selected_session()
        if session is None:
            # The cursor is on a group header: fold or unfold it.
            for title, _rows in self.hub.groups():
                if f"group:{title}" == self.hub.selected:
                    self.hub.toggle_collapse(title)
                    self._paint()
                    return
            return
        if session.state in ("completed", "stopped"):
            try:
                await self.client.request("session.resume", {"session_id": session.id})
            except Exception:
                pass
        await self.navigator.navigate("session", session_id=session.id)

    def action_peek(self) -> None:
        self._peeking = not self._peeking
        self._paint()

    def action_previous_group(self) -> None:
        self.hub.select_group(-1)
        self._paint()

    def action_next_group(self) -> None:
        self.hub.select_group(1)
        self._paint()

    def action_toggle_pin(self) -> None:
        session = self.hub.selected_session()
        if session is None:
            return
        pinned = self.hub.toggle_pin(session.id)
        self.show_notice("info", f"{'pinned' if pinned else 'unpinned'} {session.name}")
        self._paint()

    def action_stop_or_remove(self) -> None:
        session = self.hub.selected_session()
        if session is None:
            return
        self.agt_app.run_worker(self._stop(session), exclusive=False)

    async def _stop(self, session: HubSession) -> None:
        request = "session.archive" if session.state in ("completed", "stopped") else "session.terminate"
        try:
            await self.client.request(request, {"session_id": session.id})
            self.show_notice("success", f"{request.split('.')[-1]}d {session.name}")
            await self.refresh_data()
        except Exception as exc:
            self._safe_notify(f"{request} failed: {exc}", "error")

    def action_find(self) -> None:
        self._find = "find: "
        try:
            entry = self.query_one("#hub-input", Input)
            entry.value = ""
            entry.placeholder = "find by name…"
            entry.focus()
        except Exception:
            pass

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "hub-input":
            return
        if not self._find and not event.value:
            return
        query = event.value.strip().lower()
        if not query:
            self.hub.grouped = True
        self._paint()

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)
        await self.refresh_data()

    def on_resize(self) -> None:
        super().on_resize()
        self._paint()
