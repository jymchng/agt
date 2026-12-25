"""Session lifecycle management."""

from __future__ import annotations

import builtins
import logging
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from agt.agents.models import ACTIVE_STATUSES
from agt.events.models import (
    SESSION_COMPLETED,
    SESSION_CREATED,
    SESSION_FAILED,
    SESSION_UPDATED,
)
from agt.exceptions import NotFoundError, StateTransitionError
from agt.persistence.repositories.agents import AgentRepository
from agt.persistence.repositories.sessions import SessionRepository
from agt.persistence.repositories.tasks import TaskRepository
from agt.seams import operation, wording
from agt.sessions.models import (
    Session,
    SessionStatus,
    new_session_id,
    validate_session_transition,
)
from agt.tasks.models import OPEN_STATUSES

if TYPE_CHECKING:
    from agt.agents.orchestrator import AgentOrchestrator
    from agt.persistence.repositories.conversations import ConversationRepository

logger = logging.getLogger(__name__)

Emitter = Callable[..., Awaitable[None]]


class SessionManager:
    """Creates and manages sessions; the root agent is created on session creation."""

    def __init__(
        self,
        repo: SessionRepository,
        agents: AgentRepository,
        tasks: TaskRepository,
        emitter: Emitter,
    ) -> None:
        self.repo = repo
        self.agents = agents
        self.tasks = tasks
        self.emitter = emitter
        # Injected at runtime assembly:
        self.orchestrator: AgentOrchestrator | None = None
        self.conversations: ConversationRepository | None = None

    @operation("session.create", "(manager, name, prompt=, workspace_id=, model=, execution_config=, ...) -> row.")
    async def create(
        self,
        name: str,
        *,
        prompt: str | None = None,
        workspace_id: str | None = None,
        workspace_path: str | None = None,
        model: str | None = None,
        execution_config: dict | None = None,
        run_as: dict | None = None,
    ) -> dict:
        """*run_as*: see ``AgentOrchestrator.spawn_root``."""
        session = Session(session_id=new_session_id(), name=name, prompt=prompt)
        if workspace_path and not workspace_id:
            workspace_id = workspace_id  # resolved by caller via WorkspaceManager
        session.workspace_id = workspace_id
        # Set on the in-memory object as well as in the row: ``to_dict()`` is what
        # ``spawn_root`` is handed, and a dict without the config spawned the root
        # agent on the default backend however carefully the row was written.
        session.execution_config = execution_config or {}
        await self.repo.insert(
            session_id=session.id,
            name=session.name,
            status=session.status.value,
            root_agent_id=None,
            workspace_id=workspace_id,
            prompt=prompt,
            execution_config=__import__("json").dumps(execution_config or {}),
        )
        await self.emitter(SESSION_CREATED, session_id=session.id, name=name)
        if self.orchestrator is not None:
            root = await self.orchestrator.spawn_root(session.to_dict(), model=model, run_as=run_as)
            session.root_agent_id = root["id"]
            await self.repo.update_fields(session.id, root_agent_id=root["id"])
        if prompt and self.conversations is not None and session.root_agent_id:
            await self.conversations.append(
                session_id=session.id, agent_id=session.root_agent_id, role="user", content=prompt
            )
            if self.orchestrator is not None:
                await self.orchestrator.deliver_prompt(session.root_agent_id, prompt)
        logger.info("session %s (%s) created", session.id, name)
        return await self.get(session.id)

    async def get(self, session_id: str) -> dict:
        row = await self.repo.get(session_id)
        if row is None:
            raise NotFoundError(f"session {session_id!r} not found")
        return row

    @operation("session.fork", "(manager, session_id, name) -> row.")
    async def fork(self, session_id: str, name: str | None = None) -> dict:
        """Copy a session into a new one, transcript and all.

        A fork is a branch point: the copy must be independently runnable, so it
        gets its own root agent and its own conversation rows rather than a
        pointer back at the original's history.
        """
        source = await self.get(session_id)
        fork_name = name or wording("session.fork_name", "{name} (fork)", name=source["name"])
        execution_config = source.get("execution_config") or {}
        if isinstance(execution_config, str):
            try:
                execution_config = __import__("json").loads(execution_config)
            except (TypeError, ValueError):
                execution_config = {}
        fork_row = await self.create(
            fork_name,
            workspace_id=source.get("workspace_id"),
            execution_config=execution_config,
            run_as=await self.agents.get(source["root_agent_id"]) if source.get("root_agent_id") else None,
        )
        choice = {key: source[key] for key in ("model", "effort") if source.get(key)}
        await self.repo.update_fields(fork_row["id"], **choice)
        if self.conversations is not None:
            await self.conversations.copy_session(
                session_id, fork_row["id"], fork_row.get("root_agent_id")
            )
        return await self.get(fork_row["id"])

    @operation("session.compact", "Truncate the transcript: (manager, session_id, keep=, dry_run=).")
    async def compact(self, session_id: str, *, keep: int = 20, dry_run: bool = False) -> dict:
        """Truncate the transcript to its newest *keep* messages.

        *dry_run* reports what a truncation would remove without deleting it;
        the runtime route defaults to a preview for the same reason the
        repository does — this is the only irreversible operation in the set.
        """
        await self.get(session_id)
        if self.conversations is None:
            return {"removed": 0, "kept": 0, "dry_run": dry_run}
        return await self.conversations.compact(session_id, keep=keep, dry_run=dry_run)

    async def get_model(self, session_id: str) -> Session:
        return Session.from_row(await self.get(session_id))

    async def list(
        self, statuses: builtins.list[str] | None = None
    ) -> builtins.list[dict]:
        return await self.repo.list_all(statuses)

    @operation("session.rename", "(manager, session_id, name) -> row.")
    async def rename(self, session_id: str, name: str) -> dict:
        await self.get(session_id)
        await self.repo.update_fields(session_id, name=name)
        await self.emitter(SESSION_UPDATED, session_id=session_id, name=name)
        return await self.get(session_id)

    @operation("session.transition", "(manager, session_id, new_status) -> row.")
    async def transition(self, session_id: str, new_status: SessionStatus | str) -> dict:
        row = await self.get(session_id)
        validate_session_transition(row["status"], SessionStatus(new_status).value)
        await self.repo.update_fields(session_id, status=SessionStatus(new_status).value)
        await self.emitter(SESSION_UPDATED, session_id=session_id, status=SessionStatus(new_status).value)
        return await self.get(session_id)

    async def archive(self, session_id: str) -> dict:
        return await self.transition(session_id, SessionStatus.ARCHIVED)

    @operation("session.resume", "(manager, session_id) -> row.")
    async def resume(self, session_id: str) -> dict:
        row = await self.get(session_id)
        if row["status"] != SessionStatus.ACTIVE.value:
            await self.transition(session_id, SessionStatus.ACTIVE)
        if self.orchestrator is not None:
            await self.orchestrator.resume_session(session_id)
        return await self.get(session_id)

    async def suspend(self, session_id: str) -> dict:
        return await self.transition(session_id, SessionStatus.SUSPENDED)

    @operation("session.terminate", "(manager, session_id) -> row.")
    async def terminate(self, session_id: str) -> dict:
        await self.get(session_id)
        if self.orchestrator is not None:
            await self.orchestrator.terminate_session(session_id)
        return await self.transition(session_id, SessionStatus.TERMINATED)

    @operation("session.delete", "(manager, session_id, confirm=).")
    async def delete(self, session_id: str, *, confirm: bool = False) -> dict:
        row = await self.get(session_id)
        if row["status"] == SessionStatus.ACTIVE.value and not confirm:
            raise StateTransitionError(
                "deleting an active session requires explicit confirmation"
            )
        agents = await self.agents.list_by_session(session_id)
        if self.orchestrator is not None:
            for agent in agents:
                try:
                    await self.orchestrator.terminate_agent(agent["id"])
                except Exception:
                    logger.warning("failed to terminate agent %s during delete", agent["id"])
        await self.tasks.delete_by_session(session_id)
        await self.agents.delete_by_session(session_id)
        await self.repo.delete(session_id)
        logger.info("session %s deleted", session_id)
        return {"deleted": session_id}

    async def mark_completed(self, session_id: str) -> None:
        await self.transition(session_id, SessionStatus.COMPLETED)
        await self.emitter(SESSION_COMPLETED, session_id=session_id)

    async def mark_failed(self, session_id: str, reason: str) -> None:
        await self.transition(session_id, SessionStatus.FAILED)
        await self.emitter(SESSION_FAILED, session_id=session_id, reason=reason)

    @operation("session.summary", "(manager, session_id) -> row with counts.")
    async def summary(self, session_id: str) -> dict:
        row = await self.get(session_id)
        agents = await self.agents.list_by_session(session_id)
        tasks = await self.tasks.list_all(session_id=session_id)
        conversation = (
            await self.conversations.list_messages(session_id, limit=1)
            if self.conversations is not None
            else []
        )
        return {
            **row,
            "agent_count": len(agents),
            "active_agents": sum(
                1 for a in agents if a["status"] in ACTIVE_STATUSES
            ),
            "task_count": len(tasks),
            "active_tasks": sum(1 for t in tasks if t["status"] in OPEN_STATUSES),
            "last_activity": (conversation[-1]["created_at"] if conversation else row["updated_at"]),
        }

    async def active_session_ids(self) -> builtins.list[str]:
        rows = await self.repo.list_all(
            statuses=[SessionStatus.ACTIVE.value, SessionStatus.SUSPENDED.value]
        )
        return [row["id"] for row in rows]
