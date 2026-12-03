"""Unit tests: wire protocol frames, validation and message builders."""

from __future__ import annotations

import pytest

from agt.ipc.messages import error_frame, event_frame, new_frame, response_frame
from agt.ipc.protocol import (
    ERR_INVALID_MESSAGE,
    PROTOCOL_VERSION,
    Frame,
    validate_payload_size,
)
from agt.utils import new_id


def make_frame(**kwargs) -> Frame:
    defaults = {
        "message_id": new_id("msg"),
        "type": "test.ping",
        "payload": {"a": 1},
    }
    defaults.update(kwargs)
    return Frame(**defaults)


def test_frame_defaults():
    frame = make_frame()
    assert frame.protocol_version == PROTOCOL_VERSION
    assert frame.timestamp.endswith("Z")
    assert frame.payload == {"a": 1}


def test_frame_rejects_wrong_version():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        make_frame(protocol_version=99)


def test_frame_rejects_empty_type():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        make_frame(type="")


def test_frame_roundtrip_json():
    import json

    frame = make_frame(source_agent="agent_1", target_queue="q1", session_id="s1")
    raw = frame.model_dump_json()
    parsed = Frame.model_validate(json.loads(raw))
    assert parsed == frame


def test_response_and_error_frames():
    request = make_frame(correlation_id="corr_1")
    response = response_frame(request, {"ok": True})
    assert response.correlation_id == "corr_1"
    assert response.type == "response"

    err = error_frame(request, ERR_INVALID_MESSAGE, "bad", details={"x": 1})
    assert err.type == "error"
    assert err.correlation_id == "corr_1"
    assert err.payload["code"] == ERR_INVALID_MESSAGE
    assert err.payload["details"] == {"x": 1}


def test_event_frame_wraps_envelope():
    from agt.events.models import make_event

    envelope = make_event("agent.progress", agent_id="agent_1", message="hi")
    frame = event_frame(envelope)
    assert frame.type == "event"
    assert frame.payload["event_type"] == "agent.progress"


def test_payload_size_validation():
    validate_payload_size({"a": "x" * 100}, 1_048_576)
    with pytest.raises(ValueError):
        validate_payload_size({"a": "x" * 2000}, 1000)


def test_new_frame_fields():
    frame = new_frame("broker.publish", {"k": 1}, target_queue="jobs", client_kind="cli")
    assert frame.target.queue == "jobs"
    assert frame.source.client_kind == "cli"
    assert frame.message_id.startswith("msg_")
