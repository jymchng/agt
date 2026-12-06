"""A stub Responses/ChatGPT endpoint, for verifying a real daemon turn offline.

The production path (``agt.providers.chatgpt``) is exercised against this by
pointing ``[model] base_url`` at it and choosing ``protocol = "chatgpt"``, so a
real daemon, a real session and a real turn run through the real wire format
instead of a mock.

Two deliberate details, both copied from what the live endpoint does:

* the reply is a **chunked SSE stream with no ``content-type`` header**, because
  that is what a successful Codex answer looks like, and a reader that trusts the
  header must fail here rather than in production;
* the text arrives as ``response.output_text.delta`` events, in pieces.

Run it, print the port, and leave it up:

    python tools/responses_stub.py --port 0
"""

from __future__ import annotations

import argparse
import json
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

#: When set (``--record PATH``), every request is written here as JSON.
RECORD: Path | None = None


def events_for(text: str) -> list[str]:
    """The SSE lines for one scripted answer, in the real event order."""
    out = [
        _event({"type": "response.created"}),
    ]
    for piece in _chunks(text):
        out.append(_event({"type": "response.output_text.delta", "delta": piece}))
    out.append(
        _event(
            {
                "type": "response.completed",
                "response": {
                    "status": "completed",
                    "usage": {"input_tokens": 13, "output_tokens": len(text.split())},
                },
            }
        )
    )
    return out


def tool_call_events(call_id: str, name: str, arguments: str) -> list[str]:
    """The SSE lines for a tool call, in the real event order.

    The arguments arrive as deltas *and* in the ``done`` item, which is what the
    endpoint does; a reader that handles only one of the two is a bug this
    catches.
    """
    head, tail = arguments[: len(arguments) // 2], arguments[len(arguments) // 2 :]
    return [
        _event({"type": "response.created"}),
        _event(
            {
                "type": "response.output_item.added",
                "item": {
                    "type": "function_call",
                    "id": "fc-1",
                    "call_id": call_id,
                    "name": name,
                    "arguments": "",
                },
            }
        ),
        _event({"type": "response.function_call_arguments.delta", "item": {"id": "fc-1"}, "delta": head}),
        _event({"type": "response.function_call_arguments.delta", "item": {"id": "fc-1"}, "delta": tail}),
        _event(
            {
                "type": "response.output_item.done",
                "item": {
                    "type": "function_call",
                    "id": "fc-1",
                    "call_id": call_id,
                    "name": name,
                    "arguments": arguments,
                },
            }
        ),
        _event({"type": "response.completed", "response": {"status": "completed"}}),
    ]


def _chunks(text: str, size: int = 6) -> list[str]:
    return [text[index : index + size] for index in range(0, len(text), size)] or [""]


def _event(payload: dict) -> str:
    return f"event: {payload['type']}\ndata: {json.dumps(payload)}"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("content-length", "0"))
        body = self.rfile.read(length)
        try:
            request = json.loads(body)
        except ValueError:
            request = {}
        if self.path.endswith("/responses"):
            # Recorded so a real daemon run can be checked for the wire facts a
            # test can only simulate: the headers and the body a live turn sent.
            if RECORD is not None:
                RECORD.write_text(
                    json.dumps({"path": self.path, "headers": dict(self.headers), "body": request}, indent=2)
                )
            self._stream(request)
            return
        self._json(404, {"error": {"message": f"no route {self.path}", "code": "not_found"}})

    def _stream(self, request: dict) -> None:
        prompt = ""
        saw_tool_output = False
        for item in request.get("input") or []:
            if item.get("type") == "function_call_output":
                saw_tool_output = True
                continue
            for part in item.get("content") or []:
                prompt += str(part.get("text") or "")
        # The scripted conversation: ask for a Bash call the first time, then
        # answer once the tool's output comes back. That is a complete tool loop
        # over the real transport, not a one-shot answer.
        if not saw_tool_output:
            lines = tool_call_events(
                "call-stub-1", "Bash", json.dumps({"command": "echo stub-tool-ran"})
            )
        else:
            answer = f"stub answer to: {prompt.strip()[:120]}"
            lines = events_for(answer)
        self.send_response(200)
        # NO content-type: the real endpoint omits it, and the reader must not care.
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        for line in lines:
            chunk = f"{line}\n\n".encode()
            self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def _json(self, status: int, payload: dict) -> None:
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=0, help="port to bind (0 = ephemeral)")
    parser.add_argument("--record", help="write each request here as JSON, for inspection")
    args = parser.parse_args()
    global RECORD
    RECORD = Path(args.record) if args.record else None
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    port = server.server_address[1]
    print(f"listening on http://127.0.0.1:{port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
