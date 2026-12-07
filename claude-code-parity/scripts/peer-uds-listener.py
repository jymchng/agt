"""A Unix-socket listener that records exactly what a Claude Code session sends.

This stands in for "another Claude session listening on a UDS". It imposes no
protocol: it accepts any connection, reads whatever arrives, and writes down the
raw bytes plus a best-effort decode. That is deliberate — if the listener
demanded a shape, the capture would only show the shape the listener demanded.

Every event is appended to ``events.jsonl`` and a human-readable ``report.txt``:

    {"at", "conn", "kind", "text", "hex", "bytes"}

``kind`` is ``connect``, ``data``, or ``close``.
"""

import asyncio
import json
import os
import sys
from datetime import UTC, datetime

SOCK = os.environ.get("PEER_SOCKET", "/tmp/peer-claude/claude-peer.sock")
OUT = os.environ.get("PEER_OUT", "/tmp/peer-claude")
EVENTS = os.path.join(OUT, "events.jsonl")
REPORT = os.path.join(OUT, "report.txt")

_counter = 0


def now():
    return datetime.now(UTC).isoformat()


def record(kind, **fields):
    entry = {"at": now(), "kind": kind, **fields}
    with open(EVENTS, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")
    line = f"[{entry['at']}] {kind} " + " ".join(f"{k}={v!r}" for k, v in fields.items())
    with open(REPORT, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
    print(line, flush=True)


async def serve(reader, writer):
    global _counter
    _counter += 1
    conn = f"conn{_counter}"
    peer = "(unknown)"
    try:
        peer = str(writer.get_extra_info("peername") or "")
    except Exception:
        pass
    record("connect", conn=conn, peer=peer)

    buffer = b""
    while True:
        try:
            chunk = await asyncio.wait_for(reader.read(65536), timeout=30)
        except TimeoutError:
            record("idle", conn=conn, bytes=len(buffer))
            break
        if not chunk:
            break
        buffer += chunk
        try:
            text = chunk.decode("utf-8")
        except UnicodeDecodeError:
            text = chunk.decode("latin-1")
        record("data", conn=conn, bytes=len(chunk), text=text, hex=chunk.hex())

    if buffer:
        record("total", conn=conn, bytes=len(buffer), text=buffer.decode("utf-8", "replace"))
    record("close", conn=conn)
    try:
        writer.close()
    except Exception:
        pass


async def main():
    os.makedirs(OUT, exist_ok=True)
    with open(EVENTS, "w", encoding="utf-8"):
        pass
    with open(REPORT, "w", encoding="utf-8"):
        pass
    if os.path.exists(SOCK):
        os.unlink(SOCK)
    server = await asyncio.start_unix_server(serve, path=SOCK)
    os.chmod(SOCK, 0o666)  # any local process may connect; nothing secret here
    record("listen", socket=SOCK)
    async with server:
        await server.serve_forever()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        sys.exit(0)
