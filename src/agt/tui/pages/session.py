"""Session page: the conversation, the composer, and the agents at work (PRD 14.6).

Layout, top to bottom::

    ── session ───────────────────────────────────────── web-refactor · running ──
    ❯ add retry to the queue poll
       and a test for it

    ◆ main · opus-4.8 · 14:02
    I'll start with the poll loop in broker/queue.py.

    ● Read src/agt/broker/queue.py                                    12 ms
      └ 84 lines
    ● Bash pytest tests/broker -q                                      4.1s
      └ 12 passed
    ✾ Worked for 18s

     ● main     root     idle
     ● worker   child    running

    ╭─ web-refactor ──────────────────────────────────────────────── Safe ─╮
    │ ❯ ask, or type / for commands, @ for agents                          │
    ╰─────────────────────────────────────────────────────────────────────╯
     ● Idle · opus-4.8 · ctx 12% ▰▱▱▱▱ · 2 sessions · main*        ? shortcuts

The transcript is rendered by :mod:`agt.tui.transcript`: a narrative of what
was said and done, never raw protocol frames.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical, VerticalScroll
from textual.widgets import Static

from agt.tui.commands import resolve_command
from agt.tui.components.composer import Composer
from agt.tui.pages.base import PageBase
from agt.tui.transcript import Transcript

__all__ = ["SessionPage"]


class SessionPage(PageBase):
    page_name = "session"

    BINDINGS: ClassVar[list] = [
        ("i", "interrupt", "Interrupt root"),
        ("g", "goto_agents", "Agents"),
        ("t", "goto_tasks", "Tasks"),
        ("p", "goto_approvals", "Approvals"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    SessionPage { background: ansi_default; }
    SessionPage #conversation {
        height: 1fr;
        padding: 0 1;
        background: ansi_default;
        scrollbar-size-vertical: 1;
    }
    SessionPage .section { height: 1; padding: 0 1; background: ansi_default; }
    SessionPage #session-tools { height: auto; max-height: 6; }
    SessionPage #session-composer { padding: 0 1; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self.session_id = (params or {}).get("session_id", "")
        self._transcript = Transcript()
        self._seen_messages = 0
        #: How many of the session's messages ``/clear`` has hidden from view.
        #: The runtime store is never touched; this is only where the page
        #: starts drawing, so a refresh cannot resurrect the cleared history.
        self._hidden_messages = 0
        self._worked_seconds = 0.0

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="session-body"):
            with VerticalScroll(id="conversation"):
                yield Static("", id="conversation-text")
            yield Composer(target_label="root agent", id="session-composer")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        await self.refresh_data()

    async def focus_composer(self) -> None:
        """The session page opens with the cursor in the composer."""
        self.query_one("#session-composer", Composer).focus_input()

    def on_resize(self) -> None:
        super().on_resize()
        self._redraw_transcript()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        try:
            result = await self.client.request("session.get", {"session_id": self.session_id})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        session = result["session"]
        agents = result["agents"]
        for agent in agents:
            self.store.agents[agent["id"]] = agent

        self.page_note = f"{session['name']} · {session['status']}"
        await self._update_transcript()
        self._update_composer(session, agents)
        self.refresh_status()

    async def _update_transcript(self) -> None:
        """Load new messages and append them to the narrative."""
        try:
            messages = await self.client.request(
                "session.messages", {"session_id": self.session_id}
            )
        except Exception:
            return
        rows = messages["messages"]
        if len(rows) == self._seen_messages:
            return
        self._transcript.clear()
        for message in rows[self._hidden_messages :]:
            role = message.get("role", "")
            content = message.get("content", "")
            if role == "user":
                self._transcript.add_user(content)
            else:
                agent = message.get("agent_id") or ""
                row = self.store.agents.get(agent) or {}
                self._transcript.add_agent(
                    content, agent=row.get("name") or ("assistant" if role == "assistant" else role)
                )
        self._seen_messages = len(rows)
        self._redraw_transcript()

    def clear_transcript(self) -> None:
        """Hide the session's history from this page (``/clear``).

        Clearing is a view action: the runtime's conversation store is the
        record a session is rebuilt from and is never truncated here, so the
        page remembers how many messages it has hidden and starts drawing after
        them. Otherwise the next ``refresh_data`` would bring the cleared
        transcript straight back.
        """
        self._transcript.clear()
        self._hidden_messages = self._seen_messages
        self._worked_seconds = 0.0
        self._redraw_transcript()

    def _redraw_transcript(self) -> None:
        try:
            widget = self.query_one("#conversation-text", Static)
        except Exception:
            return
        width = max(20, (widget.size.width or self.size.width) - 2)
        rows = self._transcript.render(width)
        if self._worked_seconds:
            from agt.tui.transcript import timing_row

            rows.append(Text(""))
            rows.append(timing_row(self._worked_seconds))
        text = Text()
        for index, row in enumerate(rows):
            if index:
                text.append("\n")
            text.append_text(row)
        widget.update(text)
        try:
            self.query_one("#conversation", VerticalScroll).scroll_end(animate=False)
        except Exception:
            pass

    def _update_composer(self, session: dict, agents: list[dict]) -> None:
        try:
            composer = self.query_one("#session-composer", Composer)
        except Exception:
            return
        composer.set_title(session["name"])
        composer.set_mode(self.store.mode)
        root = session.get("root_agent_id")
        row = self.store.agents.get(root) or {}
        composer.set_target(f"@{row['name']}" if row.get("name") else "root agent")

    # ── interaction ──────────────────────────────────────────────────────────

    def on_composer_submitted(self, event: Composer.Submitted) -> None:
        event.stop()
        self.agt_app.run_worker(self._send_message(event.text), exclusive=False)

    async def _send_message(self, text: str) -> None:
        # A leading "/" is a command for the TUI, never chat for the agent: the
        # composer is the only control surface, so /sessions must not arrive in
        # the transcript as prose. The app settles every command in one place so
        # a handler (which may scope a page to this session) always wins over a
        # bare navigation.
        if resolve_command(text) is not None:
            await self.agt_app.run_slash_command(text)
            return
        try:
            session = await self.client.request("session.get", {"session_id": self.session_id})
            root_agent = session["session"].get("root_agent_id")
            if not root_agent:
                self._safe_notify("session has no root agent", "error")
                return
            content = text
            if text.startswith("@"):
                # explicit addressing: @agent-name rest of message
                head, _, rest = text.partition(" ")
                name = head[1:]
                match = next((a for a in session["agents"] if a["name"] == name), None)
                if match is None:
                    self._safe_notify(f"no agent named {name!r} in this session", "error")
                    return
                root_agent = match["id"]
                content = rest
            await self.client.request(
                "agent.message",
                {"target_agent_id": root_agent, "content": content},
            )
            self._transcript.add_user(content)
            self._seen_messages = 0
            self._redraw_transcript()
        except Exception as exc:
            self._safe_notify(f"message failed: {exc}", "error")

    async def on_runtime_event(self, envelope: dict) -> None:
        """Fold the event into the narrative: tools become rows, not a log."""
        touched = self.store.apply_event(envelope)
        if envelope.get("session_id") != self.session_id:
            return
        if self._absorb_tool_event(envelope):
            self._redraw_transcript()
        if touched:
            await self.refresh_data()

    def _absorb_tool_event(self, envelope: dict) -> bool:
        """Add a tool call to the transcript; ``True`` when a row was added."""
        event_type = envelope.get("event_type", "")
        payload = envelope.get("payload") or {}
        if event_type not in {
            "tool.execution.completed",
            "tool.execution.failed",
            "tool.execution.started",
        }:
            return False
        tool = str(payload.get("tool") or "tool")
        args = payload.get("args")
        summary = ""
        if isinstance(args, dict):
            summary = str(
                args.get("path")
                or args.get("command")
                or args.get("pattern")
                or next(iter(args.values()), "")
            )
        elif args:
            summary = str(args)
        if event_type == "tool.execution.started":
            return False
        ok = event_type == "tool.execution.completed"
        output = ""
        if not ok:
            output = str(payload.get("error") or "failed")
        else:
            rows = payload.get("output_lines")
            if isinstance(rows, list):
                output = "\n".join(str(r) for r in rows[:4])
        self._transcript.add_tool(
            tool,
            summary,
            ok=ok,
            duration_ms=payload.get("duration_ms"),
            output=output,
        )
        return True

    def action_interrupt(self) -> None:
        self.agt_app.run_worker(self._interrupt(), exclusive=False)

    async def _interrupt(self) -> None:
        try:
            session = await self.client.request("session.get", {"session_id": self.session_id})
            root = session["session"].get("root_agent_id")
            if root:
                await self.client.request("agent.interrupt", {"agent_id": root})
                self.show_notice("warning", "interrupt sent to the root agent")
        except Exception as exc:
            self._safe_notify(f"interrupt failed: {exc}", "error")

    def action_goto_agents(self) -> None:
        self.agt_app.run_worker(
            self.navigator.navigate("agents", session_id=self.session_id), exclusive=False
        )

    def action_goto_tasks(self) -> None:
        self.agt_app.run_worker(
            self.navigator.navigate("tasks", session_id=self.session_id), exclusive=False
        )

    def action_goto_approvals(self) -> None:
        self.agt_app.run_worker(self.navigator.navigate("approvals"), exclusive=False)
