"""Subagent delegation: the ``Task`` tool's daemon side.

A background subagent is a child *session* with lineage back to its parent
(AGENT-01). Delegation creates the child session, submits one prompt to it,
waits for the turn when the caller wants a result, and returns a bounded
summary either way — a subagent must never be able to flood the parent's
context with an enormous report.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from agt.utils import new_id

__all__ = ["MAX_RESULT_CHARS", "DelegationService"]

logger = logging.getLogger(__name__)

#: A child's report is truncated to this many characters, with a pointer to the
#: child session where the rest lives (AGENT-01's "bounded result").
MAX_RESULT_CHARS = 16 * 1024

#: How long a foreground subagent may run before the parent stops waiting.
DEFAULT_TIMEOUT = 900.0


class DelegationService:
    """Create child sessions and run one prompt in them."""

    def __init__(self, runtime) -> None:
        self.runtime = runtime

    async def run(
        self,
        *,
        parent_agent_id: str,
        session_id: str,
        subagent_type: str = "general-purpose",
        description: str = "subagent",
        prompt: str,
        background: bool = False,
        model: str | None = None,
        backend: str | None = None,
        wait_timeout: float = DEFAULT_TIMEOUT,
    ) -> dict:
        """Spawn a child session for *prompt* and return its (bounded) result.

        *backend* names the execution backend the child's own process should
        run under (``"wasmer"`` puts it in a Wasmer sandbox). It lands in the
        child session's ``execution_config``, and the orchestrator applies it
        when it spawns that session's root agent — so the isolation belongs to
        the child, and a grandchild would have to ask for it again.
        """
        parent = await self.runtime.agents.get(parent_agent_id)
        parent_session = await self.runtime.sessions.get(session_id)
        workspace_id = parent_session.get("workspace_id")
        title = f"{description} ({subagent_type})"
        child = await self.runtime.sessions.create(
            title,
            workspace_id=workspace_id,
            model=model or (parent or {}).get("model"),
            execution_config={"backend": backend} if backend else None,
        )
        child_id = child["id"]
        await self.runtime.db.execute(
            "UPDATE sessions SET parent_session_id = ?, background = ?, updated_at = ?"
            " WHERE id = ?",
            (
                session_id,
                1 if background else 0,
                _now(),
                child_id,
            ),
        )
        await self.runtime.items.append(
            session_id,
            "subagent",
            content=title,
            agent_id=parent_agent_id,
            payload={
                "child_session_id": child_id,
                "subagent_type": subagent_type,
                "description": description,
                "background": background,
            },
        )
        await self.runtime.dispatcher.emit(
            "agent.delegated",
            session_id=session_id,
            parent_agent_id=parent_agent_id,
            child_session_id=child_id,
            subagent_type=subagent_type,
            description=description,
        )

        submitted = await self.runtime.turn_engine.submit(
            child_id,
            prompt,
            source="subagent",
            model=model,
            payload={"parent_session_id": session_id, "subagent_type": subagent_type},
        )
        if background:
            return {
                "status": "running in the background",
                "child_session_id": child_id,
                "turn_id": submitted["id"],
                "result": (
                    f"Subagent started in the background as session {child_id}. "
                    "You will be messaged when it finishes."
                ),
            }

        turn = await self._wait(child_id, submitted["id"], wait_timeout)
        text = await self._report(child_id, submitted["id"])
        return {
            "status": turn["status"],
            "child_session_id": child_id,
            "turn_id": submitted["id"],
            "result": text,
            "truncated": len(text) >= MAX_RESULT_CHARS,
        }

    async def _wait(self, session_id: str, turn_id: str, timeout: float) -> dict:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            row = await self.runtime.turn_store.get(turn_id)
            if row is not None and row["status"] in {"completed", "failed", "cancelled"}:
                return row
            if loop.time() > deadline:
                await self.runtime.turn_engine.cancel(
                    session_id, reason="subagent timed out"
                )
                return {"status": "timeout", "id": turn_id, "error": "timed out"}
            await asyncio.sleep(0.1)

    async def _report(self, session_id: str, turn_id: str) -> str:
        """The child's final assistant text, bounded and with a pointer."""
        items = await self.runtime.items.list(session_id, include_hidden=False)
        texts = [
            item.get("content") or ""
            for item in items
            if item.get("kind") == "assistant" and item.get("turn_id") == turn_id
        ]
        text = (texts[-1] if texts else "").strip()
        if len(text) <= MAX_RESULT_CHARS:
            return text
        return (
            text[:MAX_RESULT_CHARS]
            + f"\n\n[result truncated at {MAX_RESULT_CHARS} characters; "
            f"the full transcript is in session {session_id}]"
        )

    async def children(self, session_id: str) -> list[dict[str, Any]]:
        """Child sessions of *session_id*, newest first."""
        return await self.runtime.db.fetch_all(
            "SELECT * FROM sessions WHERE parent_session_id = ? ORDER BY created_at DESC",
            (session_id,),
        )

    @staticmethod
    def new_id(prefix: str = "deleg") -> str:  # pragma: no cover - convenience
        return new_id(prefix)


def _now() -> str:
    from agt.utils import iso_now

    return iso_now()
