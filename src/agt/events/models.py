"""Runtime event models."""

from __future__ import annotations

import fnmatch
from typing import Any

from pydantic import BaseModel, Field

from agt.utils import iso_now, new_id

# Runtime event types (PRD section 7.1)
RUNTIME_STARTED = "runtime.started"
RUNTIME_STOPPED = "runtime.stopped"
SESSION_CREATED = "session.created"
SESSION_UPDATED = "session.updated"
SESSION_COMPLETED = "session.completed"
SESSION_FAILED = "session.failed"
AGENT_SPAWNED = "agent.spawned"
AGENT_STARTED = "agent.started"
AGENT_READY = "agent.ready"
AGENT_PROGRESS = "agent.progress"
AGENT_MESSAGE = "agent.message"
AGENT_COMPLETED = "agent.completed"
AGENT_FAILED = "agent.failed"
AGENT_INTERRUPTED = "agent.interrupted"
AGENT_TERMINATED = "agent.terminated"
TASK_CREATED = "task.created"
TASK_ASSIGNED = "task.assigned"
TASK_PROGRESS = "task.progress"
TASK_COMPLETED = "task.completed"
TASK_FAILED = "task.failed"
TOOL_STARTED = "tool.execution.started"
TOOL_OUTPUT = "tool.execution.output"
TOOL_COMPLETED = "tool.execution.completed"
TOOL_FAILED = "tool.execution.failed"
PERMISSION_REQUESTED = "permission.requested"
PERMISSION_APPROVED = "permission.approved"
PERMISSION_REJECTED = "permission.rejected"
PROCESS_STARTED = "process.started"
PROCESS_EXITED = "process.exited"
PROCESS_RESTARTED = "process.restarted"
WORKSPACE_UPDATED = "workspace.updated"
WORKTREE_CREATED = "workspace.worktree.created"
WORKTREE_REMOVED = "workspace.worktree.removed"


class EventEnvelope(BaseModel):
    """Envelope for every runtime event (PRD section 7.2)."""

    event_id: str = Field(default_factory=lambda: new_id("evt"))
    event_type: str
    timestamp: str = Field(default_factory=iso_now)
    session_id: str | None = None
    agent_id: str | None = None
    seq: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)

    def matches(self, pattern: str) -> bool:
        """True when this event matches a subscription pattern."""
        if pattern == "*" or pattern == self.event_type:
            return True
        if pattern.endswith(".*"):
            prefix = pattern[:-1]
            return self.event_type.startswith(prefix)
        return fnmatch.fnmatchcase(self.event_type, pattern)


def make_event(
    event_type: str,
    *,
    session_id: str | None = None,
    agent_id: str | None = None,
    **payload: Any,
) -> EventEnvelope:
    """Convenience builder for runtime events."""
    return EventEnvelope(
        event_type=event_type, session_id=session_id, agent_id=agent_id, payload=payload
    )
