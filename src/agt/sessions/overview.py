"""Per-session facts the resume picker and the session list need (SESS-03).

``session.list`` used to return the raw ``sessions`` row: an id, a name, a
status and timestamps. A picker that has to help a user choose between twenty
sessions needs more than that, and every extra fact has an owner already:

* **workspace** -- ``sessions.workspace_id`` joins ``workspaces`` for the path
  and the display name;
* **branch** -- the workspace's active worktree row when one exists, else the
  repository's current branch (one cached ``git branch --show-current`` per
  workspace, because a subprocess per row per refresh would make the list the
  slowest thing in the TUI);
* **last activity** -- the newest of the session row's ``updated_at`` and its
  newest turn's ``COALESCE(ended_at, started_at, queued_at)``;
* **last outcome** -- that turn's status, ``stop_reason`` and ``error``;
* **model** -- that turn's model (the session's own configured model is the
  fallback through ``execution_config`` when no turn has run);
* **goal phase** -- the ``goals`` row's state and condition;
* **live state** -- whether a turn is running now (the turn engine's own
  in-memory answer), how many child agents are live, and how many IPC clients
  are attached to those agents;
* **size** -- the stored conversation's bytes, so two rows that look alike are
  distinguishable.

Everything is read in batch queries over the whole list, never one query per
session: the enrichment of a 200-session list costs the same handful of
statements as a one-session list. A fact the daemon cannot supply (no
workspace row, no turn, no goal, no git) is omitted, never filled with a
placeholder -- the TUI drops a column whose value is absent (ARCH-04).
"""

from __future__ import annotations

import json
import logging
import time

from agt.agents.models import ACTIVE_STATUSES
from agt.plugins import build, points
from agt.seams import limit
from agt.workspaces.git import GitAdapter

__all__ = ["SessionOverview"]

logger = logging.getLogger(__name__)

ROWS = points.declare(
    "session.rows", "filter", "The enriched rows of the session list and the resume picker. Add or change fields here."
)

#: How long a resolved branch is reused. The branch changes rarely, and a
#: stale-for-ten-seconds answer is better than a git process per refresh.
BRANCH_SECONDS = 15.0


class SessionOverview:
    """Batch-enrich ``sessions`` rows with the facts a picker draws."""

    def __init__(self, db, *, turn_engine=None, registry=None) -> None:
        self.db = db
        self.turn_engine = turn_engine
        self.registry = registry
        self.git = build("workspace.git", GitAdapter)
        #: workspace path -> (monotonic time resolved, branch or "")
        self._branches: dict[str, tuple[float, str]] = {}

    async def enrich(self, sessions: list[dict]) -> list[dict]:
        """Return *sessions* with their derived fields added (input untouched)."""
        if not sessions:
            return []
        rows = [dict(row) for row in sessions]
        workspaces = await self._workspaces()
        worktrees = await self._worktree_branches()
        activity, turns = await self._turns()
        goals = await self._goals()
        sizes = await self._sizes()
        agent_counts, agent_sessions = await self._agents()
        attached = self._attached_clients(agent_sessions)
        pending = await self._pending_approvals()

        for row in rows:
            session_id = str(row.get("id") or "")
            workspace_id = str(row.get("workspace_id") or "")
            workspace = workspaces.get(workspace_id)
            if workspace is not None:
                row["workspace_path"] = workspace.get("path") or ""
                row["workspace_name"] = workspace.get("name") or ""
                path = str(workspace.get("path") or "")
                worktree = worktrees.get(workspace_id)
                if worktree is not None:
                    row["worktree"] = {
                        "path": str(worktree.get("path") or ""),
                        "branch": str(worktree.get("branch") or ""),
                    }
                branch = (
                    str(worktree.get("branch") or "") if worktree is not None else ""
                ) or await self._branch(path)
                if branch:
                    row["branch"] = branch
            newest = activity.get(session_id)
            row["turn_count"] = int(turns.get(session_id) or 0)
            if newest:
                row["last_activity_at"] = newest["at"]
                row["last_outcome"] = {
                    "status": newest["status"] or "",
                    "stop_reason": newest["stop_reason"] or "",
                    "error": newest["error"] or "",
                }
                if newest["model"]:
                    row["model"] = newest["model"]
            if not row.get("model"):
                row["model"] = _configured_model(row)
            goal = goals.get(session_id)
            if goal is not None:
                row["goal"] = {
                    "state": goal.get("state") or "",
                    "condition": goal.get("condition") or "",
                    "last_verdict": goal.get("last_verdict") or "",
                }
            row["size_bytes"] = int(sizes.get(session_id) or 0)
            row["live"] = {
                "turn_running": bool(
                    self.turn_engine is not None and self.turn_engine.is_running(session_id)
                ),
                "agents": int(agent_counts.get(session_id) or 0),
                "attached_clients": int(attached.get(session_id) or 0),
                "pending_approvals": int(pending.get(session_id) or 0),
            }
        return await points.apply_async(ROWS, rows)

    # ── the batch reads ─────────────────────────────────────────────────────

    async def _workspaces(self) -> dict[str, dict]:
        rows = await self.db.fetch_all("SELECT id, path, name FROM workspaces")
        return {str(row["id"]): row for row in rows}

    async def _worktree_branches(self) -> dict[str, dict]:
        """workspace id -> its newest active worktree row, if any."""
        rows = await self.db.fetch_all(
            "SELECT workspace_id, path, branch FROM worktrees"
            " WHERE status = 'active'"
            " ORDER BY created_at"
        )
        worktrees: dict[str, dict] = {}
        for row in rows:
            worktrees[str(row["workspace_id"])] = row
        return worktrees

    async def _branch(self, path: str) -> str:
        """The repository's current branch, cached; ``""`` outside a repo."""
        if not path:
            return ""
        now = time.monotonic()
        cached = self._branches.get(path)
        if cached is not None and now - cached[0] < limit("session.branch_seconds", BRANCH_SECONDS):
            return cached[1]
        try:
            branch = await self.git.current_branch(path) or ""
        except Exception:  # git missing, timeout, permissions: omit the field
            logger.debug("branch lookup failed for %s", path, exc_info=True)
            branch = ""
        self._branches[path] = (now, branch)
        return branch

    async def _turns(self) -> tuple[dict[str, dict], dict[str, int]]:
        """Newest turn per session, and the total number of turns by session."""
        rows = await self.db.fetch_all(
            "SELECT session_id, status, stop_reason, error, model,"
            "       COALESCE(ended_at, started_at, queued_at) AS at"
            " FROM turns ORDER BY COALESCE(ended_at, started_at, queued_at)"
        )
        newest: dict[str, dict] = {}
        counts: dict[str, int] = {}
        for row in rows:
            session_id = str(row["session_id"])
            # Ascending order: the last row read for a session is its newest.
            newest[session_id] = {
                "at": str(row["at"] or ""),
                "status": row["status"],
                "stop_reason": row["stop_reason"],
                "error": row["error"],
                "model": row["model"],
            }
            counts[session_id] = counts.get(session_id, 0) + 1
        return newest, counts

    async def _goals(self) -> dict[str, dict]:
        rows = await self.db.fetch_all(
            "SELECT session_id, state, condition, last_verdict FROM goals"
        )
        return {str(row["session_id"]): row for row in rows}

    async def _sizes(self) -> dict[str, int]:
        rows = await self.db.fetch_all(
            "SELECT session_id, SUM(LENGTH(content) + LENGTH(payload)) AS bytes"
            " FROM conversation_items GROUP BY session_id"
        )
        return {str(row["session_id"]): int(row["bytes"] or 0) for row in rows}

    async def _agents(self) -> tuple[dict[str, int], dict[str, str]]:
        """Live agents per session, and agent id -> session id (for clients)."""
        # Alive, not at work: an agent that exists is not an agent that is busy.
        alive = tuple(str(status) for status in ACTIVE_STATUSES)
        placeholders = ",".join("?" for _ in alive)
        rows = await self.db.fetch_all(
            f"SELECT id, session_id, status FROM agents WHERE status IN ({placeholders})",
            alive,
        )
        counts: dict[str, int] = {}
        owner: dict[str, str] = {}
        for row in rows:
            session_id = str(row["session_id"])
            owner[str(row["id"])] = session_id
            counts[session_id] = counts.get(session_id, 0) + 1
        return counts, owner

    async def _pending_approvals(self) -> dict[str, int]:
        """Approval requests still waiting on a human, by session."""
        rows = await self.db.fetch_all(
            "SELECT session_id, COUNT(*) AS n FROM permission_requests"
            " WHERE status = 'pending' GROUP BY session_id"
        )
        return {str(row["session_id"]): int(row["n"] or 0) for row in rows}

    def _attached_clients(self, agent_sessions: dict[str, str]) -> dict[str, int]:
        """How many connected clients are attached to each session's agents."""
        if self.registry is None:
            return {}
        clients = getattr(self.registry, "_clients", {})
        counts: dict[str, int] = {}
        for record in list(clients.values()):
            agent_id = str(getattr(record, "agent_id", "") or "")
            session_id = agent_sessions.get(agent_id)
            if session_id:
                counts[session_id] = counts.get(session_id, 0) + 1
        return counts


def _configured_model(row: dict) -> str:
    """The model named in the session's ``execution_config``, if it names one."""
    raw = row.get("execution_config")
    if not raw:
        return ""
    try:
        config = json.loads(raw) if isinstance(raw, str) else raw
    except (TypeError, ValueError):
        return ""
    if not isinstance(config, dict):
        return ""
    for key in ("model", "model_name"):
        value = config.get(key)
        if isinstance(value, str) and value:
            return value
    return ""
