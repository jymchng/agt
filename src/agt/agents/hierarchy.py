"""Agent hierarchy management: parent-child relations, depth, tree rendering."""

from __future__ import annotations

import logging

from agt.agents.models import Agent
from agt.config.models import AgentsSection
from agt.exceptions import LimitExceededError, NotFoundError
from agt.persistence.repositories.agents import AgentRepository
from agt.seams import operation

logger = logging.getLogger(__name__)


class Hierarchy:
    """Tracks and validates the (recursive) agent hierarchy."""

    def __init__(self, repo: AgentRepository, settings: AgentsSection) -> None:
        self.repo = repo
        self.settings = settings

    async def depth_of(self, agent_id: str) -> int:
        """Depth of an agent in its hierarchy (root agent = depth 0)."""
        depth = 0
        current_id: str | None = agent_id
        seen: set[str] = set()
        while current_id is not None:
            if current_id in seen:
                raise LimitExceededError("agent hierarchy contains a cycle")
            seen.add(current_id)
            row = await self.repo.get(current_id)
            if row is None:
                raise NotFoundError(f"agent {current_id!r} not found in hierarchy walk")
            current_id = row.get("parent_id")
            if current_id is not None:
                depth += 1
        return depth

    @operation(
        "agent.check_depth", "Allow a child of an agent: (hierarchy, parent_id) -> its depth, or raise LimitExceededError."
    )
    async def validate_spawn_depth(self, parent_id: str | None) -> int:
        """Return the depth a child of ``parent_id`` would have; enforce limit."""
        if parent_id is None:
            return 0
        depth = await self.depth_of(parent_id) + 1
        if depth > self.settings.max_hierarchy_depth:
            raise LimitExceededError(
                f"hierarchy depth limit {self.settings.max_hierarchy_depth} exceeded"
                f" (child would be at depth {depth})"
            )
        return depth

    async def children(self, agent_id: str) -> list[dict]:
        return await self.repo.children(agent_id)

    async def tree(self, session_id: str) -> list[dict]:
        """All agents of a session annotated with depth, in creation order."""
        rows = await self.repo.list_by_session(session_id)
        by_id = {row["id"]: row for row in rows}
        annotated: list[dict] = []
        for row in rows:
            depth = 0
            parent = row.get("parent_id")
            guard = 0
            while parent is not None and guard < 1000:
                guard += 1
                parent_row = by_id.get(parent)
                if parent_row is None:
                    break
                depth += 1
                parent = parent_row.get("parent_id")
            annotated.append({**row, "depth": depth})
        return annotated

    @operation("agent.render_tree", "Draw the agent tree as text: (hierarchy, agents) -> str.")
    def render_ascii(self, agents: list[dict]) -> str:
        """Render an ASCII tree for CLI/TUI display."""
        children_map: dict[str | None, list[dict]] = {}
        for agent in agents:
            children_map.setdefault(agent.get("parent_id"), []).append(agent)
        lines: list[str] = []

        def walk(parent_id: str | None, prefix: str) -> None:
            children = children_map.get(parent_id, [])
            for index, agent in enumerate(children):
                last = index == len(children) - 1
                connector = "`-- " if last else "|-- "
                lines.append(f"{prefix}{connector}{agent['name']} ({agent['id']}) [{agent['status']}]")
                walk(agent["id"], prefix + ("    " if last else "|   "))

        walk(None, "")
        return "\n".join(lines)

    async def count_descendants(self, agent_id: str) -> int:
        children = await self.children(agent_id)
        total = len(children)
        for child in children:
            total += await self.count_descendants(child["id"])
        return total

    @staticmethod
    def from_row(row: dict) -> Agent:
        return Agent.from_row(row)
