"""Workspace and worktree repositories."""

from __future__ import annotations

from agt.persistence.database import Database
from agt.utils import iso_now


class WorkspaceRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def insert(self, *, workspace_id: str, path: str, name: str | None) -> dict | None:
        existing = await self.get_by_path(path)
        if existing:
            return existing
        await self.db.execute(
            "INSERT INTO workspaces (id, path, name, created_at) VALUES (?, ?, ?, ?)",
            (workspace_id, path, name, iso_now()),
        )
        return await self.get(workspace_id)

    async def get(self, workspace_id: str) -> dict | None:
        return await self.db.fetch_one("SELECT * FROM workspaces WHERE id = ?", (workspace_id,))

    async def get_by_path(self, path: str) -> dict | None:
        return await self.db.fetch_one("SELECT * FROM workspaces WHERE path = ?", (path,))

    async def list_all(self) -> list[dict]:
        return await self.db.fetch_all("SELECT * FROM workspaces ORDER BY created_at")

    async def insert_worktree(
        self,
        *,
        worktree_id: str,
        workspace_id: str,
        agent_id: str | None,
        path: str,
        branch: str | None,
    ) -> None:
        await self.db.execute(
            "INSERT INTO worktrees (id, workspace_id, agent_id, path, branch, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'active', ?)",
            (worktree_id, workspace_id, agent_id, path, branch, iso_now()),
        )

    async def get_worktree(self, worktree_id: str) -> dict | None:
        return await self.db.fetch_one("SELECT * FROM worktrees WHERE id = ?", (worktree_id,))

    async def get_worktree_by_path(self, path: str) -> dict | None:
        return await self.db.fetch_one(
            "SELECT * FROM worktrees WHERE path = ? AND status = 'active'", (path,)
        )

    async def list_worktrees(self, workspace_id: str) -> list[dict]:
        return await self.db.fetch_all(
            "SELECT * FROM worktrees WHERE workspace_id = ? ORDER BY created_at",
            (workspace_id,),
        )

    async def worktree_for_agent(self, agent_id: str) -> dict | None:
        return await self.db.fetch_one(
            "SELECT * FROM worktrees WHERE agent_id = ? AND status = 'active'", (agent_id,)
        )

    async def update_worktree(self, worktree_id: str, **fields: object) -> None:
        if not fields:
            return
        assignments = ", ".join(f"{key} = ?" for key in fields)
        await self.db.execute(
            f"UPDATE worktrees SET {assignments} WHERE id = ?",
            (*fields.values(), worktree_id),
        )

    async def active_worktrees(self) -> list[dict]:
        return await self.db.fetch_all("SELECT * FROM worktrees WHERE status = 'active'")
