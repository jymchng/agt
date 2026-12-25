"""Conversation items: the durable, typed transcript (WP2/3, SESS-01).

A *session* holds *turns*; a turn produces *items*. Items are the record the
TUI renders and the model context is rebuilt from. Keeping them typed (and
append-only, with ``rewound_at``/``compacted_at`` soft-hiding) is what makes
reattach, rewind, compaction and multi-client replay consistent.

Item kinds mirror Claude Code's transcript:

``user`` · ``assistant`` · ``tool_use`` · ``tool_result`` · ``thinking`` ·
``notice`` · ``turn_summary`` · ``compaction`` · ``rewind`` · ``question`` ·
``answer`` · ``inbound_message`` · ``subagent`` · ``monitor`` · ``skill`` ·
``plan`` · ``mode`` · ``system``
"""

from __future__ import annotations

import asyncio
import builtins
import json
from dataclasses import dataclass, field
from typing import Any

from agt.plugins import points, registry
from agt.utils import iso_now, new_id

__all__ = ["ITEM_KINDS", "ItemStore"]

CREATING = points.declare("item.creating", "filter", "An Item about to be stored (context: store).")
CREATED = points.declare("item.created", "event", "An Item was stored (context: item, store).")

ITEM_KINDS = registry(
    "item.kinds",
    dict.fromkeys((
        "user",
        "assistant",
        "tool_use",
        "tool_result",
        "thinking",
        "notice",
        "turn_summary",
        "compaction",
        "rewind",
        "question",
        "answer",
        "inbound_message",
        "subagent",
        "monitor",
        "skill",
        "plan",
        "mode",
        "system",
        "user_shell",
        "goal",
        "schedule",
    ), True),
    "The kinds of transcript item; only the keys count. turn.message_kinds decides what the model sees.",
)


@dataclass
class Item:
    """One transcript row."""

    id: str
    session_id: str
    seq: int
    kind: str
    role: str = ""
    content: str = ""
    payload: dict[str, Any] = field(default_factory=dict)
    agent_id: str | None = None
    turn_id: str | None = None
    created_at: str = ""
    rewound_at: str | None = None
    compacted_at: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "seq": self.seq,
            "kind": self.kind,
            "role": self.role,
            "content": self.content,
            "payload": self.payload,
            "agent_id": self.agent_id,
            "turn_id": self.turn_id,
            "created_at": self.created_at,
            "rewound_at": self.rewound_at,
            "compacted_at": self.compacted_at,
        }


class ItemStore:
    """Append-only item log with soft-hiding for rewind and compaction."""

    def __init__(self, db) -> None:
        self.db = db
        #: A plugin may run tool calls at the same time; two appends must not
        #: read the same last number.
        self._appending = asyncio.Lock()

    async def _next_seq(self, session_id: str) -> int:
        row = await self.db.fetch_one(
            "SELECT COALESCE(MAX(seq), 0) AS n FROM conversation_items WHERE session_id = ?",
            (session_id,),
        )
        return int(row["n"]) + 1 if row else 1

    async def append(
        self,
        session_id: str,
        kind: str,
        *,
        content: str = "",
        role: str = "",
        payload: dict[str, Any] | None = None,
        agent_id: str | None = None,
        turn_id: str | None = None,
        item_id: str | None = None,
        created_at: str | None = None,
    ) -> Item:
        item = Item(
            id=item_id or new_id("item"),
            session_id=session_id,
            seq=0,
            kind=kind,
            role=role,
            content=content,
            payload=payload or {},
            agent_id=agent_id,
            turn_id=turn_id,
            created_at=created_at or iso_now(),
        )
        item = await points.apply_async(CREATING, item, store=self)
        async with self._appending:
            item.seq = await self._next_seq(session_id)
            await self._insert(item)
        await points.emit_async(CREATED, item=item, store=self)
        return item

    async def _insert(self, item: Item) -> None:
        await self.db.execute(
            "INSERT INTO conversation_items (id, session_id, agent_id, turn_id, seq, kind, role,"
            " content, payload, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item.id,
                item.session_id,
                item.agent_id,
                item.turn_id,
                item.seq,
                item.kind,
                item.role,
                item.content,
                json.dumps(item.payload, default=str),
                item.created_at,
            ),
        )

    async def list(
        self,
        session_id: str,
        *,
        include_hidden: bool = False,
        after_seq: int = 0,
        limit: int = 2000,
    ) -> builtins.list[dict]:
        sql = "SELECT * FROM conversation_items WHERE session_id = ? AND seq > ?"
        if not include_hidden:
            sql += " AND rewound_at IS NULL"
        sql += " ORDER BY seq LIMIT ?"
        rows = await self.db.fetch_all(sql, (session_id, after_seq, limit))
        for row in rows:
            try:
                row["payload"] = json.loads(row["payload"] or "{}")
            except ValueError:
                row["payload"] = {}
        return rows

    async def get(self, item_id: str) -> dict | None:
        row = await self.db.fetch_one("SELECT * FROM conversation_items WHERE id = ?", (item_id,))
        if row is not None:
            try:
                row["payload"] = json.loads(row["payload"] or "{}")
            except ValueError:
                row["payload"] = {}
        return row

    async def set_payload(
        self, session_id: str, kind: str, payload: dict[str, Any], *, turn_id: str | None = None
    ) -> int:
        """Rewrite the payload of existing items rather than appending new ones.

        A plan's *decision* is a fact about the plan already in the log, not a
        second plan: appending a row whose content is ``Plan rejected`` made the
        transcript read a status word as a plan (and, worse, drew a pending plan
        as a rejected one). Returns how many rows the session now has of *kind*.
        """
        sql = "UPDATE conversation_items SET payload = ? WHERE session_id = ? AND kind = ?"
        params: list[Any] = [json.dumps(payload, default=str), session_id, kind]
        if turn_id is not None:
            sql += " AND turn_id = ?"
            params.append(turn_id)
        await self.db.execute(sql, tuple(params))
        count_sql = "SELECT COUNT(*) AS n FROM conversation_items WHERE session_id = ? AND kind = ?"
        count_params: list[Any] = [session_id, kind]
        if turn_id is not None:
            count_sql += " AND turn_id = ?"
            count_params.append(turn_id)
        rows = await self.db.fetch_all(count_sql, tuple(count_params))
        return int(rows[0]["n"]) if rows else 0

    async def hide_after(self, session_id: str, seq: int) -> int:
        """Soft-hide every visible item with ``seq > *seq*`` (rewind)."""
        rows = await self.db.fetch_all(
            "SELECT COUNT(*) AS n FROM conversation_items WHERE session_id = ? AND seq > ?"
            " AND rewound_at IS NULL",
            (session_id, seq),
        )
        count = int(rows[0]["n"]) if rows else 0
        await self.db.execute(
            "UPDATE conversation_items SET rewound_at = ? WHERE session_id = ? AND seq > ?"
            " AND rewound_at IS NULL",
            (iso_now(), session_id, seq),
        )
        return count

    async def mark_compacted(self, session_id: str, up_to_seq: int) -> int:
        rows = await self.db.fetch_all(
            "SELECT COUNT(*) AS n FROM conversation_items WHERE session_id = ? AND seq <= ?"
            " AND compacted_at IS NULL",
            (session_id, up_to_seq),
        )
        count = int(rows[0]["n"]) if rows else 0
        await self.db.execute(
            "UPDATE conversation_items SET compacted_at = ? WHERE session_id = ? AND seq <= ?"
            " AND compacted_at IS NULL",
            (iso_now(), session_id, up_to_seq),
        )
        return count

    async def clear(self, session_id: str) -> int:
        rows = await self.db.fetch_all(
            "SELECT COUNT(*) AS n FROM conversation_items WHERE session_id = ?", (session_id,)
        )
        count = int(rows[0]["n"]) if rows else 0
        await self.db.execute(
            "DELETE FROM conversation_items WHERE session_id = ?", (session_id,)
        )
        return count

    async def count(self, session_id: str, *, include_hidden: bool = False) -> int:
        sql = "SELECT COUNT(*) AS n FROM conversation_items WHERE session_id = ?"
        if not include_hidden:
            sql += " AND rewound_at IS NULL"
        row = await self.db.fetch_one(sql, (session_id,))
        return int(row["n"]) if row else 0
