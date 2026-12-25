"""Agents page: the hierarchy across sessions (PRD 14.7).

    ── agents ────────────────────────────────────────────────── 3 total ──
     ● 3 agents · 2 running · 1 waiting
     ▼ all sessions
      ● main     root    running
        └ worker  child   running
      · spike    child   terminated

    enter inspect · r refresh · esc back
     filter by name, role or status…

The summary line counts what is live; the tree keeps the parent/child shape the
runtime records, each node drawn as ``● name  role  status`` by
:mod:`agt.tui.components.agent_tree`. A node's marker is its status's glyph in
its status's token. The filter at the bottom narrows by name, role or status.
"""

from __future__ import annotations

from typing import ClassVar

from rich.text import Text
from textual.containers import Vertical
from textual.widgets import Input, Static, Tree

from agt.tui.components.agent_tree import AgentTree
from agt.tui.pages.base import PageBase
from agt.tui.parts import construct
from agt.tui.theme import glyphs, style

__all__ = ["AgentsPage"]

_STATUS_TOKENS = {
    "running": "success",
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

#: Statuses counted as "waiting" in the summary line.
_WAITING = ("waiting", "blocked", "interrupted")


class AgentsPage(PageBase):
    """Every agent, parent to child, with a filter and a walk into any node."""

    page_name = "agents"

    BINDINGS: ClassVar[list] = [
        ("enter", "open_agent", "Open agent"),
        ("r", "refresh", "Refresh"),
        ("b,escape", "go_back", "Back"),
    ]

    DEFAULT_CSS = """
    AgentsPage { background: ansi_default; }
    AgentsPage #agents-body { height: 1fr; background: ansi_default; }
    AgentsPage #agents-summary { height: 1; padding: 0 1; background: ansi_default; }
    AgentsPage #agents-tree { height: 1fr; border: none; background: ansi_default; }
    AgentsPage #agents-tree Tree { height: 1fr; background: ansi_default; }
    AgentsPage #agents-hint { height: 1; padding: 0 1; background: ansi_default; }
    AgentsPage #agents-filter {
        height: 1;
        border: none;
        background: ansi_default;
        padding: 0 1;
    }
    AgentsPage #agents-filter:focus { text-style: reverse; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self.session_filter = (params or {}).get("session_id")

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with Vertical(id="agents-body"):
            yield Static("", id="agents-summary")
            yield construct("tui.agent_tree", AgentTree, id="agents-tree")
            yield Static("", id="agents-hint")
            yield Input(placeholder="filter by name, role or status…", id="agents-filter")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        self._redraw_hint()
        await self.refresh_data()

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        try:
            result = await self.client.request("agent.list", {"session_id": self.session_filter})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        agents = result["agents"]
        self.store.replace_agents(agents)
        try:
            query = self.query_one("#agents-filter", Input).value.strip().lower()
        except Exception:
            query = ""
        shown = agents
        if query:
            shown = [
                agent
                for agent in agents
                if query in (agent.get("name") or "").lower()
                or query in (agent.get("status") or "").lower()
                or query in (agent.get("role") or "").lower()
            ]
        try:
            self.query_one("#agents-tree", AgentTree).load(
                shown, roots_session=self.session_filter, root_label=self._root_label()
            )
        except Exception:
            pass
        self._update_summary(shown, agents)
        self.page_note = f"{len(agents)} total"
        self.on_resize()
        self.refresh_status()

    def _root_label(self) -> str:
        """What the tree's root node says: the session it is scoped to, or all."""
        if not self.session_filter:
            return "all sessions"
        session = self.store.sessions.get(self.session_filter) or {}
        return str(session.get("name") or "this session")

    def _update_summary(self, shown: list[dict], agents: list[dict]) -> None:
        """``● 3 agents · 2 running · 1 waiting`` — the page's one-line tally."""
        g = glyphs()
        running = sum(1 for agent in agents if agent.get("status") == "running")
        waiting = sum(1 for agent in agents if agent.get("status") in _WAITING)
        noun = "agent" if len(agents) == 1 else "agents"
        line = Text(" ")
        line.append(g.bullet, style=style("success" if running else "muted"))
        line.append(f" {len(agents)} {noun}", style=style("muted"))
        line.append(f" {g.sep} ", style=style("subtle"))
        line.append(f"{running} running", style=style("success" if running else "muted"))
        if waiting:
            line.append(f" {g.sep} ", style=style("subtle"))
            line.append(f"{waiting} waiting", style=style("warning"))
        if len(shown) != len(agents):
            line.append(f" {g.sep} ", style=style("subtle"))
            line.append(f"{len(shown)} shown", style=style("subtle"))
        try:
            self.query_one("#agents-summary", Static).update(line)
        except Exception:
            pass

    def _redraw_hint(self) -> None:
        """``enter inspect · r refresh · esc back`` — accent keys, muted verbs."""
        g = glyphs()
        line = Text(" ")
        for key, verb, last in (
            ("enter", " inspect", False),
            ("r", " refresh", False),
            ("esc", " back", True),
        ):
            line.append(key, style=style("accent", bold=True))
            line.append(verb, style=style("muted"))
            if not last:
                line.append(f" {g.sep} ", style=style("subtle"))
        try:
            self.query_one("#agents-hint", Static).update(line)
        except Exception:
            pass

    # ── interaction ──────────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "agents-filter":
            self.agt_app.run_worker(self.refresh_data(), exclusive=False)

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)
        await self.refresh_data()

    def on_tree_node_selected(self, event) -> None:
        data = getattr(event.node, "data", None) or {}
        if data.get("id"):
            self._open(data["id"])

    def action_open_agent(self) -> None:
        tree = self.query_one("#agents-tree", AgentTree).query_one("#agent-tree", Tree)
        node = tree.cursor_node
        data = getattr(node, "data", None) or {}
        if data.get("id"):
            self._open(data["id"])

    def _open(self, agent_id: str) -> None:
        self.agt_app.run_worker(
            self.navigator.navigate("agent", agent_id=agent_id), exclusive=False
        )

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
