"""Topic routing for publish/subscribe and broadcast patterns."""

from __future__ import annotations

import fnmatch
import logging
from dataclasses import dataclass, field

from agt.utils import iso_now, new_id

logger = logging.getLogger(__name__)

BROADCAST_PATTERN = "*"


@dataclass
class TopicSubscription:
    subscription_id: str
    pattern: str
    connection_id: str
    created_at: str = field(default_factory=iso_now)


class Router:
    """Manages topic subscriptions and computes fan-out targets."""

    def __init__(self) -> None:
        self._subscriptions: dict[str, TopicSubscription] = {}

    def subscribe(self, connection_id: str, pattern: str) -> TopicSubscription:
        sub = TopicSubscription(
            subscription_id=new_id("sub"), pattern=pattern, connection_id=connection_id
        )
        self._subscriptions[sub.subscription_id] = sub
        return sub

    def unsubscribe(self, subscription_id: str) -> bool:
        return self._subscriptions.pop(subscription_id, None) is not None

    def remove_connection(self, connection_id: str) -> int:
        stale = [sid for sid, s in self._subscriptions.items() if s.connection_id == connection_id]
        for sid in stale:
            del self._subscriptions[sid]
        return len(stale)

    @staticmethod
    def matches(pattern: str, topic: str) -> bool:
        if pattern == BROADCAST_PATTERN:
            return True
        if pattern.endswith(".*"):
            return topic.startswith(pattern[:-1]) or fnmatch.fnmatchcase(topic, pattern)
        return fnmatch.fnmatchcase(topic, pattern)

    def subscribers(self, topic: str) -> list[TopicSubscription]:
        return [s for s in self._subscriptions.values() if self.matches(s.pattern, topic)]

    def all_subscriptions(self) -> list[TopicSubscription]:
        return list(self._subscriptions.values())

    def subscription_count(self) -> int:
        return len(self._subscriptions)

    def snapshot(self) -> list[dict]:
        return [
            {
                "subscription_id": s.subscription_id,
                "pattern": s.pattern,
                "connection_id": s.connection_id,
                "created_at": s.created_at,
            }
            for s in self._subscriptions.values()
        ]
