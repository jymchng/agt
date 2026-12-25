"""Client registry: connected clients and their event subscriptions."""

from __future__ import annotations

import fnmatch
from dataclasses import dataclass, field

from agt.exceptions import ProtocolError


@dataclass
class ClientRecord:
    connection_id: str
    client_kind: str | None = None
    agent_id: str | None = None
    event_patterns: list[str] = field(default_factory=lambda: ["*"])
    connected_at: str | None = None


class ClientRegistry:
    """Tracks connected clients and their event-stream subscriptions."""

    def __init__(self) -> None:
        self._clients: dict[str, ClientRecord] = {}

    def register(self, connection_id: str) -> ClientRecord:
        record = ClientRecord(connection_id=connection_id)
        self._clients[connection_id] = record
        return record

    def remove(self, connection_id: str) -> None:
        self._clients.pop(connection_id, None)

    def get(self, connection_id: str) -> ClientRecord | None:
        return self._clients.get(connection_id)

    def set_patterns(self, connection_id: str, patterns: list[str]) -> list[str]:
        """Remember what a client wants to be told; its request is not trusted to be a list of names."""
        if not isinstance(patterns, list) or not all(isinstance(item, str) for item in patterns):
            raise ProtocolError("patterns must be a list of strings")
        record = self._clients.get(connection_id)
        if record is None:
            record = self.register(connection_id)
        record.event_patterns = patterns or ["*"]
        return record.event_patterns

    def matches(self, connection_id: str, event_type: str) -> bool:
        record = self._clients.get(connection_id)
        if record is None:
            return False
        for pattern in record.event_patterns:
            if pattern == "*" or pattern == event_type:
                return True
            if pattern.endswith(".*") and event_type.startswith(pattern[:-1]):
                return True
            if fnmatch.fnmatchcase(event_type, pattern):
                return True
        return False

    def counts(self) -> dict:
        kinds: dict[str, int] = {}
        for record in self._clients.values():
            kind = record.client_kind or "anonymous"
            kinds[kind] = kinds.get(kind, 0) + 1
        return {"total": len(self._clients), "by_kind": kinds}

    def clients_for_agent(self, agent_id: str) -> list[ClientRecord]:
        return [r for r in self._clients.values() if r.agent_id == agent_id]

    def snapshot(self) -> list[dict]:
        return [
            {
                "connection_id": r.connection_id,
                "client_kind": r.client_kind,
                "agent_id": r.agent_id,
                "event_patterns": r.event_patterns,
            }
            for r in self._clients.values()
        ]
