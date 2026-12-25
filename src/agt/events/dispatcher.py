"""Event dispatcher: the single point where runtime events are persisted and fanned out."""

from __future__ import annotations

import logging

from agt.events.bus import EventBus
from agt.events.models import EventEnvelope
from agt.events.store import EventStore
from agt.plugins import PluginVeto, points

logger = logging.getLogger(__name__)

EVENT = points.declare(
    "event.emit", "filter", "An event before it is stored: change it, or raise PluginVeto to drop it."
)
DISPATCH = points.declare("event.dispatch", "around", "An event is stored and fanned out: (event) -> event.")
DISPATCHED = points.declare("event.dispatched", "event", "An event was stored and fanned out (context: event).")


class EventDispatcher:
    """Persist an event to the durable store, then publish on the internal bus.

    Persistence happens first so every bus subscriber observes the same
    authoritative sequence numbers assigned by the store.
    """

    def __init__(self, store: EventStore, bus: EventBus) -> None:
        self.store = store
        self.bus = bus
        self.total_events = 0

    async def dispatch(self, event: EventEnvelope) -> EventEnvelope:
        """Dispatch *event*; one a plugin dropped comes back without a ``seq``."""
        try:
            event = await points.apply_async(EVENT, event)
            sent = await points.call(DISPATCH, self._dispatch, event)
        except PluginVeto as exc:
            # The emitter is reporting a fact and must not fail because nobody
            # is to hear of it.
            logger.debug("event %s dropped: %s", event.event_type, exc)
            return event
        if sent is None:
            return event
        try:
            await points.emit_async(DISPATCHED, event=sent)
        except PluginVeto as exc:
            logger.warning("%s comes too late to refuse an event: %s", DISPATCHED, exc)
        return sent

    async def _dispatch(self, event: EventEnvelope) -> EventEnvelope:
        persisted = await self.store.append(event)
        await self.bus.publish(persisted)
        self.total_events += 1
        logger.debug("event %s (#%s) dispatched", persisted.event_type, persisted.seq)
        return persisted

    async def emit(
        self,
        event_type: str,
        *,
        session_id: str | None = None,
        agent_id: str | None = None,
        **payload: object,
    ) -> EventEnvelope:
        """Build, persist and publish an event in one call."""
        return await self.dispatch(
            EventEnvelope(
                event_type=event_type,
                session_id=session_id,
                agent_id=agent_id,
                payload=dict(payload),
            )
        )
