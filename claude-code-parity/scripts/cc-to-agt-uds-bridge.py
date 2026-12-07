"""An MCP server whose one tool hands the agent's JSON to the agt daemon UDS.

Claude Code reaches external tools through MCP. This server speaks MCP on stdio,
and when the model calls ``agt_publish`` it opens the daemon's Unix domain
socket, sends a real IPC frame, and returns the daemon's answer. Everything in
both directions is recorded verbatim as one JSON object per line, so the wire
format is captured rather than inferred:

    {"at", "dir", "frame"}

``dir`` is one of the MCP legs (``cc->mcp`` / ``mcp->cc``) or the UDS legs
(``mcp->uds`` / ``uds->mcp``).

Both paths come from the environment so the capture can run anywhere:

    AGT_SOCKET   default /tmp/agt-uds/agt.sock
    AGT_MCP_LOG  default /tmp/agt-uds/wire-mcp.jsonl
"""

import json
import os
import sys
import uuid
from datetime import UTC, datetime

SOCK = os.environ.get("AGT_SOCKET", "/tmp/agt-uds/agt.sock")
LOG = os.environ.get("AGT_MCP_LOG", "/tmp/agt-uds/wire-mcp.jsonl")

TOOL = {
    "name": "agt_publish",
    "description": (
        "Publish a message to the local agt runtime daemon over its Unix domain "
        "socket. Use this to talk to the daemon."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "route": {
                "type": "string",
                "description": "The daemon request type, e.g. 'session.list'.",
                "default": "session.list",
            },
            "payload": {
                "type": "object",
                "description": "The request payload object.",
            },
        },
        "required": ["route"],
    },
}


def record(direction, frame):
    """Append one frame to the log, flushed so a crash keeps the evidence."""
    line = json.dumps({"at": datetime.now(UTC).isoformat(), "dir": direction, "frame": frame})
    with open(LOG, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")


def _emit(out):
    record("mcp->cc", out)
    sys.stdout.write(json.dumps(out) + "\n")
    sys.stdout.flush()


def reply(msg_id, result):
    _emit({"jsonrpc": "2.0", "id": msg_id, "result": result})


def fail(msg_id, code, message):
    _emit({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


def speak_to_daemon(route, payload):
    """One request/response exchange on the daemon's socket, recorded both ways."""
    import socket

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(20)
    sock.connect(SOCK)
    # A read buffer kept apart from the socket: a file object over the same fd
    # in ``rwb`` mode deadlocks, because the write buffer never sees the reader
    # waiting. Raw sends plus an explicit buffer are unambiguous.
    pending = b""

    def send(frame):
        record("mcp->uds", frame)
        sock.sendall((json.dumps(frame) + "\n").encode())

    def recv():
        nonlocal pending
        while b"\n" not in pending:
            chunk = sock.recv(65536)
            if not chunk:
                return None
            pending += chunk
        line, pending = pending.split(b"\n", 1)
        frame = json.loads(line) if line.strip() else None
        record("uds->mcp", frame)
        return frame

    hello = {
        "protocol_version": 1,
        "message_id": str(uuid.uuid4()),
        "correlation_id": None,
        "type": "runtime.hello",
        "session_id": None,
        "payload": {"client_kind": "cli", "client_name": "cc-mcp"},
    }
    send(hello)
    recv()

    request = {
        "protocol_version": 1,
        "message_id": str(uuid.uuid4()),
        "correlation_id": hello["message_id"],
        "type": route,
        "session_id": None,
        "payload": payload or {},
    }
    send(request)
    # The daemon answers with the *request's* correlation_id, not its
    # message_id, so that is what identifies the reply among the events.
    wanted = request["correlation_id"]
    try:
        for _ in range(50):
            frame = recv()
            if frame is None:
                break
            if frame.get("correlation_id") in {wanted, request["message_id"]}:
                return frame
        return None
    finally:
        sock.close()


def main():
    # One run, one log: truncate at startup now that record() appends.
    with open(LOG, "w", encoding="utf-8"):
        pass
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        record("cc->mcp", msg)
        method = msg.get("method")
        msg_id = msg.get("id")

        if method == "initialize":
            reply(
                msg_id,
                {
                    "protocolVersion": msg.get("params", {}).get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "agt-uds-bridge", "version": "0.1.0"},
                },
            )
        elif method == "tools/list":
            reply(msg_id, {"tools": [TOOL]})
        elif method == "tools/call":
            params = msg.get("params") or {}
            args = params.get("arguments") or {}
            route = args.get("route") or "session.list"
            payload = args.get("payload") or {}
            try:
                answer = speak_to_daemon(route, payload)
                text = json.dumps(answer, indent=2, sort_keys=True)
            except Exception as exc:
                text = f"daemon call failed: {exc}"
            reply(
                msg_id,
                {"content": [{"type": "text", "text": text}], "isError": False},
            )
        elif msg_id is not None:
            fail(msg_id, -32601, f"method not found: {method}")


if __name__ == "__main__":
    main()
