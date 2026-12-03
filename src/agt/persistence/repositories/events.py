"""Event store repository (append-only with monotonic sequence numbers)."""

from __future__ import annotations

import json

from agt.persistence.database import Database
from agt.utils import iso_now


class EventRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def append(
        self,
        *,
        event_id: str,
        event_type: str,
        session_id: str | None,
        agent_id: str | None,
        payload: dict,
    ) -> int:
        """Append one event and return its assigned sequence number."""
        await self.db.execute(
            "INSERT INTO events (event_id, event_type, session_id, agent_id, payload, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (event_id, event_type, session_id, agent_id, json.dumps(payload), iso_now()),
        )
        row = await self.db.fetch_one("SELECT seq FROM events WHERE event_id = ?", (event_id,))
        return int(row["seq"]) if row else 0

    async def query(
        self,
        *,
        session_id: str | None = None,
        agent_id: str | None = None,
        event_type: str | None = None,
        after_seq: int = 0,
        limit: int = 200,
        ascending: bool = True,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[int | str] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if event_type:
            clauses.append("event_type = ?")
            params.append(event_type)
        if after_seq:
            clauses.append("seq > ?")
            params.append(after_seq)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        order = "ASC" if ascending else "DESC"
        rows = await self.db.fetch_all(
            f"SELECT * FROM events {where} ORDER BY seq {order} LIMIT ?",
            (*params, limit),
        )
        return [self._decode(row) for row in rows]

    async def max_seq(self) -> int:
        row = await self.db.fetch_one("SELECT COALESCE(MAX(seq), 0) AS seq FROM events")
        return int(row["seq"]) if row else 0

    async def count(self) -> int:
        row = await self.db.fetch_one("SELECT COUNT(*) AS n FROM events")
        return int(row["n"]) if row else 0

    @staticmethod
    def _decode(row: dict) -> dict:
        row = dict(row)
        try:
            row["payload"] = json.loads(row.get("payload") or "{}")
        except json.JSONDecodeError:
            row["payload"] = {}
        return row
