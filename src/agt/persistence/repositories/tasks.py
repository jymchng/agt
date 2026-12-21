"""Task repository."""

from __future__ import annotations

import json

from agt.persistence.database import Database
from agt.utils import iso_now


class TaskRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def insert(
        self,
        *,
        task_id: str,
        session_id: str,
        agent_id: str | None,
        parent_task_id: str | None,
        title: str,
        description: str | None,
        depends_on: list[str],
    ) -> None:
        await self.db.execute(
            "INSERT INTO tasks (id, session_id, agent_id, parent_task_id, title,"
            " description, status, progress, depends_on, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, 'pending', 0, ?, ?)",
            (
                task_id,
                session_id,
                agent_id,
                parent_task_id,
                title,
                description,
                json.dumps(depends_on),
                iso_now(),
            ),
        )

    async def get(self, task_id: str) -> dict | None:
        row = await self.db.fetch_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        return self._decode(row)

    async def list_all(
        self,
        session_id: str | None = None,
        agent_id: str | None = None,
        status: str | None = None,
    ) -> list[dict]:
        clauses: list[str] = []
        params: list[str] = []
        if session_id:
            clauses.append("session_id = ?")
            params.append(session_id)
        if agent_id:
            clauses.append("agent_id = ?")
            params.append(agent_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = await self.db.fetch_all(
            f"SELECT * FROM tasks {where} ORDER BY created_at", tuple(params)
        )
        return [decoded for row in rows if (decoded := self._decode(row)) is not None]

    async def update_fields(self, task_id: str, **fields: object) -> None:
        if not fields:
            return
        if isinstance(fields.get("depends_on"), list):
            fields["depends_on"] = json.dumps(fields["depends_on"])
        assignments = ", ".join(f"{key} = ?" for key in fields)
        await self.db.execute(
            f"UPDATE tasks SET {assignments} WHERE id = ?",
            (*fields.values(), task_id),
        )

    async def delete_by_session(self, session_id: str) -> None:
        await self.db.execute("DELETE FROM tasks WHERE session_id = ?", (session_id,))

    @staticmethod
    def _decode(row: dict | None) -> dict | None:
        if row is None:
            return None
        row = dict(row)
        try:
            row["depends_on"] = json.loads(row.get("depends_on") or "[]")
        except json.JSONDecodeError:
            row["depends_on"] = []
        return row
