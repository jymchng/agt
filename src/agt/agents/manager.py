"""Agent lifecycle management with validated state transitions."""

from __future__ import annotations

import builtins
import logging
from collections.abc import Awaitable, Callable
from functools import cache

from agt.agents.models import (
    ACTIVE_STATUSES,
    Agent,
    AgentStatus,
    new_agent_id,
    validate_transition,
)
from agt.agents.tool_limits import for_recorded
from agt.events.models import (
    AGENT_COMPLETED,
    AGENT_FAILED,
    AGENT_INTERRUPTED,
    AGENT_PROGRESS,
    AGENT_STARTED,
    AGENT_TERMINATED,
)
from agt.exceptions import NotFoundError
from agt.persistence.repositories.agents import AgentRepository
from agt.plugins import registry
from agt.seams import operation

logger = logging.getLogger(__name__)

Emitter = Callable[..., Awaitable[None]]

STATUS_EVENT_MAP = registry("agent.status_events", {
    AgentStatus.STARTING: AGENT_STARTED,
    AgentStatus.COMPLETED: AGENT_COMPLETED,
    AgentStatus.FAILED: AGENT_FAILED,
    AgentStatus.INTERRUPTED: AGENT_INTERRUPTED,
    AgentStatus.TERMINATED: AGENT_TERMINATED,
}, "Agent status -> the event emitted on entering it (agent.updated for the others).")


class AgentManager:
    """Owns agent records and their lifecycle transitions."""

    def __init__(self, repo: AgentRepository, emitter: Emitter) -> None:
        self.repo = repo
        self.emitter = emitter

    @operation(
        "agent.create", "Create the agent row: (manager, session_id=, name=, role=, parent_id=, model=, ...) -> row."
    )
    async def create(
        self,
        *,
        session_id: str,
        name: str,
        role: str | None = None,
        parent_id: str | None = None,
        model: str | None = None,
        workspace_path: str | None = None,
        worktree_id: str | None = None,
        definition: str | None = None,
        tools: str | None = None,
    ) -> dict:
        agent = Agent(
            agent_id=new_agent_id(),
            session_id=session_id,
            name=name,
            role=role,
            parent_id=parent_id,
            model=model,
            workspace_path=workspace_path,
            worktree_id=worktree_id,
        )
        await self.repo.insert(
            agent_id=agent.id,
            session_id=session_id,
            parent_id=parent_id,
            name=name,
            role=role,
            status=agent.status.value,
            model=model,
            workspace_path=workspace_path,
            worktree_id=worktree_id,
            definition=definition,
            tools=tools,
        )
        logger.info("agent %s (%s) created in session %s", agent.id, name, session_id)
        return await self.get(agent.id)

    async def record_tool_limits(self) -> None:
        """Give the agents of an older agt the limits that their definitions set."""
        from agt.agents.definitions import load_definitions

        rows = await self.repo.list_all()
        if not any(row.get("definition") and row.get("tools") is None for row in rows):
            return
        for agent_id, tools in for_recorded(rows, cache(load_definitions)).items():
            await self.repo.update_fields(agent_id, tools=tools)
            logger.info("agent %s: recorded its tool limits: %s", agent_id, tools)

    async def get(self, agent_id: str) -> dict:
        row = await self.repo.get(agent_id)
        if row is None:
            raise NotFoundError(f"agent {agent_id!r} not found")
        return row

    async def get_model(self, agent_id: str) -> Agent:
        return Agent.from_row(await self.get(agent_id))

    async def list(
        self, session_id: str | None = None, statuses: builtins.list[str] | None = None
    ) -> builtins.list[dict]:
        if session_id:
            rows = await self.repo.list_by_session(session_id)
            if statuses:
                rows = [row for row in rows if row["status"] in statuses]
            return rows
        return await self.repo.list_all(statuses)

    @operation(
        "agent.transition", "Change an agent status: (manager, agent_id, new_status, reason=, validate_current=) -> row."
    )
    async def transition(
        self,
        agent_id: str,
        new_status: AgentStatus | str,
        *,
        reason: str | None = None,
        validate_current: str | None = None,
    ) -> dict:
        row = await self.get(agent_id)
        current = row["status"]
        if validate_current and current != validate_current:
            raise NotFoundError(
                f"agent {agent_id!r} is in state {current!r}, expected {validate_current!r}"
            )
        validate_transition(current, new_status)
        status_value = AgentStatus(new_status).value
        await self.repo.update_fields(agent_id, status=status_value)
        event_type = STATUS_EVENT_MAP.get(status_value, "agent.updated")
        await self.emitter(
            event_type,
            session_id=row["session_id"],
            agent_id=agent_id,
            from_status=current,
            to_status=status_value,
            reason=reason,
        )
        logger.info("agent %s transitioned %s -> %s", agent_id, current, status_value)
        return await self.get(agent_id)

    @operation("agent.progress", "An agent reported progress: (manager, agent_id, message, progress=).")
    async def report_progress(
        self, agent_id: str, message: str, *, progress: float | None = None
    ) -> None:
        row = await self.get(agent_id)
        await self.emitter(
            AGENT_PROGRESS,
            session_id=row["session_id"],
            agent_id=agent_id,
            message=message,
            progress=progress,
        )

    async def count_active_global(self) -> int:
        return await self.repo.count_active_global(list(ACTIVE_STATUSES))

    async def count_active_in_session(self, session_id: str) -> int:
        return await self.repo.count_active_in_session(session_id, list(ACTIVE_STATUSES))

    @staticmethod
    def is_active_status(status: str) -> bool:
        # Not through ``AgentStatus``: a row may hold the status of a plugin that
        # is no longer loaded, and that must not stop the daemon from starting.
        return status in ACTIVE_STATUSES
