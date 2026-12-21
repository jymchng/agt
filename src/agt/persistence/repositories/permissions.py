"""Permission request repository."""

from __future__ import annotations

import json

from agt.persistence.database import Database
from agt.utils import iso_now


class PermissionRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def insert(
        self,
        *,
        request_id: str,
        session_id: str | None,
        agent_id: str | None,
        category: str,
        operation: str,
        args: dict,
        reason: str | None,
    ) -> None:
        await self.db.execute(
            "INSERT INTO permission_requests (id, session_id, agent_id, category,"
            " operation, args, reason, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
            (request_id, session_id, agent_id, category, operation, json.dumps(args), reason, iso_now()),
        )

    async def get(self, request_id: str) -> dict | None:
        row = await self.db.fetch_one(
            "SELECT * FROM permission_requests WHERE id = ?", (request_id,)
        )
        return self._decode(row)

    async def list_pending(self) -> list[dict]:
        rows = await self.db.fetch_all(
            "SELECT * FROM permission_requests WHERE status = 'pending' ORDER BY created_at"
        )
        return [decoded for row in rows if (decoded := self._decode(row)) is not None]

    async def list_recent(self, limit: int = 100) -> list[dict]:
        rows = await self.db.fetch_all(
            "SELECT * FROM permission_requests ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        return [decoded for row in rows if (decoded := self._decode(row)) is not None]

    async def resolve(
        self, request_id: str, status: str, resolved_by: str, note: str | None = None
    ) -> None:
        await self.db.execute(
            "UPDATE permission_requests SET status = ?, resolved_at = ?, resolved_by = ?,"
            " note = ? WHERE id = ?",
            (status, iso_now(), resolved_by, note, request_id),
        )

    @staticmethod
    def _decode(row: dict | None) -> dict | None:
        if row is None:
            return None
        row = dict(row)
        try:
            row["args"] = json.loads(row.get("args") or "{}")
        except json.JSONDecodeError:
            row["args"] = {}
        return row
