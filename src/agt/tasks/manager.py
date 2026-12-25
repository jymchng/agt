"""Task management with dependency tracking and assignment."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable

from agt.events.models import (
    TASK_ASSIGNED,
    TASK_COMPLETED,
    TASK_CREATED,
    TASK_FAILED,
    TASK_PROGRESS,
)
from agt.exceptions import NotFoundError, StateTransitionError
from agt.persistence.repositories.tasks import TaskRepository
from agt.seams import operation
from agt.tasks.models import (
    TERMINAL_TASK_STATUSES,
    Task,
    TaskStatus,
    new_task_id,
    validate_task_transition,
)
from agt.utils import iso_now

logger = logging.getLogger(__name__)

Emitter = Callable[..., Awaitable[None]]

class TaskManager:
    """Creates, assigns and tracks tasks with dependency ordering."""

    def __init__(self, repo: TaskRepository, emitter: Emitter) -> None:
        self.repo = repo
        self.emitter = emitter
        # Injected at assembly:
        self.orchestrator = None
        self.agents = None  # AgentManager

    @operation(
        "task.create", "(manager, session_id=, title=, description=, agent_id=, parent_task_id=, depends_on=) -> row."
    )
    async def create(
        self,
        *,
        session_id: str,
        title: str,
        description: str | None = None,
        agent_id: str | None = None,
        parent_task_id: str | None = None,
        depends_on: list[str] | None = None,
    ) -> dict:
        depends_on = depends_on or []
        for dep in depends_on:
            dep_row = await self.repo.get(dep)
            if dep_row is None or dep_row["session_id"] != session_id:
                raise NotFoundError(f"dependency task {dep!r} not found in session")
        task = Task(
            task_id=new_task_id(),
            session_id=session_id,
            title=title,
            description=description,
            agent_id=agent_id,
            parent_task_id=parent_task_id,
            depends_on=list(depends_on),
        )
        await self.repo.insert(
            task_id=task.id,
            session_id=session_id,
            agent_id=agent_id,
            parent_task_id=parent_task_id,
            title=title,
            description=description,
            depends_on=depends_on,
        )
        await self.emitter(
            TASK_CREATED, session_id=session_id, task_id=task.id, title=title, agent_id=agent_id
        )
        await self.evaluate(task.id)
        logger.info("task %s (%s) created in session %s", task.id, title, session_id)
        return await self.get(task.id)

    async def get(self, task_id: str) -> dict:
        row = await self.repo.get(task_id)
        if row is None:
            raise NotFoundError(f"task {task_id!r} not found")
        return row

    async def list_all(
        self,
        session_id: str | None = None,
        agent_id: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        return await self.repo.list_all(session_id=session_id, agent_id=agent_id, status=status)

    @operation("task.evaluate", "Decide whether a task is ready or blocked: (manager, task_id).")
    async def evaluate(self, task_id: str) -> None:
        """Move a task to ready/blocked depending on its dependencies, then dispatch."""
        row = await self.get(task_id)
        if row["status"] not in ("pending", "blocked"):
            return
        deps = row.get("depends_on") or []
        satisfied = True
        for dep_id in deps:
            dep_row = await self.repo.get(dep_id)
            if dep_row is None or dep_row["status"] != TaskStatus.COMPLETED.value:
                satisfied = False
                break
        new_status = TaskStatus.READY if satisfied else TaskStatus.BLOCKED
        if row["status"] != new_status.value:
            validate_task_transition(row["status"], new_status.value)
            await self.repo.update_fields(task_id, status=new_status.value)
            row["status"] = new_status.value
        if satisfied:
            await self._dispatch(row)

    @operation("task.assign", "(manager, task_id, agent_id) -> row.")
    async def assign(self, task_id: str, agent_id: str) -> dict:
        row = await self.get(task_id)
        if self.agents is not None:
            await self.agents.get(agent_id)
        if row["status"] not in ("pending", "ready", "blocked"):
            raise StateTransitionError(
                f"task {task_id} cannot be assigned from status {row['status']}"
            )
        await self.repo.update_fields(task_id, agent_id=agent_id)
        await self.emitter(
            TASK_ASSIGNED, session_id=row["session_id"], task_id=task_id, agent_id=agent_id
        )
        await self.evaluate(task_id)
        return await self.get(task_id)

    @operation("task.dispatch", "Hand a ready task to its agent: (manager, row).")
    async def _dispatch(self, row: dict) -> None:
        """Hand a ready, assigned task to its agent through the inbox."""
        if row["status"] != TaskStatus.READY.value or not row.get("agent_id"):
            return
        if self.orchestrator is None:
            return
        await self.orchestrator.send_to_agent(
            row["agent_id"],
            row["title"],
            kind="task_assignment",
        )
        await self.transition(row["id"], TaskStatus.RUNNING, started=True)

    @operation("task.transition", "(manager, task_id, new_status, started=) -> row.")
    async def transition(
        self, task_id: str, new_status: TaskStatus | str, *, started: bool = False
    ) -> dict:
        row = await self.get(task_id)
        validate_task_transition(row["status"], TaskStatus(new_status).value)
        fields: dict = {"status": TaskStatus(new_status).value}
        if started and not row.get("started_at"):
            fields["started_at"] = iso_now()
        await self.repo.update_fields(task_id, **fields)
        return await self.get(task_id)

    @operation("task.progress", "(manager, task_id, progress, message) -> row.")
    async def update_progress(
        self, task_id: str, progress: float, message: str | None = None
    ) -> dict:
        row = await self.get(task_id)
        progress = min(max(progress, 0.0), 100.0)
        await self.repo.update_fields(task_id, progress=progress)
        await self.emitter(
            TASK_PROGRESS,
            session_id=row["session_id"],
            task_id=task_id,
            progress=progress,
            message=message,
        )
        return await self.get(task_id)

    @operation("task.complete", "(manager, task_id, result) -> row.")
    async def complete(self, task_id: str, result: str | None = None) -> dict:
        row = await self.get(task_id)
        validate_task_transition(row["status"], TaskStatus.COMPLETED.value)
        await self.repo.update_fields(
            task_id,
            status=TaskStatus.COMPLETED.value,
            result=result,
            progress=100.0,
            completed_at=iso_now(),
        )
        await self.emitter(
            TASK_COMPLETED, session_id=row["session_id"], task_id=task_id, result=result
        )
        await self._evaluate_dependents(row)
        return await self.get(task_id)

    @operation("task.fail", "(manager, task_id, reason) -> row.")
    async def fail(self, task_id: str, reason: str) -> dict:
        row = await self.get(task_id)
        validate_task_transition(row["status"], TaskStatus.FAILED.value)
        await self.repo.update_fields(
            task_id, status=TaskStatus.FAILED.value, failure_reason=reason, completed_at=iso_now()
        )
        await self.emitter(TASK_FAILED, session_id=row["session_id"], task_id=task_id, reason=reason)
        return await self.get(task_id)

    @operation("task.cancel", "(manager, task_id) -> row.")
    async def cancel(self, task_id: str) -> dict:
        row = await self.get(task_id)
        validate_task_transition(row["status"], TaskStatus.CANCELLED.value)
        await self.repo.update_fields(task_id, status=TaskStatus.CANCELLED.value, completed_at=iso_now())
        return await self.get(task_id)

    async def _evaluate_dependents(self, row: dict) -> None:
        """When a task completes, re-evaluate tasks that depend on it."""
        siblings = await self.repo.list_all(session_id=row["session_id"])
        for candidate in siblings:
            deps = candidate.get("depends_on") or []
            if row["id"] in deps and candidate["status"] in ("pending", "blocked"):
                await self.evaluate(candidate["id"])

    async def is_session_clear(self, session_id: str) -> bool:
        tasks = await self.repo.list_all(session_id=session_id)
        return all(t["status"] in TERMINAL_TASK_STATUSES for t in tasks)
