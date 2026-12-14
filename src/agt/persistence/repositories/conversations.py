"""Conversation history repository."""

from __future__ import annotations

from agt.persistence.database import Database
from agt.utils import iso_now, new_id


class ConversationRepository:
    def __init__(self, db: Database) -> None:
        self.db = db

    async def append(
        self, *, session_id: str, agent_id: str | None, role: str, content: str
    ) -> str:
        message_id = new_id("cnv")
        await self.db.execute(
            "INSERT INTO conversations (id, session_id, agent_id, role, content, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (message_id, session_id, agent_id, role, content, iso_now()),
        )
        return message_id

    async def copy_session(self, source_session_id: str, target_session_id: str, agent_id: str | None) -> int:
        """Copy every conversation row, preserving role/content/time metadata.

        Message ids are regenerated for the target session; source rows remain
        independent and unchanged.
        """
        rows = await self.db.fetch_all(
            "SELECT role, content, created_at FROM conversations "
            "WHERE session_id = ? ORDER BY rowid",
            (source_session_id,),
        )
        if rows:
            await self.db.execute_many([
                (
                    "INSERT INTO conversations (id, session_id, agent_id, role, content, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (new_id("cnv"), target_session_id, agent_id, row["role"], row["content"], row["created_at"]),
                )
                for row in rows
            ])
        return len(rows)

    async def delete_in_session(self, session_id: str, message_id: str) -> bool:
        """Remove *message_id* only if it belongs to *session_id*.

        ``/undo`` must never reach into another session: the id comes from a
        caller that could be looking at a different page than the one it names,
        so ownership is part of the delete rather than a separate check.
        """
        existing = await self.db.fetch_one(
            "SELECT id FROM conversations WHERE id = ? AND session_id = ?",
            (message_id, session_id),
        )
        if existing is None:
            return False
        await self.db.execute(
            "DELETE FROM conversations WHERE id = ? AND session_id = ?",
            (message_id, session_id),
        )
        return True

    async def last_message(self, session_id: str, *, role: str | None = None) -> dict | None:
        """The newest message in *session_id*, optionally of one *role*.

        Ordered by ``created_at`` then ``rowid`` so that messages appended inside
        the same clock tick (which happens when an agent writes a burst) still
        have a stable, insertion-ordered answer.
        """
        sql = "SELECT * FROM conversations WHERE session_id = ?"
        params: list = [session_id]
        if role is not None:
            sql += " AND role = ?"
            params.append(role)
        sql += " ORDER BY created_at DESC, rowid DESC LIMIT 1"
        return await self.db.fetch_one(sql, tuple(params))

    async def count(self, session_id: str) -> int:
        row = await self.db.fetch_one(
            "SELECT COUNT(*) AS n FROM conversations WHERE session_id = ?", (session_id,)
        )
        return int(row["n"]) if row else 0

    async def compact(self, session_id: str, *, keep: int = 20, dry_run: bool = False) -> dict:
        """Keep the newest *keep* messages and drop the older ones.

        agt has no model-side summarisation, so this is a truncation and the
        older turns are gone — which is why *dry_run* exists and why the caller
        is expected to preview before deleting. A ``DELETE`` cannot be undone,
        and ``/compact`` is a name OpenCode gives to a safe, summarising
        operation, so the destructive act must never be the one typing the bare
        command causes.

        Keeping the newest rows preserves the context the next turn actually
        needs, and ``rowid`` orders them without depending on timestamps that
        can tie.
        """
        before = await self.count(session_id)
        kept = min(before, keep)
        plan = {"removed": before - kept, "kept": kept, "dry_run": dry_run}
        if dry_run or not plan["removed"]:
            return plan
        await self.db.execute(
            "DELETE FROM conversations WHERE session_id = ? AND rowid < ("
            " SELECT rowid FROM conversations WHERE session_id = ?"
            " ORDER BY rowid DESC LIMIT 1 OFFSET ?)",
            (session_id, session_id, keep - 1),
        )
        return {**plan, "removed": before - await self.count(session_id)}

    async def list_messages(
        self,
        session_id: str,
        agent_id: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        if agent_id:
            return await self.db.fetch_all(
                "SELECT * FROM conversations WHERE session_id = ? AND agent_id = ?"
                " ORDER BY rowid LIMIT ?",
                (session_id, agent_id, limit),
            )
        return await self.db.fetch_all(
            "SELECT * FROM conversations WHERE session_id = ? ORDER BY rowid LIMIT ?",
            (session_id, limit),
        )
