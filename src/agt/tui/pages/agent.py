"""Agent page: inspection and direct control of one agent (PRD 14.8).

Layout, top to bottom::

    ── agent ───────────────────────────────────────── main · running ──
     ◆ main  root · running

     id         agt_4f11
     session    web-refactor
     model      opus-4.8
     process    4821 (running)
     restarts   0
     heartbeat  14:02:11
     worktree   /tmp/agt/web-refactor

    ❯ add retry to the queue poll
    ◆ main · opus-4.8 · 14:02
    I'll start with the poll loop in broker/queue.py.
    · process output · 3 lines

    ── children ──────────────────────────────────────────── 1 total ──
     ● worker   child    running

      ┃
      ┃  Ask anything… "Fix broken tests"
      ┃
      ┃  Safe · opus-4.8
      ╹▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀▀
      /tmp/craft-rewrite             17.0K (8%)  ? for shortcuts
                                                                  0.1.0

The composer is the same OpenCode frame the session page draws (see
:mod:`agt.tui.components.composer`), and the footer the same two rows
(:mod:`agt.tui.statusline`).

The metadata block is :func:`agt.tui.widgets.kv_rows`; the conversation is a
:class:`agt.tui.transcript.Transcript` rendered into a scrolling :class:`Static`,
so history of any length stays readable and scrolls to the newest row.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical, VerticalScroll
from textual.widgets import DataTable, Static

from agt.tui.commands import resolve_command
from agt.tui.components.composer import Composer
from agt.tui.formatters import status_token
from agt.tui.items import fill_transcript
from agt.tui.mentions import route_mention, unknown_mention_at_start
from agt.tui.pages.base import PageBase, rule
from agt.tui.parts import construct
from agt.tui.theme import glyphs, style
from agt.tui.transcript import Transcript
from agt.tui.widgets import kv_rows

__all__ = ["AgentPage"]

_STATUS_TOKENS = {
    "running": "success",
    "active": "success",
    "idle": "info",
    "starting": "info",
    "created": "muted",
    "waiting": "warning",
    "blocked": "warning",
    "completed": "success",
    "failed": "danger",
    "terminated": "muted",
    "interrupted": "warning",
}

#: How many trailing process-output lines the conversation shows.
_OUTPUT_LINES = 10


def _heartbeat_text(value: object) -> str:
    """A heartbeat as ``HH:MM:SS`` when it is an ISO timestamp, else as given."""
    text = str(value or "")
    if not text:
        return ""
    if len(text) >= 19 and text[10] == "T":
        return text[11:19]
    return text


def _marker(status: str) -> tuple[str, str]:
    """The (glyph, token) pair a status is drawn with."""
    token = status_token(status, _STATUS_TOKENS.get(status, "muted"))
    g = glyphs()
    if token == "danger":
        return g.fail, token
    if token == "warning":
        return g.warn, token
    if token in ("success", "info"):
        return g.bullet, token
    return g.info, token


class AgentPage(PageBase):
    """One agent: its metadata, its conversation, its children, its composer."""

    page_name = "agent"

    BINDINGS: ClassVar[list] = [
        ("i", "interrupt", "Interrupt"),
        ("r", "resume", "Resume"),
        ("x", "terminate", "Terminate"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    AgentPage { background: ansi_default; }
    AgentPage #agent-body { height: 1fr; background: ansi_default; }
    AgentPage #agent-meta { height: auto; padding: 1 1 0 1; background: ansi_default; }
    AgentPage #agent-process { height: auto; padding: 0 1 1 1; background: ansi_default; }
    AgentPage #agent-conversation {
        height: 1fr;
        padding: 0 1;
        background: ansi_default;
        scrollbar-size-vertical: 0;
    }
    AgentPage #agent-conversation-text { height: auto; background: ansi_default; }
    AgentPage .section { height: 1; padding: 0 1; background: ansi_default; }
    AgentPage #agent-children {
        height: auto;
        max-height: 6;
        padding: 0 1;
        background: ansi_default;
        border: none;
    }
    AgentPage #agent-children:focus { text-style: reverse; }
    AgentPage #agent-error { height: auto; padding: 0 1; background: ansi_default; }
    AgentPage #agent-composer { padding: 0 0 0 2; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self.agent_id = (params or {}).get("agent_id", "")
        self.session_id = ""
        self._transcript = Transcript()
        self._agent: dict = {}
        self._process: dict = {}
        self._context_info: dict = {}
        self._children: list[dict] = []
        #: Messages ``/clear`` has hidden; the runtime store is never truncated.
        self._hidden_messages = 0
        #: How many messages the last refresh loaded, so ``/clear`` knows where
        #: to start hiding from.
        self._message_count = 0

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="agent-body"):
            yield Static("", id="agent-meta")
            yield Static("", id="agent-process")
            with VerticalScroll(id="agent-conversation"):
                yield Static("", id="agent-conversation-text")
            yield Static(rule("children", width=0), id="agent-children-head", classes="section")
            yield DataTable(id="agent-children")
            yield Static("", id="agent-error")
            yield construct("tui.composer", Composer, target_label="this agent", id="agent-composer")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        table = self.query_one("#agent-children", DataTable)
        table.cursor_type = "row"
        table.show_header = False
        table.add_columns("", "name", "role", "status")
        await self.refresh_data()

    @property
    def composer(self):
        """The page's composer (the Claude Code keys act on it)."""
        return self.query_one(Composer)

    async def focus_composer(self) -> None:
        """The agent page opens with the cursor in the composer."""
        self.composer.focus_input()

    def on_resize(self) -> None:
        super().on_resize()
        self._redraw_headings()
        self._redraw_meta()
        self._redraw_process()
        self._redraw_transcript()

    def _redraw_headings(self) -> None:
        try:
            heading = self.query_one("#agent-children-head", Static)
            heading.update(
                rule(
                    "children",
                    width=heading.size.width or self.size.width,
                    note=f"{len(self._children)} total",
                )
            )
        except Exception:
            pass

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        try:
            result = await self.client.request("agent.get", {"agent_id": self.agent_id})
            agent = result["agent"]
            self.session_id = agent.get("session_id") or self.session_id
            self.publish_session(self.session_id)
            self.agt_app.set_session_model(self.session_id, result.get("model") or {})
            # The turn engine records the conversation as *items*; the older
            # ``session.messages`` table only holds what the agent inbox wrote,
            # so a page built from it shows the prompt and never the answer.
            items = await self.client.request(
                "items.list", {"session_id": agent["session_id"]}
            )
            output = await self.client.request(
                "agent.output", {"agent_id": self.agent_id, "limit": 20}
            )
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            self._show_error(f"runtime unreachable: {exc}")
            return

        self._show_error("")
        self._agent = agent
        self._process = result.get("process") or {}
        self._context_info = result.get("context") or {}
        self._children = result.get("children", []) or []
        # The page is addressed by agent id alone, so remember which session the
        # agent belongs to before anything tries to enumerate its siblings.
        self.session_id = agent.get("session_id") or ""
        self.store.agents[agent["id"]] = agent

        self.page_note = agent["status"]
        await self._feed_composer(agent)
        self.on_resize()
        self._fill_conversation(items.get("items") or [], output.get("output") or [])
        self._fill_children()
        self.refresh_status()

    async def _feed_composer(self, agent: dict) -> None:
        """Tell the composer what an ``@`` may name on this page.

        Addressing a sibling subagent is the point of ``@`` here, so the popup
        needs the session's agent names before the user types one. The file half
        walks the same workspace the session page does; a failure leaves agents
        only rather than guessing a directory.
        """
        try:
            composer = self.query_one("#agent-composer", Composer)
        except Exception:
            return
        agents: list[dict] = []
        workspace = ""
        try:
            session_id = self.session_id or str(agent.get("session_id") or "")
            if session_id:
                siblings = await self.client.request("session.get", {"session_id": session_id})
                agents = siblings.get("agents", []) or []
                summary = siblings.get("session") or {}
                workspace_id = str(summary.get("workspace_id") or "")
                if workspace_id:
                    found = await self.client.request("workspace.list", {})
                    for row in found.get("workspaces", []):
                        if str(row.get("id")) == workspace_id:
                            workspace = str(row.get("path") or "")
                            break
        except Exception:
            agents = agents or []
        composer.set_mention_sources(agents, workspace)

    def _redraw_meta(self) -> None:
        """``◆ main  root · running`` — the page's one-line identity.

        The id rides on a second, ``subtle`` line so nothing is lost when the
        page is deep-linked, while the identity line keeps its shape.
        """
        if not self._agent:
            return
        agent = self._agent
        status = agent.get("status", "")
        token = status_token(status, _STATUS_TOKENS.get(status, "muted"))
        line = Text()
        line.append(f"{glyphs().diamond} ", style=style("accent"))
        line.append(agent.get("name", "agent"), style=style("text", bold=True))
        line.append(f"  {agent.get('role') or 'agent'}", style=style("muted"))
        line.append(f" {glyphs().sep} ", style=style("subtle"))
        line.append(status or "unknown", style=style(token))
        line.append("\n")
        line.append(f"  {agent.get('id', '')}", style=style("subtle"))
        try:
            self.query_one("#agent-meta", Static).update(line)
        except Exception:
            pass

    def _redraw_process(self) -> None:
        """The ``label  value`` block: ids, process, heartbeat and worktree."""
        if not self._agent:
            return
        agent = self._agent
        process = self._process
        try:
            widget = self.query_one("#agent-process", Static)
        except Exception:
            return
        width = widget.size.width or self.size.width or 80
        pids = process.get("os_pid")
        status = process.get("status") or "n/a"
        rows = [
            ("id", agent.get("id") or ""),
            ("session", agent.get("session_id") or ""),
            ("model", agent.get("model") or ""),
            ("process", f"{pids if pids is not None else '—'} ({status})"),
            ("restarts", str(process.get("restart_count", 0))),
            ("heartbeat", _heartbeat_text(process.get("last_heartbeat"))),
            ("worktree", str(self._context_info.get("worktree_path") or "")),
        ]
        widget.update(kv_rows(rows, max(20, width - 2)))

    def _fill_conversation(self, items: list[dict], output: list[str]) -> None:
        """Rebuild the narrative: this agent's messages, then process output."""
        # One agent's page shows that agent's own turns: the engine stamps both
        # the prompt and the answer with the agent that ran them, so filtering
        # on it keeps a sibling's conversation off this page.
        mine = [
            item
            for item in items
            if str(item.get("agent_id") or "") in (self.agent_id, "")
        ]
        self._message_count = fill_transcript(
            self._transcript,
            mine,
            agents=self.store.agents,
            mode=self.store.mode,
            hidden=self._hidden_messages,
        )
        if output:
            lines = [str(line) for line in output[-_OUTPUT_LINES:]]
            self._transcript.add_notice(
                "info",
                f"process output {glyphs().sep} {len(output)} lines",
                "\n".join(lines),
            )
        self._redraw_transcript()

    def clear_transcript(self) -> None:
        """Hide this agent's history from the page (``/clear``).

        Like the session page's clear, this is a view action: the runtime keeps
        the conversation, the page just starts drawing after what it has hidden.
        """
        self._transcript.clear()
        self._hidden_messages = self._message_count
        self._redraw_transcript()

    def _redraw_transcript(self) -> None:
        try:
            widget = self.query_one("#agent-conversation-text", Static)
        except Exception:
            return
        width = max(20, (widget.size.width or self.size.width) - 2)
        rows = self._transcript.render(width)
        text = Text()
        for index, row in enumerate(rows):
            if index:
                text.append("\n")
            text.append_text(row)
        widget.update(text)
        try:
            self.query_one("#agent-conversation", VerticalScroll).scroll_end(animate=False)
        except Exception:
            pass

    def _fill_children(self) -> None:
        """``● worker  child  running`` rows, keyed by the child's id."""
        try:
            table = self.query_one("#agent-children", DataTable)
        except Exception:
            return
        table.clear()
        for child in self._children:
            status = child.get("status", "")
            token = status_token(status, _STATUS_TOKENS.get(status, "muted"))
            marker, marker_token = _marker(status)
            table.add_row(
                Text(marker, style=style(marker_token)),
                Text(child.get("name", "agent")),
                Text(child.get("role") or "agent", style=style("muted")),
                Text(status, style=style(token)),
                key=child.get("id", ""),
            )
        self._redraw_headings()
        if not self._children:
            table.add_row(
                Text(glyphs().info, style=style("subtle")),
                Text("no children", style=style("subtle")),
                Text("", style=style("subtle")),
                Text("", style=style("subtle")),
                key="",
            )

    def _show_error(self, message: str) -> None:
        try:
            widget = self.query_one("#agent-error", Static)
        except Exception:
            return
        if message:
            widget.update(Text(f"{glyphs().warn} {message}", style=style("danger")))
        else:
            widget.update("")

    # ── interaction ──────────────────────────────────────────────────────────

    def on_composer_submitted(self, event: Composer.Submitted) -> None:
        event.stop()
        text = event.text
        if not text.strip():
            return
        self.agt_app.run_worker(
            self._send_message(text), exclusive=False
        )
        self._transcript.add_user(text)
        self._redraw_transcript()

    async def _send_message(self, text: str) -> None:
        prompt = await self.prompt_to_send(text)
        if prompt is None:
            return
        text = prompt
        # Commands win over chat here too; "@name rest" addresses another agent
        # in the same session, so this page can reach a peer, not just itself.
        # The app settles commands centrally, so a handler (which may scope its
        # page to this session) is never short-circuited by a bare navigation.
        if resolve_command(text) is not None:
            await self.agt_app.run_slash_command(text)
            return
        target, content = await self._resolve_target(text)
        if not content.strip():
            return
        try:
            # ``turn.submit``, not ``agent.message``: the inbox route queues a
            # message for a running agent to drain, so on its own it never
            # starts the turn a person typing into the composer expects.
            await self.client.request(
                "turn.submit",
                {
                    "session_id": self.session_id,
                    "prompt": content,
                    "agent_id": target,
                    "source": "user",
                },
            )
        except Exception as exc:
            self._safe_notify(f"send failed: {exc}", "error")

    async def _resolve_target(self, text: str) -> tuple[str, str]:
        """``("@reviewer hi")`` → the reviewer's id and ``"hi"``; else this agent.

        Addressing a sibling is the point of ``@`` on an agent page: the root can
        hand work to a subagent without going back to the session page. An
        unknown name keeps the text intact and points at the mistake.
        """
        if "@" not in text:
            return self.agent_id, text
        try:
            session_id = self.session_id or self._session_from_store()
            if not session_id:
                return self.agent_id, text
            result = await self.client.request("session.get", {"session_id": session_id})
            agents = result.get("agents", []) or []
        except Exception:
            return self.agent_id, text
        unknown = unknown_mention_at_start(text, agents)
        if unknown is not None:
            # Opens with a mention that names nobody: say so rather than let the
            # text go to this agent and leave the user wondering.
            self._safe_notify(f"no agent named {unknown!r} in this session", "warning")
            return self.agent_id, text
        # Any position: a mention is one token inside a sentence, not a prefix.
        target, content = route_mention(text, agents)
        if target is None:
            return self.agent_id, text
        return target, content

    def _session_from_store(self) -> str:
        """The session id, from the conversation store when refresh has not run yet."""
        row = self.store.agents.get(self.agent_id) or {}
        return str(row.get("session_id") or "")

    async def on_runtime_event(self, envelope: dict) -> None:
        if envelope.get("agent_id") == self.agent_id:
            self.store.apply_event(envelope)
            await self.refresh_data()

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        key = event.row_key.value if event.row_key else None
        if key:
            self.agt_app.run_worker(
                self.navigator.navigate("agent", agent_id=key), exclusive=False
            )

    def _control(self, request_type: str) -> None:
        self.agt_app.run_worker(self._do_control(request_type), exclusive=False)

    async def _do_control(self, request_type: str) -> None:
        try:
            await self.client.request(request_type, {"agent_id": self.agent_id})
            self.show_notice("success", f"{request_type.split('.')[-1]} ok")
            await self.refresh_data()
        except Exception as exc:
            self._safe_notify(f"{request_type} failed: {exc}", "error")
            self.show_notice("error", f"{request_type.split('.')[-1]} failed")

    def action_interrupt(self) -> None:
        self._control("agent.interrupt")

    def action_resume(self) -> None:
        self._control("agent.resume")

    def action_terminate(self) -> None:
        self._control("agent.terminate")
