"""Agent domain model and validated lifecycle state machine."""

from __future__ import annotations

from enum import StrEnum

from agt.exceptions import StateTransitionError
from agt.plugins import registry
from agt.seams import plugin_state
from agt.utils import iso_now, new_id


class AgentStatus(StrEnum):
    CREATED = "created"
    STARTING = "starting"
    IDLE = "idle"
    RUNNING = "running"
    WAITING = "waiting"
    BLOCKED = "blocked"
    COMPLETED = "completed"
    FAILED = "failed"
    INTERRUPTED = "interrupted"
    TERMINATED = "terminated"

    @classmethod
    def _missing_(cls, value: object) -> AgentStatus | None:
        return plugin_state(cls, value, "agent.transitions")


AGENT_TRANSITIONS = registry("agent.transitions", {
    AgentStatus.CREATED: {AgentStatus.STARTING, AgentStatus.FAILED, AgentStatus.TERMINATED},
    AgentStatus.STARTING: {
        AgentStatus.IDLE,
        AgentStatus.RUNNING,
        AgentStatus.FAILED,
        AgentStatus.INTERRUPTED,
        AgentStatus.TERMINATED,
    },
    AgentStatus.IDLE: {
        AgentStatus.RUNNING,
        AgentStatus.WAITING,
        AgentStatus.BLOCKED,
        AgentStatus.COMPLETED,
        AgentStatus.FAILED,
        AgentStatus.INTERRUPTED,
        AgentStatus.TERMINATED,
    },
    AgentStatus.RUNNING: {
        AgentStatus.IDLE,
        AgentStatus.WAITING,
        AgentStatus.BLOCKED,
        AgentStatus.COMPLETED,
        AgentStatus.FAILED,
        AgentStatus.INTERRUPTED,
        AgentStatus.TERMINATED,
    },
    AgentStatus.WAITING: {
        AgentStatus.RUNNING,
        AgentStatus.IDLE,
        AgentStatus.FAILED,
        AgentStatus.INTERRUPTED,
        AgentStatus.TERMINATED,
    },
    AgentStatus.BLOCKED: {
        AgentStatus.RUNNING,
        AgentStatus.IDLE,
        AgentStatus.WAITING,
        AgentStatus.FAILED,
        AgentStatus.INTERRUPTED,
        AgentStatus.TERMINATED,
    },
    AgentStatus.COMPLETED: set(),
    AgentStatus.FAILED: {AgentStatus.TERMINATED},
    AgentStatus.INTERRUPTED: {
        AgentStatus.RUNNING,
        AgentStatus.IDLE,
        AgentStatus.STARTING,
        AgentStatus.FAILED,
        AgentStatus.TERMINATED,
    },
    AgentStatus.TERMINATED: set(),
}, "Agent status -> the statuses it may move to. A new key is a new status.")

ACTIVE_STATUSES = registry(
    "agent.active_statuses",
    dict.fromkeys(
        (
            AgentStatus.CREATED,
            AgentStatus.STARTING,
            AgentStatus.IDLE,
            AgentStatus.RUNNING,
            AgentStatus.WAITING,
            AgentStatus.BLOCKED,
        ),
        True,
    ),
    "Statuses in which an agent counts as alive (the values are unused).",
)


def validate_transition(current: AgentStatus | str, new: AgentStatus | str) -> None:
    """Raise StateTransitionError when the transition is not allowed."""
    current_s = AgentStatus(current)
    new_s = AgentStatus(new)
    if new_s not in AGENT_TRANSITIONS[current_s]:
        raise StateTransitionError(
            f"agent status transition {current_s.value} -> {new_s.value} is not allowed"
        )


class Agent:
    """In-memory agent aggregate."""

    def __init__(
        self,
        *,
        agent_id: str,
        session_id: str,
        name: str,
        role: str | None = None,
        parent_id: str | None = None,
        status: AgentStatus = AgentStatus.CREATED,
        model: str | None = None,
        workspace_path: str | None = None,
        worktree_id: str | None = None,
        created_at: str | None = None,
        updated_at: str | None = None,
    ) -> None:
        self.id = agent_id
        self.session_id = session_id
        self.parent_id = parent_id
        self.name = name
        self.role = role
        self.status = status
        self.model = model
        self.workspace_path = workspace_path
        self.worktree_id = worktree_id
        self.created_at = created_at or iso_now()
        self.updated_at = updated_at or iso_now()

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "parent_id": self.parent_id,
            "name": self.name,
            "role": self.role,
            "status": self.status.value,
            "model": self.model,
            "workspace_path": self.workspace_path,
            "worktree_id": self.worktree_id,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_row(cls, row: dict) -> Agent:
        return cls(
            agent_id=row["id"],
            session_id=row["session_id"],
            name=row["name"],
            role=row.get("role"),
            parent_id=row.get("parent_id"),
            status=AgentStatus(row.get("status", "created")),
            model=row.get("model"),
            workspace_path=row.get("workspace_path"),
            worktree_id=row.get("worktree_id"),
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
        )


def new_agent_id() -> str:
    return new_id("agent")
