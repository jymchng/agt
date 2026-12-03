"""Broker persistence: durable queue metadata and message delivery state."""

from __future__ import annotations

import json

from agt.persistence.database import Database
from agt.utils import iso_now


class BrokerRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def save_queue(
        self,
        name: str,
        *,
        durable: bool,
        capacity: int,
        visibility_timeout: float,
        max_retries: int,
    ) -> None:
        await self.db.execute(
            "INSERT INTO broker_queues (name, durable, capacity, visibility_timeout,"
            " max_retries, created_at) VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(name) DO NOTHING",
            (name, int(durable), capacity, visibility_timeout, max_retries, iso_now()),
        )

    async def load_queues(self) -> list[dict]:
        return await self.db.fetch_all("SELECT * FROM broker_queues")

    async def delete_queue(self, name: str) -> None:
        await self.db.execute_many(
            [
                ("DELETE FROM broker_messages WHERE queue = ?", (name,)),
                ("DELETE FROM broker_queues WHERE name = ?", (name,)),
            ]
        )

    async def drain_queue(self, name: str) -> int:
        rows = await self.db.fetch_all(
            "SELECT COUNT(*) AS n FROM broker_messages WHERE queue = ?", (name,)
        )
        await self.db.execute("DELETE FROM broker_messages WHERE queue = ?", (name,))
        return int(rows[0]["n"]) if rows else 0

    async def save_message(
        self,
        *,
        message_id: str,
        queue: str,
        payload: dict,
        max_retries: int,
        expire_at: str | None,
    ) -> None:
        await self.db.execute(
            "INSERT INTO broker_messages (message_id, queue, payload, state, retries,"
            " max_retries, created_at, expire_at) VALUES (?, ?, ?, 'pending', 0, ?, ?, ?)",
            (message_id, queue, json.dumps(payload), max_retries, iso_now(), expire_at),
        )

    async def message_exists(self, message_id: str, queue: str) -> bool:
        row = await self.db.fetch_one(
            "SELECT 1 AS ok FROM broker_messages WHERE message_id = ? AND queue = ?",
            (message_id, queue),
        )
        return row is not None

    async def pending_messages(self, queue: str) -> list[dict]:
        rows = await self.db.fetch_all(
            "SELECT * FROM broker_messages WHERE queue = ? AND state = 'pending' ORDER BY created_at",
            (queue,),
        )
        return [self._decode(row) for row in rows]

    async def pending_messages_all(self) -> list[dict]:
        """All unacknowledged durable messages (pending + inflight) for recovery."""
        rows = await self.db.fetch_all(
            "SELECT * FROM broker_messages WHERE state IN ('pending', 'inflight')"
            " ORDER BY queue, created_at"
        )
        return [self._decode(row) for row in rows]

    async def inflight_messages(self, queue: str) -> list[dict]:
        rows = await self.db.fetch_all(
            "SELECT * FROM broker_messages WHERE queue = ? AND state = 'inflight' ORDER BY created_at",
            (queue,),
        )
        return [self._decode(row) for row in rows]

    async def update_message(self, message_id: str, queue: str, **fields: object) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{key} = ?" for key in fields)
        await self.db.execute(
            f"UPDATE broker_messages SET {assignments} WHERE message_id = ? AND queue = ?",
            (*fields.values(), message_id, queue),
        )

    async def delete_message(self, message_id: str, queue: str) -> None:
        await self.db.execute(
            "DELETE FROM broker_messages WHERE message_id = ? AND queue = ?",
            (message_id, queue),
        )

    async def queue_depth(self, queue: str) -> dict:
        row = await self.db.fetch_one(
            "SELECT state, COUNT(*) AS n FROM broker_messages WHERE queue = ? GROUP BY state",
            (queue,),
        )
        row_all = await self.db.fetch_all(
            "SELECT state, COUNT(*) AS n FROM broker_messages WHERE queue = ? GROUP BY state",
            (queue,),
        )
        counts = {r["state"]: int(r["n"]) for r in row_all}
        _ = row
        total = sum(counts.values())
        return {"pending": counts.get("pending", 0), "inflight": counts.get("inflight", 0), "total": total}

    @staticmethod
    def _decode(row: dict) -> dict:
        row = dict(row)
        try:
            row["payload"] = json.loads(row.get("payload") or "{}")
        except json.JSONDecodeError:
            row["payload"] = {}
        return row
