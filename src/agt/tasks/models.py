"""Task domain model, statuses and dependency helpers."""

from __future__ import annotations

from enum import StrEnum

from agt.exceptions import StateTransitionError
from agt.plugins import registry
from agt.seams import plugin_state
from agt.utils import iso_now, new_id


class TaskStatus(StrEnum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @classmethod
    def _missing_(cls, value: object) -> TaskStatus | None:
        return plugin_state(cls, value, "task.transitions")


TASK_TRANSITIONS = registry("task.transitions", {
    TaskStatus.PENDING: {TaskStatus.READY, TaskStatus.BLOCKED, TaskStatus.CANCELLED},
    TaskStatus.READY: {
        TaskStatus.RUNNING,
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
        TaskStatus.BLOCKED,
    },
    TaskStatus.RUNNING: {
        TaskStatus.COMPLETED,
        TaskStatus.FAILED,
        TaskStatus.CANCELLED,
    },
    TaskStatus.BLOCKED: {TaskStatus.READY, TaskStatus.CANCELLED},
    TaskStatus.COMPLETED: set(),
    TaskStatus.FAILED: {TaskStatus.READY, TaskStatus.CANCELLED},
    TaskStatus.CANCELLED: set(),
}, "Task status -> the statuses it may move to. A new key is a new status.")

TERMINAL_TASK_STATUSES = registry(
    "task.terminal_statuses",
    dict.fromkeys((TaskStatus.COMPLETED, TaskStatus.FAILED, TaskStatus.CANCELLED), True),
    "Statuses in which a task is over (the values are unused).",
)

OPEN_STATUSES = registry(
    "task.open_statuses",
    dict.fromkeys((TaskStatus.PENDING, TaskStatus.READY, TaskStatus.RUNNING, TaskStatus.BLOCKED), True),
    "Statuses in which a task still keeps its session open (the values are unused).",
)


def validate_task_transition(current: str, new: str) -> None:
    current_s = TaskStatus(current)
    new_s = TaskStatus(new)
    if new_s not in TASK_TRANSITIONS[current_s]:
        raise StateTransitionError(
            f"task status transition {current_s.value} -> {new_s.value} is not allowed"
        )


def dependencies_satisfied(depends_on: list[str], status_of) -> bool:
    """True when every dependency is completed.

    ``status_of`` maps dependency ids to statuses: either a callable or a
    plain mapping (``dict``-like, missing entries count as not completed).
    """
    lookup = status_of.get if isinstance(status_of, dict) else status_of
    for dep in depends_on:
        try:
            status = lookup(dep)
        except (KeyError, TypeError):
            return False
        if status is None or TaskStatus(status) is not TaskStatus.COMPLETED:
            return False
    return True


class Task:
    def __init__(
        self,
        *,
        task_id: str,
        session_id: str,
        title: str,
        description: str | None = None,
        agent_id: str | None = None,
        parent_task_id: str | None = None,
        status: TaskStatus = TaskStatus.PENDING,
        progress: float = 0.0,
        result: str | None = None,
        failure_reason: str | None = None,
        depends_on: list[str] | None = None,
        created_at: str | None = None,
        started_at: str | None = None,
        completed_at: str | None = None,
    ) -> None:
        self.id = task_id
        self.session_id = session_id
        self.title = title
        self.description = description
        self.agent_id = agent_id
        self.parent_task_id = parent_task_id
        self.status = status
        self.progress = progress
        self.result = result
        self.failure_reason = failure_reason
        self.depends_on = depends_on or []
        self.created_at = created_at or iso_now()
        self.started_at = started_at
        self.completed_at = completed_at

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "title": self.title,
            "description": self.description,
            "agent_id": self.agent_id,
            "parent_task_id": self.parent_task_id,
            "status": self.status.value,
            "progress": self.progress,
            "result": self.result,
            "failure_reason": self.failure_reason,
            "depends_on": self.depends_on,
            "created_at": self.created_at,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
        }

    @classmethod
    def from_row(cls, row: dict) -> Task:
        return cls(
            task_id=row["id"],
            session_id=row["session_id"],
            title=row["title"],
            description=row.get("description"),
            agent_id=row.get("agent_id"),
            parent_task_id=row.get("parent_task_id"),
            status=TaskStatus(row.get("status", "pending")),
            progress=float(row.get("progress") or 0),
            result=row.get("result"),
            failure_reason=row.get("failure_reason"),
            depends_on=row.get("depends_on") or [],
            created_at=row.get("created_at"),
            started_at=row.get("started_at"),
            completed_at=row.get("completed_at"),
        )


def new_task_id() -> str:
    return new_id("task")
