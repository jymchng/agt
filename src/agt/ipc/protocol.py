"""Wire protocol definitions: envelope schema, versions, error codes, message types."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from agt import PROTOCOL_VERSION
from agt.utils import iso_now

PROTOCOL_VERSION = PROTOCOL_VERSION
DEFAULT_MAX_MESSAGE_SIZE = 1_048_576

# Client kinds
KIND_TUI = "tui"
KIND_CLI = "cli"
KIND_AGENT = "agent"

# Server -> client push types
PUSH_EVENT = "event"
PUSH_DELIVER = "broker.deliver"
PUSH_NOTIFICATION = "notification"
PUSH_PONG = "pong"

# Error codes
ERR_INVALID_MESSAGE = "INVALID_MESSAGE"
ERR_UNAUTHORIZED = "UNAUTHORIZED"
ERR_FORBIDDEN = "FORBIDDEN"
ERR_NOT_FOUND = "NOT_FOUND"
ERR_LIMIT_EXCEEDED = "LIMIT_EXCEEDED"
ERR_INVALID_STATE = "INVALID_STATE"
ERR_AGENT_ID_MISMATCH = "AGENT_ID_MISMATCH"
ERR_BROKER = "BROKER"
ERR_BROKER_QUEUE_FULL = "BROKER_QUEUE_FULL"
ERR_PERMISSION_DENIED = "PERMISSION_DENIED"
ERR_WORKSPACE = "WORKSPACE"
ERR_TIMEOUT = "TIMEOUT"
ERR_INTERNAL = "INTERNAL"


class FrameSource(BaseModel):
    agent_id: str | None = None
    process_instance_id: str | None = None
    client_kind: str | None = None


class FrameTarget(BaseModel):
    agent_id: str | None = None
    queue: str | None = None
    topic: str | None = None


class Frame(BaseModel):
    """The common envelope for every message on the wire (PRD section 6.2)."""

    protocol_version: int = PROTOCOL_VERSION
    message_id: str
    correlation_id: str | None = None
    type: str
    source: FrameSource | None = None
    target: FrameTarget | None = None
    session_id: str | None = None
    timestamp: str = Field(default_factory=iso_now)
    payload: dict = Field(default_factory=dict)

    @field_validator("protocol_version")
    @classmethod
    def _check_version(cls, value: int) -> int:
        if value != PROTOCOL_VERSION:
            raise ValueError(f"unsupported protocol_version {value}; expected {PROTOCOL_VERSION}")
        return value

    @field_validator("type")
    @classmethod
    def _check_type(cls, value: str) -> str:
        if not value or len(value) > 128:
            raise ValueError("type must be a non-empty string of at most 128 chars")
        return value


def validate_payload_size(payload: dict, max_size: int) -> None:
    """Reject oversized payloads before they enter queues or persistence."""
    import json

    size = len(json.dumps(payload, default=str).encode())
    if size > max_size:
        raise ValueError(f"payload size {size} exceeds limit {max_size}")
