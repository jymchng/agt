"""Agent hierarchy tree: parents, children, and each agent's status (PRD 14.7).

Each node's label is ``● main   root   running``: the marker is the status's
glyph in the status's token, the name is plain text, and the role and status
are muted, so a hierarchy of any depth reads at a glance::

    agents
      ● main     root    running
        └ worker  child   running
"""

from __future__ import annotations

from rich.text import Text
from textual.widget import Widget
from textual.widgets import Tree

from agt.tui.formatters import status_token
from agt.tui.parts import part
from agt.tui.theme import glyphs, style

__all__ = ["AgentTree"]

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


def _marker(status: str) -> str:
    token = status_token(status, _STATUS_TOKENS.get(status, "muted"))
    if token == "danger":
        return glyphs().fail
    if token in ("success", "info"):
        return glyphs().bullet
    return glyphs().info


@part("agent.label", "row")
def agent_label(agent: dict) -> Text:
    """One agent as the tree draws it: marker, name, role, status."""
    status = agent.get("status", "")
    token = status_token(status, _STATUS_TOKENS.get(status, "muted"))
    label = Text()
    label.append(_marker(status), style=style(token))
    label.append(f" {agent.get('name', 'agent')}")
    role = agent.get("role") or "agent"
    label.append(f"   {role}", style=style("muted"))
    label.append(f"   {status}", style=style(token))
    return label


class AgentTree(Widget):
    """Renders agent hierarchies of arbitrary depth."""

    DEFAULT_CSS = """
    AgentTree { height: 1fr; border: none; background: ansi_default; }
    AgentTree Tree { height: 1fr; background: ansi_default; }
    AgentTree Tree > .tree--cursor { background: ansi_default; }
    """

    def __init__(self, title: str = "agents", **kwargs) -> None:
        super().__init__(**kwargs)
        self._title = Text(title, style=style("muted"))

    def compose(self):
        yield Tree(self._title, id="agent-tree")

    def load(
        self, agents: list[dict], roots_session: str | None = None, root_label: str | None = None
    ) -> None:
        """Load agent rows (each with parent_id) into the tree.

        *root_label* replaces the tree's root node label, so the page can name
        what the tree is showing (``all sessions``) instead of repeating the
        page title.
        """
        tree = self.query_one("#agent-tree", Tree)
        tree.clear()
        tree.root.label = (
            Text(root_label, style=style("muted")) if root_label is not None else self._title
        )
        children_map: dict[str | None, list[dict]] = {}
        for agent in agents:
            children_map.setdefault(agent.get("parent_id"), []).append(agent)

        def add_children(parent_node, parent_id: str | None) -> None:
            for agent in children_map.get(parent_id, []):
                node = parent_node.add(agent_label(agent), data=agent)
                add_children(node, agent["id"])

        add_children(tree.root, None)
        # Agents whose parent is filtered out are shown at the top, never lost.
        for agent in agents:
            parent = agent.get("parent_id")
            if parent and parent not in {row["id"] for row in agents}:
                tree.root.add(agent_label(agent), data=agent)
        tree.root.expand()
        for node in tree.root.children:
            node.expand()
