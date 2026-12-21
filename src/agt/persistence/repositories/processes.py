"""Process instance repository."""

from __future__ import annotations

import json

from agt.persistence.database import Database
from agt.utils import iso_now


class ProcessRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def insert(
        self,
        *,
        instance_id: str,
        agent_id: str,
        session_id: str | None,
        parent_instance_id: str | None,
        status: str,
        argv: list[str],
        restart_count: int = 0,
    ) -> None:
        await self.db.execute(
            "INSERT INTO processes (instance_id, agent_id, session_id, parent_instance_id,"
            " status, argv, restart_count, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                instance_id,
                agent_id,
                session_id,
                parent_instance_id,
                status,
                json.dumps(argv),
                restart_count,
                iso_now(),
            ),
        )

    async def get(self, instance_id: str) -> dict | None:
        row = await self.db.fetch_one(
            "SELECT * FROM processes WHERE instance_id = ?", (instance_id,)
        )
        return self._decode(row)

    async def latest_for_agent(self, agent_id: str) -> dict | None:
        row = await self.db.fetch_one(
            "SELECT * FROM processes WHERE agent_id = ? ORDER BY created_at DESC LIMIT 1",
            (agent_id,),
        )
        return self._decode(row)

    async def list_by_agent(self, agent_id: str) -> list[dict]:
        rows = await self.db.fetch_all(
            "SELECT * FROM processes WHERE agent_id = ? ORDER BY created_at", (agent_id,)
        )
        return [decoded for row in rows if (decoded := self._decode(row)) is not None]

    async def list_by_status(self, statuses: list[str]) -> list[dict]:
        placeholders = ",".join("?" for _ in statuses)
        rows = await self.db.fetch_all(
            f"SELECT * FROM processes WHERE status IN ({placeholders}) ORDER BY created_at",
            tuple(statuses),
        )
        return [decoded for row in rows if (decoded := self._decode(row)) is not None]

    async def update_fields(self, instance_id: str, **fields: object) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{key} = ?" for key in fields)
        await self.db.execute(
            f"UPDATE processes SET {assignments} WHERE instance_id = ?",
            (*fields.values(), instance_id),
        )

    async def delete_by_agent(self, agent_id: str) -> None:
        await self.db.execute("DELETE FROM processes WHERE agent_id = ?", (agent_id,))

    @staticmethod
    def _decode(row: dict | None) -> dict | None:
        if row is None:
            return None
        row = dict(row)
        try:
            row["argv"] = json.loads(row.get("argv") or "[]")
        except json.JSONDecodeError:
            row["argv"] = []
        return row
