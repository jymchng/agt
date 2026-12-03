"""Session repository."""

from __future__ import annotations

from agt.persistence.database import Database
from agt.utils import iso_now


class SessionRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def insert(
        self,
        *,
        session_id: str,
        name: str,
        status: str,
        root_agent_id: str | None,
        workspace_id: str | None,
        prompt: str | None,
        execution_config: str = "{}",
    ) -> None:
        now = iso_now()
        await self.db.execute(
            "INSERT INTO sessions (id, name, status, root_agent_id, workspace_id,"
            " prompt, execution_config, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (session_id, name, status, root_agent_id, workspace_id, prompt, execution_config, now, now),
        )

    async def get(self, session_id: str) -> dict | None:
        return await self.db.fetch_one("SELECT * FROM sessions WHERE id = ?", (session_id,))

    async def list_all(self, statuses: list[str] | None = None) -> list[dict]:
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            return await self.db.fetch_all(
                f"SELECT * FROM sessions WHERE status IN ({placeholders}) ORDER BY created_at DESC",
                tuple(statuses),
            )
        return await self.db.fetch_all("SELECT * FROM sessions ORDER BY created_at DESC")

    async def update_fields(self, session_id: str, **fields: object) -> None:
        if not fields:
            return
        fields["updated_at"] = iso_now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        await self.db.execute(
            f"UPDATE sessions SET {assignments} WHERE id = ?",
            (*fields.values(), session_id),
        )

    async def delete(self, session_id: str) -> None:
        await self.db.execute("DELETE FROM sessions WHERE id = ?", (session_id,))

    async def count_by_status(self, statuses: list[str]) -> int:
        placeholders = ",".join("?" for _ in statuses)
        row = await self.db.fetch_one(
            f"SELECT COUNT(*) AS n FROM sessions WHERE status IN ({placeholders})",
            tuple(statuses),
        )
        return int(row["n"]) if row else 0
