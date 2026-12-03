"""TUI state store: a rendering cache, never authoritative state.

The runtime database is the source of truth; this store only mirrors what
the pages need for fast rendering (PRD 17.2).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field


@dataclass
class Notice:
    """A transient line under the status row (``· Session terminated.``)."""

    severity: str
    message: str
    created: float = 0.0


@dataclass
class UIState:
    """Event-fed snapshots of runtime state for TUI rendering."""

    runtime_status: dict = field(default_factory=dict)
    sessions: dict[str, dict] = field(default_factory=dict)
    agents: dict[str, dict] = field(default_factory=dict)
    tasks: dict[str, dict] = field(default_factory=dict)
    approvals: dict[str, dict] = field(default_factory=dict)
    activity: deque = field(default_factory=lambda: deque(maxlen=500))
    notifications_enabled: dict = field(
        default_factory=lambda: {
            "agent_completed": True,
            "agent_failed": True,
            "permission_requested": True,
        }
    )
    connected: bool = False
    #: The active mode's name (``Safe``); the composer's badge shows it.
    mode: str = "Safe"
    #: The spinner frame the status line draws while work runs.
    frame: int = 0
    #: The transient notice under the status row, if any.
    notice: Notice | None = None

    def apply_event(self, envelope: dict) -> dict | None:
        """Update the store from a runtime event; returns touched resource ids."""
        event_type = envelope.get("event_type", "")
        payload = envelope.get("payload", {})
        session_id = envelope.get("session_id")
        agent_id = envelope.get("agent_id")
        self.activity.append(envelope)

        touched: dict = {"event_type": event_type, "session_id": session_id, "agent_id": agent_id}

        if session_id and session_id in self.sessions:
            touched["session"] = self.sessions[session_id]
        if agent_id and agent_id in self.agents:
            touched["agent"] = self.agents[agent_id]

        if event_type == "agent.progress" and agent_id and agent_id in self.agents:
            self.agents[agent_id]["status"] = payload.get("status") or self.agents[agent_id].get("status")
        if (
            event_type
            in {"agent.completed", "agent.failed", "agent.terminated", "agent.interrupted"}
            and agent_id
            and agent_id in self.agents
        ):
            status_map = {
                "agent.completed": "completed",
                "agent.failed": "failed",
                "agent.terminated": "terminated",
                "agent.interrupted": "interrupted",
            }
            self.agents[agent_id]["status"] = status_map[event_type]
        if event_type == "session.completed" and session_id in self.sessions:
            self.sessions[session_id]["status"] = "completed"
        if event_type == "permission.requested":
            request = {
                "id": payload.get("request_id"),
                "agent_id": agent_id,
                "session_id": session_id,
                "category": payload.get("category"),
                "operation": payload.get("operation"),
                "args": payload.get("args"),
                "reason": payload.get("reason"),
            }
            self.approvals[request["id"]] = request
        if event_type in {"permission.approved", "permission.rejected"}:
            self.approvals.pop(payload.get("request_id"), None)
        return touched

    def replace_sessions(self, rows: list[dict]) -> None:
        self.sessions = {row["id"]: row for row in rows}

    def replace_agents(self, rows: list[dict]) -> None:
        self.agents = {row["id"]: row for row in rows}

    def replace_tasks(self, rows: list[dict]) -> None:
        self.tasks = {row["id"]: row for row in rows}

    def replace_approvals(self, rows: list[dict]) -> None:
        self.approvals = {row["id"]: row for row in rows}

    # ── derived counts for the status line ───────────────────────────────────

    #: The agent statuses that count as "at work".
    LIVE_AGENT_STATUSES = (
        "created",
        "starting",
        "idle",
        "running",
        "waiting",
        "blocked",
    )

    def running_agents(self) -> int:
        return sum(
            1 for row in self.agents.values() if row.get("status") in self.LIVE_AGENT_STATUSES
        )

    def active_sessions(self) -> int:
        return sum(
            1
            for row in self.sessions.values()
            if row.get("status") not in ("terminated", "archived", "completed", "failed")
        )
