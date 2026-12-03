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

    async def list_messages(
        self,
        session_id: str,
        agent_id: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        if agent_id:
            return await self.db.fetch_all(
                "SELECT * FROM conversations WHERE session_id = ? AND agent_id = ?"
                " ORDER BY created_at LIMIT ?",
                (session_id, agent_id, limit),
            )
        return await self.db.fetch_all(
            "SELECT * FROM conversations WHERE session_id = ? ORDER BY created_at LIMIT ?",
            (session_id, limit),
        )
