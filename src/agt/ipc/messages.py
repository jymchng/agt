"""Frame construction helpers for both server and client sides."""

from __future__ import annotations

from typing import Any

from agt.ipc.protocol import Frame, FrameSource, FrameTarget
from agt.utils import new_id


def new_frame(
    frame_type: str,
    payload: dict[str, Any] | None = None,
    *,
    correlation_id: str | None = None,
    session_id: str | None = None,
    target_agent: str | None = None,
    target_queue: str | None = None,
    target_topic: str | None = None,
    source_agent: str | None = None,
    source_instance: str | None = None,
    client_kind: str | None = None,
) -> Frame:
    """Build a frame with a fresh message id."""
    return Frame(
        message_id=new_id("msg"),
        correlation_id=correlation_id,
        type=frame_type,
        source=FrameSource(
            agent_id=source_agent, process_instance_id=source_instance, client_kind=client_kind
        )
        if (source_agent or source_instance or client_kind)
        else None,
        target=FrameTarget(agent_id=target_agent, queue=target_queue, topic=target_topic)
        if (target_agent or target_queue or target_topic)
        else None,
        session_id=session_id,
        payload=payload or {},
    )


def response_frame(request: Frame, payload: dict[str, Any]) -> Frame:
    """Build a success response correlated to a request."""
    return Frame(
        message_id=new_id("msg"),
        correlation_id=request.correlation_id,
        type="response",
        payload=payload,
    )


def error_frame(
    request: Frame | None,
    code: str,
    message: str,
    *,
    correlation_id: str | None = None,
    details: Any = None,
) -> Frame:
    """Build an error frame, keeping the request's correlation id when present."""
    corr = correlation_id or (request.correlation_id if request else None)
    payload: dict[str, Any] = {"code": code, "message": message}
    if details is not None:
        payload["details"] = details
    return Frame(message_id=new_id("msg"), correlation_id=corr, type="error", payload=payload)


def event_frame(event: Any) -> Frame:
    """Wrap a persisted runtime event envelope in a push frame."""
    return Frame(message_id=new_id("msg"), type="event", payload=event.model_dump())
