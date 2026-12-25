"""Session domain model and lifecycle states."""

from __future__ import annotations

from enum import StrEnum

from agt.exceptions import StateTransitionError
from agt.plugins import registry
from agt.seams import plugin_state
from agt.utils import iso_now, new_id


class SessionStatus(StrEnum):
    ACTIVE = "active"
    ARCHIVED = "archived"
    SUSPENDED = "suspended"
    COMPLETED = "completed"
    FAILED = "failed"
    TERMINATED = "terminated"

    @classmethod
    def _missing_(cls, value: object) -> SessionStatus | None:
        return plugin_state(cls, value, "session.transitions")


SESSION_TRANSITIONS = registry("session.transitions", {
    SessionStatus.ACTIVE: {
        SessionStatus.ARCHIVED,
        SessionStatus.SUSPENDED,
        SessionStatus.COMPLETED,
        SessionStatus.FAILED,
        SessionStatus.TERMINATED,
    },
    SessionStatus.ARCHIVED: {SessionStatus.ACTIVE, SessionStatus.TERMINATED},
    SessionStatus.SUSPENDED: {SessionStatus.ACTIVE, SessionStatus.TERMINATED},
    SessionStatus.COMPLETED: {SessionStatus.ACTIVE, SessionStatus.ARCHIVED},
    SessionStatus.FAILED: {SessionStatus.ACTIVE, SessionStatus.TERMINATED},
    SessionStatus.TERMINATED: set(),
}, "Session status -> the statuses it may move to. A new key is a new status.")


def validate_session_transition(current: str, new: str) -> None:
    current_s = SessionStatus(current)
    new_s = SessionStatus(new)
    if new_s not in SESSION_TRANSITIONS[current_s]:
        raise StateTransitionError(
            f"session status transition {current_s.value} -> {new_s.value} is not allowed"
        )


class Session:
    def __init__(
        self,
        *,
        session_id: str,
        name: str,
        status: SessionStatus = SessionStatus.ACTIVE,
        root_agent_id: str | None = None,
        workspace_id: str | None = None,
        prompt: str | None = None,
        execution_config: dict | None = None,
        created_at: str | None = None,
        updated_at: str | None = None,
    ) -> None:
        self.id = session_id
        self.name = name
        self.status = status
        self.root_agent_id = root_agent_id
        self.workspace_id = workspace_id
        self.prompt = prompt
        self.execution_config = execution_config or {}
        self.created_at = created_at or iso_now()
        self.updated_at = updated_at or iso_now()

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "name": self.name,
            "status": self.status.value,
            "root_agent_id": self.root_agent_id,
            "workspace_id": self.workspace_id,
            "prompt": self.prompt,
            "execution_config": self.execution_config,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_row(cls, row: dict) -> Session:
        import json

        config_raw = row.get("execution_config") or "{}"
        try:
            execution_config = json.loads(config_raw)
        except json.JSONDecodeError:
            execution_config = {}
        return cls(
            session_id=row["id"],
            name=row["name"],
            status=SessionStatus(row.get("status", "active")),
            root_agent_id=row.get("root_agent_id"),
            workspace_id=row.get("workspace_id"),
            prompt=row.get("prompt"),
            execution_config=execution_config,
            created_at=row.get("created_at"),
            updated_at=row.get("updated_at"),
        )


def new_session_id() -> str:
    return new_id("session")
