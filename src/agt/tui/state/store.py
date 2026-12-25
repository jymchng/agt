"""TUI state store: a rendering cache, never authoritative state.

The runtime database is the source of truth; this store only mirrors what
the pages need for fast rendering (PRD 17.2).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from agt.plugins import points

REFRESHES = points.declare(
    "tui.event.refreshes", "filter", "Whether an event makes a session page read the daemon again (context: envelope)."
)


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
    #: Whether the page on screen is running a turn. The footer's ``esc to
    #: interrupt`` reads this: ``runtime_status`` reports *agents* that are
    #: working, and a session page's turn can run while every agent row still
    #: reads idle, which left the footer offering no stop key for a turn the user
    #: was watching (REND-05, live 2026-12-07 capture).
    turn_running: bool = False
    #: The spinner frame the status line draws while work runs.
    frame: int = 0
    #: The transient notice under the status row, if any.
    notice: Notice | None = None

    def apply_event(self, envelope: dict) -> dict | None:
        """Update the store from a runtime event; returns touched resource ids.

        A page must not treat a non-``None`` answer as "re-read the session":
        this returns a dict for *every* event, including each streamed
        ``turn.delta`` token. Use :func:`changes_the_session` for that decision —
        refetching on every token was the TUI's stutter.
        """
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


#: Events that change what a session page must re-read from the daemon. The
#: transcript itself is *not* here: it is rebuilt from ``items.list`` when an
#: item lands, and a tool row is drawn from the event. In particular every
#: ``turn.delta`` (one per streamed token) is excluded — a page that refetched
#: on those did eight round-trips and a full re-render per token, which is what
#: made the TUI feel heavier than the reference.
SESSION_CHANGING_EVENTS = frozenset(
    {
        "session.completed",
        "session.updated",
        "session.archived",
        "session.mode_changed",
        "session.mode",
        "session.plan_updated",
        "session.plan_decided",
        "session.model_changed",
        "session.workspace_changed",
        "agent.created",
        "agent.started",
        "agent.completed",
        "agent.failed",
        "agent.terminated",
        "agent.interrupted",
        "permission.approved",
        "permission.rejected",
        # A process starting or ending changes the footer's background pills
        # (``N shells``/``N monitors``), which the page re-reads from
        # ``runtime.status`` when it refreshes. Without these the pill stayed at
        # ``1 shell`` for a shell that had already exited (BG-01).
        "process.started",
        "process.exited",
        "process.restarted",
    }
)


def changes_the_session(envelope: dict) -> bool:
    """Whether *envelope* means a session page must re-read the daemon.

    The cheap answer the page needs on every frame: an event that only streams
    text, or that the store already folded in, does not earn the round-trip.
    """
    return points.apply(REFRESHES, _changes_the_session(envelope), envelope=envelope)


def _changes_the_session(envelope: dict) -> bool:
    if envelope.get("event_type") in SESSION_CHANGING_EVENTS:
        return True
    # A new conversation item is what the transcript is built from, so the page
    # reads it back; a *delta* of one is not.
    return envelope.get("event_type") in {
        "item.appended",
        "turn.completed",
        "turn.failed",
        "turn.cancelled",
    }
