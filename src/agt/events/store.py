"""Durable event store: append, query, replay, pagination, ordering."""

from __future__ import annotations

import logging

from agt.events.models import EventEnvelope
from agt.persistence.repositories.events import EventRepository

logger = logging.getLogger(__name__)


class EventStore:
    """Persists every runtime event with a monotonically increasing sequence.

    The sequence is global (single stream) which guarantees a stable total
    order; per-session and per-agent views are derived by filtering.
    """

    def __init__(self, repo: EventRepository) -> None:
        self.repo = repo

    async def append(self, event: EventEnvelope) -> EventEnvelope:
        seq = await self.repo.append(
            event_id=event.event_id,
            event_type=event.event_type,
            session_id=event.session_id,
            agent_id=event.agent_id,
            payload=event.payload,
        )
        event.seq = seq
        return event

    async def query(
        self,
        *,
        session_id: str | None = None,
        agent_id: str | None = None,
        event_type: str | None = None,
        after_seq: int = 0,
        limit: int = 200,
        ascending: bool = True,
        page: int = 1,
    ) -> dict:
        """Query events with filtering and pagination; returns a page object."""
        offset = (max(page, 1) - 1) * limit
        rows = await self.repo.query(
            session_id=session_id,
            agent_id=agent_id,
            event_type=event_type,
            after_seq=after_seq,
            limit=limit + offset,
            ascending=ascending,
        )
        items = rows[offset : offset + limit]
        return {
            "items": items,
            "page": page,
            "limit": limit,
            "max_seq": await self.repo.max_seq(),
        }

    async def replay(self, from_seq: int = 0) -> list[EventEnvelope]:
        """Load events after ``from_seq`` in order (used for recovery)."""
        rows = await self.repo.query(after_seq=from_seq, limit=1_000_000)
        return [
            EventEnvelope(
                event_id=row["event_id"],
                event_type=row["event_type"],
                timestamp=row["created_at"],
                session_id=row["session_id"],
                agent_id=row["agent_id"],
                seq=row["seq"],
                payload=row["payload"],
            )
            for row in rows
        ]
