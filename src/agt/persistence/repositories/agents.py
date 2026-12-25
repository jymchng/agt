"""Agent repository."""

from __future__ import annotations

from agt.persistence.database import Database
from agt.utils import iso_now


class AgentRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def insert(
        self,
        *,
        agent_id: str,
        session_id: str,
        parent_id: str | None,
        name: str,
        role: str | None,
        status: str,
        model: str | None,
        workspace_path: str | None,
        worktree_id: str | None,
        definition: str | None = None,
        tools: str | None = None,
    ) -> None:
        now = iso_now()
        await self.db.execute(
            "INSERT INTO agents (id, session_id, parent_id, name, role, status,"
            " model, workspace_path, worktree_id, definition, tools, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                agent_id,
                session_id,
                parent_id,
                name,
                role,
                status,
                model,
                workspace_path,
                worktree_id,
                definition,
                tools,
                now,
                now,
            ),
        )

    async def get(self, agent_id: str) -> dict | None:
        return await self.db.fetch_one("SELECT * FROM agents WHERE id = ?", (agent_id,))

    async def list_by_session(self, session_id: str) -> list[dict]:
        return await self.db.fetch_all(
            "SELECT * FROM agents WHERE session_id = ? ORDER BY created_at",
            (session_id,),
        )

    async def list_all(self, statuses: list[str] | None = None) -> list[dict]:
        if statuses:
            placeholders = ",".join("?" for _ in statuses)
            return await self.db.fetch_all(
                f"SELECT * FROM agents WHERE status IN ({placeholders}) ORDER BY created_at",
                tuple(statuses),
            )
        return await self.db.fetch_all("SELECT * FROM agents ORDER BY created_at")

    async def children(self, agent_id: str) -> list[dict]:
        return await self.db.fetch_all(
            "SELECT * FROM agents WHERE parent_id = ? ORDER BY created_at", (agent_id,)
        )

    async def update_fields(self, agent_id: str, **fields: object) -> None:
        if not fields:
            return
        fields["updated_at"] = iso_now()
        assignments = ", ".join(f"{key} = ?" for key in fields)
        await self.db.execute(
            f"UPDATE agents SET {assignments} WHERE id = ?",
            (*fields.values(), agent_id),
        )

    async def count_active_in_session(self, session_id: str, statuses: list[str]) -> int:
        """How many agents of a session are in one of *statuses* (the active ones, which plugins may extend)."""
        placeholders = ",".join("?" for _ in statuses)
        row = await self.db.fetch_one(
            f"SELECT COUNT(*) AS n FROM agents WHERE session_id = ? AND status IN ({placeholders})",
            (session_id, *statuses),
        )
        return int(row["n"]) if row else 0

    async def count_active_global(self, statuses: list[str]) -> int:
        placeholders = ",".join("?" for _ in statuses)
        row = await self.db.fetch_one(
            f"SELECT COUNT(*) AS n FROM agents WHERE status IN ({placeholders})", tuple(statuses)
        )
        return int(row["n"]) if row else 0

    async def delete_by_session(self, session_id: str) -> None:
        await self.db.execute("DELETE FROM agents WHERE session_id = ?", (session_id,))
