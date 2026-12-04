"""Session page: the conversation and the composer, drawn like OpenCode (PRD 14.6).

Layout, top to bottom::

     One-line repo explanation     +

      ┃
      ┃  explain what this repo does in one line
      ┃

         + 6 commands, 7 thoughts

         /tmp/craft-rewrite is a multi-client, session-oriented AI coding-agent
         platform: a persistent daemon-hosted agent runtime.

         Build · gpt-6-luna · 22.8s · 123.8 tok/s

      ┃
      ┃
      ┃
      ┃  Safe · gpt-6-luna · high
      ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
      /tmp/craft-rewrite                      17.0K (8%)  ? for shortcuts

The top row is the session's title with the new-session mark, the transcript is
rendered by :mod:`agt.tui.transcript`, and the composer is the only control
surface.
"""

from __future__ import annotations

from typing import ClassVar

from rich.cells import cell_len
from rich.text import Text
from textual.containers import Vertical, VerticalScroll
from textual.widgets import Static

from agt.tui.commands import resolve_command
from agt.tui.components.composer import Composer
from agt.tui.pages.base import PageBase
from agt.tui.theme import glyphs, style
from agt.tui.transcript import Transcript

__all__ = ["SessionPage"]

#: Where the session title starts: the reference draws it in column 3, level
#: with the composer's heavy gutter rather than flush against the edge.
TITLE_INDENT = 2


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
        padding: 1 1 0 2;
        background: ansi_default;
        scrollbar-size-vertical: 1;
    }
    SessionPage .section { height: 1; padding: 0 1; background: ansi_default; }
    SessionPage #session-tools { height: auto; max-height: 6; }
    /* Two columns of margin and none on the right: the reference's heavy bar
       sits in column 3, and its bottom edge runs all the way to the last
       column, which a right inset would cut short. */
    SessionPage #session-composer { padding: 0 0 0 2; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self.session_id = (params or {}).get("session_id", "")
        self._transcript = Transcript()
        self._seen_messages = 0
        #: How many leading messages ``/clear`` has hidden from this view.
        self._hidden_messages = 0
        self._title = ""
        self._status = ""

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="session-body"):
            with VerticalScroll(id="conversation"):
                yield Static("", id="conversation-text")
            yield Composer(target_label="root agent", id="session-composer")
        yield from self.compose_dock()

    def title_row(self) -> Text:
        """`` One-line repo explanation     +``: the session's name, and nothing else.

        The reference's first row is the session title with a ``+`` at the far
        right; the status word the page used to append (``· running``) is not
        part of it, and a title that will not fit is cut rather than wrapped so
        the row stays one line tall.
        """
        g = glyphs()
        try:
            width = self.size.width or self.app.size.width
        except Exception:
            width = 80
        name = self._title or "session"
        row = Text(no_wrap=True, overflow="crop")
        # The reference indents the title to column 3, level with the
        # composer's gutter two rows below it.
        row.append(" " * TITLE_INDENT)
        room = max(1, width - TITLE_INDENT - 3)
        if cell_len(name) > room:
            name = name[: max(1, room - 1)].rstrip() + g.ellipsis
        row.append(name, style=style("text"))
        row.append(" " * max(2, width - TITLE_INDENT - cell_len(name) - 2))
        row.append(g.plus, style=style("muted"))
        row.append(" ")
        return row

    async def on_mount(self) -> None:
        self.publish_session(self.session_id)
        await self.refresh_data()

    @property
    def composer(self):
        """The page's composer (the Claude Code keys act on it)."""
        return self.query_one("#session-composer", Composer)

    async def focus_composer(self) -> None:
        """The session page opens with the cursor in the composer."""
        self.composer.focus_input()

    def on_resize(self) -> None:
        super().on_resize()
        self._redraw_title()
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

        self._title = str(session["name"])
        self._status = str(session["status"])
        # The footer's pill names the mode this session will send with; the
        # daemon owns it, so it is read rather than remembered.
        await self._publish_mode()
        self.page_note = ""
        self._redraw_title()
        await self._update_transcript()
        self._update_composer(session, agents)
        self.refresh_status()

    async def _publish_mode(self) -> None:
        """Read the session's permission mode and hand it to the footer."""
        if not self.session_id:
            return
        try:
            result = await self.client.request(
                "session.mode", {"session_id": self.session_id}
            )
        except Exception:
            self.publish_mode("")
            return
        self.publish_mode(str(result.get("mode") or ""))

    def _redraw_title(self) -> None:
        try:
            self.query_one("#page-title", Static).update(self.title_row())
        except Exception:
            return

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
                    content,
                    agent=row.get("name") or ("assistant" if role == "assistant" else role),
                    mode=self.store.mode,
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
        # The transcript is laid out at the pane's full width: an echoed user
        # message must line up, bar for bar, with the composer below it.
        width = max(20, widget.size.width or self.size.width)
        rows = self._transcript.render(width)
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
        """Name the mode and the model the next message will be sent with.

        The model comes from the session's root agent: it is the one that will
        answer, so it is the truthful thing for the metadata row to say. When
        the agent has no model yet the field is left out rather than guessed.
        """
        try:
            composer = self.query_one("#session-composer", Composer)
        except Exception:
            return
        composer.set_mode(self.store.mode)
        root = session.get("root_agent_id")
        row = next((a for a in agents if a.get("id") == root), {})
        composer.set_model(str(row.get("model") or ""))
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
            thoughts=int(payload.get("thoughts") or 0),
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
