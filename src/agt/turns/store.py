"""Turn records: the daemon's queue and the durable turn log (WP1/WP5).

A **turn** is one model-facing unit of work: a user prompt, a queued prompt
delivered mid-turn, a background notice, a monitor batch, a scheduled prompt, a
goal evaluation, or a subagent run. The queue is daemon-owned so every attached
client sees the same queued turns and interrupt/steer semantics are identical
across clients (ARCH-02, D9).

Statuses: ``queued`` → ``running`` → ``completed`` | ``failed`` | ``cancelled``.
"""

from __future__ import annotations

import builtins
import json
from dataclasses import dataclass, field
from typing import Any

from agt.plugins import points
from agt.utils import iso_now, new_id

__all__ = ["TurnRecord", "TurnStore"]

CREATING = points.declare(
    "turn.creating", "filter", "A TurnRecord about to be queued, whatever submitted it (context: store)."
)

TURN_STATUSES = ("queued", "running", "completed", "failed", "cancelled")


@dataclass
class TurnRecord:
    id: str
    session_id: str
    prompt: str
    source: str = "user"
    status: str = "queued"
    agent_id: str | None = None
    permission_mode: str | None = None
    model: str | None = None
    effort: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    cost_micro_usd: int | None = None
    stop_reason: str | None = None
    error: str | None = None
    queued_at: str = ""
    started_at: str | None = None
    ended_at: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "prompt": self.prompt,
            "source": self.source,
            "status": self.status,
            "agent_id": self.agent_id,
            "permission_mode": self.permission_mode,
            "model": self.model,
            "effort": self.effort,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cost_micro_usd": self.cost_micro_usd,
            "stop_reason": self.stop_reason,
            "error": self.error,
            "queued_at": self.queued_at,
            "started_at": self.started_at,
            "ended_at": self.ended_at,
            "payload": self.payload,
        }


class TurnStore:
    """Durable turn queue and log."""

    def __init__(self, db) -> None:
        self.db = db

    async def enqueue(
        self,
        *,
        session_id: str,
        prompt: str,
        source: str = "user",
        agent_id: str | None = None,
        permission_mode: str | None = None,
        model: str | None = None,
        effort: str | None = None,
        turn_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> dict:
        record = TurnRecord(
            id=turn_id or new_id("turn"),
            session_id=session_id,
            prompt=prompt,
            source=source,
            agent_id=agent_id,
            permission_mode=permission_mode,
            model=model,
            effort=effort,
            queued_at=iso_now(),
            payload=payload or {},
        )
        record = await points.apply_async(CREATING, record, store=self)
        await self.db.execute(
            "INSERT INTO turns (id, session_id, agent_id, source, prompt, status, permission_mode,"
            " model, effort, queued_at, payload) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)",
            (
                record.id,
                record.session_id,
                record.agent_id,
                record.source,
                record.prompt,
                record.permission_mode,
                record.model,
                record.effort,
                record.queued_at,
                json.dumps(record.payload, default=str),
            ),
        )
        return record.to_dict()

    @staticmethod
    def _decode(row: dict | None) -> dict | None:
        """The row with its JSON ``payload`` column decoded (COMP-17).

        ``payload`` is where a turn's structured file references live, so the
        engine can read them back after a restart without re-parsing a string
        at every call site. A malformed value is an empty object rather than a
        crash: the words of the prompt are still there and still runnable.
        """
        if row is None:
            return None
        raw = row.get("payload")
        if isinstance(raw, str):
            try:
                row = {**row, "payload": json.loads(raw or "{}")}
            except (TypeError, ValueError):
                row = {**row, "payload": {}}
        return row

    async def get(self, turn_id: str) -> dict | None:
        return self._decode(await self.db.fetch_one("SELECT * FROM turns WHERE id = ?", (turn_id,)))

    async def list(self, session_id: str, *, status: str | None = None, limit: int = 200) -> builtins.list[dict]:
        if status:
            rows = await self.db.fetch_all(
                "SELECT * FROM turns WHERE session_id = ? AND status = ? ORDER BY queued_at LIMIT ?",
                (session_id, status, limit),
            )
        else:
            rows = await self.db.fetch_all(
                "SELECT * FROM turns WHERE session_id = ? ORDER BY queued_at LIMIT ?",
                (session_id, limit),
            )
        return [self._decode(row) or {} for row in rows]

    async def next_queued(self, session_id: str) -> dict | None:
        return self._decode(
            await self.db.fetch_one(
                "SELECT * FROM turns WHERE session_id = ? AND status = 'queued'"
                " ORDER BY queued_at, rowid LIMIT 1",
                (session_id,),
            )
        )

    async def running(self, session_id: str) -> dict | None:
        return self._decode(
            await self.db.fetch_one(
                "SELECT * FROM turns WHERE session_id = ? AND status = 'running'"
                " ORDER BY started_at DESC LIMIT 1",
                (session_id,),
            )
        )

    async def update(self, turn_id: str, **fields: Any) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{key} = ?" for key in fields)
        await self.db.execute(
            f"UPDATE turns SET {assignments} WHERE id = ?", (*fields.values(), turn_id)
        )

    async def mark_running(self, turn_id: str) -> None:
        await self.update(turn_id, status="running", started_at=iso_now())

    async def finish(
        self,
        turn_id: str,
        *,
        status: str = "completed",
        stop_reason: str | None = None,
        error: str | None = None,
        usage: dict | None = None,
    ) -> None:
        fields: dict[str, Any] = {"status": status, "ended_at": iso_now()}
        if stop_reason:
            fields["stop_reason"] = stop_reason
        if error:
            fields["error"] = error
        for key in (
            "input_tokens",
            "output_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "cost_micro_usd",
        ):
            if usage and usage.get(key) is not None:
                fields[key] = usage[key]
        await self.update(turn_id, **fields)

    async def remove(self, turn_id: str) -> dict | None:
        """Take a queued turn back; returns the removed row."""
        row = await self.get(turn_id)
        if row is None or row["status"] != "queued":
            return None
        await self.db.execute("DELETE FROM turns WHERE id = ? AND status = 'queued'", (turn_id,))
        return row

    async def queued_count(self, session_id: str, *, source: str | None = None) -> int:
        if source is None:
            row = await self.db.fetch_one(
                "SELECT COUNT(*) AS n FROM turns WHERE session_id = ? AND status = 'queued'",
                (session_id,),
            )
        else:
            row = await self.db.fetch_one(
                "SELECT COUNT(*) AS n FROM turns WHERE session_id = ? AND status = 'queued'"
                " AND source = ?",
                (session_id, source),
            )
        return int(row["n"]) if row else 0

    async def queued(self, session_id: str, *, source: str | None = None) -> builtins.list[dict]:
        """Queued turns oldest first, optionally only one ``source``.

        The queue is shared: a user's prompt, a steered message and a notice the
        daemon enqueued for itself are all rows here. A caller that draws *the
        user's* queue passes ``source="user"`` so the others are never listed
        (COMP-28).
        """
        if source is None:
            rows = await self.db.fetch_all(
                "SELECT * FROM turns WHERE session_id = ? AND status = 'queued'"
                " ORDER BY queued_at, rowid",
                (session_id,),
            )
        else:
            rows = await self.db.fetch_all(
                "SELECT * FROM turns WHERE session_id = ? AND status = 'queued'"
                " AND source = ? ORDER BY queued_at, rowid",
                (session_id, source),
            )
        return [decoded for row in rows if (decoded := self._decode(row)) is not None]
