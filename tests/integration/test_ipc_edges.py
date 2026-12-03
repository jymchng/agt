"""IPC protocol edge cases: malformed frames, ping, auth gating, slow clients."""

from __future__ import annotations

import asyncio
import json

import pytest

from agt.ipc.client import RuntimeClient
from agt.utils import new_id


async def test_ping_pong(runtime):
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    pong = await client.ping()
    assert "server_time" in pong
    await client.close()


async def test_unauthenticated_frame_rejected(tmp_path, runtime_config):
    """Frames before runtime.hello get an UNAUTHORIZED error frame."""
    from agt.runtime.lifecycle import Runtime

    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    try:
        reader, writer = await asyncio.open_unix_connection(str(runtime_config.runtime.socket_path))
        frame = {
            "protocol_version": 1,
            "message_id": new_id("msg"),
            "type": "runtime.status",
            "payload": {},
        }
        writer.write(json.dumps(frame).encode() + b"\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=5)
        response = json.loads(line)
        assert response["type"] == "error"
        assert response["payload"]["code"] == "UNAUTHORIZED"
        writer.close()
    finally:
        await runtime.shutdown(2.0)


async def test_malformed_json_gets_error_frame(tmp_path, runtime_config):
    from agt.runtime.lifecycle import Runtime

    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    try:
        reader, writer = await asyncio.open_unix_connection(str(runtime_config.runtime.socket_path))
        writer.write(b"this is not json\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=5)
        response = json.loads(line)
        assert response["type"] == "error"
        assert response["payload"]["code"] == "INVALID_MESSAGE"
        writer.close()
    finally:
        await runtime.shutdown(2.0)


async def test_wrong_protocol_version_rejected(tmp_path, runtime_config):
    """Frames with an unsupported protocol_version produce an error frame."""
    from agt.runtime.lifecycle import Runtime

    runtime = Runtime(runtime_config, monitor_enabled=False)
    await runtime.start()
    try:
        reader, writer = await asyncio.open_unix_connection(str(runtime_config.runtime.socket_path))
        frame = {
            "protocol_version": 99,
            "message_id": new_id("msg"),
            "type": "runtime.status",
            "payload": {},
        }
        writer.write(json.dumps(frame).encode() + b"\n")
        await writer.drain()
        line = await asyncio.wait_for(reader.readline(), timeout=5)
        response = json.loads(line)
        assert response["type"] == "error"
        assert "protocol" in response["payload"]["message"].lower()
        writer.close()
    finally:
        await runtime.shutdown(2.0)


async def test_connection_close_is_idempotent(runtime):
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    conn = client.connection
    await conn.close("first")
    await conn.close("second")
    assert conn.closed is True


async def test_events_deque_drop_oldest_under_pressure():
    """send_event with a tiny buffer drops oldest instead of raising."""
    # Build a connection over a socketpair for full control.
    import socket as _socket

    from agt.ipc.connection import Connection
    from agt.ipc.messages import event_frame

    sock_a, sock_b = _socket.socketpair()
    r_a, w_a = await _stream_pair(sock_a)
    conn = Connection(r_a, w_a, max_frame_size=1024, event_buffer=2)
    conn.start_writer()
    frames = [event_frame(make_event("t.drop", n=i)) for i in range(5)]
    for frame in frames:
        conn.send_event(frame)
    await asyncio.sleep(0.1)
    assert conn.dropped_events >= 1
    await conn.close("done")
    _ = sock_b


def make_event(event_type: str, **payload):
    from agt.events.models import make_event as _make

    return _make(event_type, **payload)


async def _stream_pair(sock):

    reader = asyncio.StreamReader()
    protocol = asyncio.StreamReaderProtocol(reader)
    loop = asyncio.get_running_loop()
    transport, _ = await loop.connect_accepted_socket(protocol_factory=lambda: protocol, sock=sock)
    writer = asyncio.StreamWriter(transport, protocol, reader, loop)
    return reader, writer


async def test_frame_size_limit_enforced(runtime):
    """A frame larger than the configured maximum closes the connection."""
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    huge = {"blob": "x" * (runtime.config.broker.max_message_size + 1024)}
    from agt.exceptions import AgtError

    with pytest.raises((AgtError, ConnectionError, asyncio.IncompleteReadError)):
        await client.request("broker.publish", {"queue": "huge", "payload": huge})
    await client.close()
