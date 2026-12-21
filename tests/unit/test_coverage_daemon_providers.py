"""Coverage for the OpenAI-compatible provider and the stdlib HTTP transport."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from agt.providers.base import (
    ContentBlock,
    ModelConfig,
    ProviderError,
    Request,
    ToolSpec,
)
from agt.providers.http import post_json, post_json_stream, stream_lines
from agt.providers.openai import OpenAIProvider, _map_finish, _parse_json


def _config(**overrides) -> ModelConfig:
    values = {
        "name": "gpt-test",
        "base_url": "http://127.0.0.1:1",
        "api_key": "sk-test",
        "protocol": "openai",
        "max_tokens": 64,
        "timeout": 5.0,
    }
    values.update(overrides)
    return ModelConfig(**values)


# ── URL and payload shaping ─────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("base_url", "expected"),
    [
        ("http://host", "http://host/v1/chat/completions"),
        ("http://host/", "http://host/v1/chat/completions"),
        ("http://host/v1", "http://host/v1/chat/completions"),
        ("http://host/chat/completions", "http://host/chat/completions"),
    ],
)
def test_url_is_normalised(base_url, expected):
    assert OpenAIProvider(_config(base_url=base_url))._url() == expected


def test_headers_carry_the_key_only_when_configured():
    assert OpenAIProvider(_config())._headers() == {"Authorization": "Bearer sk-test"}
    assert OpenAIProvider(_config(api_key=None))._headers() == {}


def test_payload_translates_system_messages_tools_and_stop():
    provider = OpenAIProvider(_config())
    request = Request(
        system="be brief",
        messages=[
            {"role": "user", "content": "hello"},
            {"role": "assistant", "content": [{"type": "text", "text": "let me look"}]},
        ],
        tools=[ToolSpec(name="read", description="read a file", input_schema={"type": "object"})],
        max_tokens=10,
        temperature=0.2,
        stop=["END"],
    )
    body = provider.payload(request)
    assert body["model"] == "gpt-test"
    assert body["stream"] is True
    assert body["max_tokens"] == 10
    assert body["temperature"] == 0.2
    assert body["stop"] == ["END"]
    assert body["tools"] == [
        {
            "type": "function",
            "function": {
                "name": "read",
                "description": "read a file",
                "parameters": {"type": "object"},
            },
        }
    ]
    messages = body["messages"]
    assert messages[0] == {"role": "system", "content": "be brief"}
    assert messages[1] == {"role": "user", "content": "hello"}
    assert messages[2] == {"role": "assistant", "content": "let me look"}


def test_payload_defaults_max_tokens_from_config():
    body = OpenAIProvider(_config()).payload(Request(system="", messages=[], max_tokens=0))
    assert body["max_tokens"] == 64
    assert "tools" not in body and "stop" not in body


def test_messages_accept_a_plain_dict_text_block():
    message = {"role": "user", "content": [{"type": "text", "text": "hi"}]}
    assert OpenAIProvider._messages(message) == [{"role": "user", "content": "hi"}]


@pytest.mark.xfail(
    reason="bug: openai._messages evaluates block.get as getattr's default, so a"
    " ContentBlock (no .get) raises AttributeError"
)
def test_messages_translate_a_content_block_text():
    message = {"role": "user", "content": [ContentBlock(type="text", text="look")]}
    assert OpenAIProvider._messages(message) == [{"role": "user", "content": "look"}]


@pytest.mark.xfail(reason="bug: same eager default breaks image blocks held as ContentBlock")
def test_messages_translate_images_into_content_parts():
    message = {
        "role": "user",
        "content": [
            ContentBlock(type="text", text="look"),
            ContentBlock(type="image", media_type="image/png", data="aGk="),
        ],
    }
    assert OpenAIProvider._messages(message) == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "look"},
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,aGk="}},
            ],
        }
    ]


@pytest.mark.xfail(reason="bug: dict blocks lose id/name/input because only getattr is read")
def test_messages_accept_plain_dict_tool_blocks():
    message = {
        "role": "assistant",
        "content": [{"type": "tool_use", "id": "c1", "name": "t", "input": {"a": 1}}],
    }
    out = OpenAIProvider._messages(message)
    assert out[0]["tool_calls"][0]["id"] == "c1"
    assert out[0]["tool_calls"][0]["function"]["name"] == "t"


@pytest.mark.xfail(
    reason="bug: a tool_result-only message also appends an empty assistant text message"
)
def test_messages_with_only_tool_results_do_not_emit_an_empty_assistant():
    block = ContentBlock(type="tool_result", id="c", content="r")
    out = OpenAIProvider._messages({"role": "user", "content": [block]})
    assert out == [{"role": "tool", "tool_call_id": "c", "content": "r"}]


# ── streaming translation ──────────────────────────────────────────────────
def _lines(*chunks):
    async def generator(url, payload, *, headers, timeout):
        for chunk in chunks:
            if isinstance(chunk, str):
                yield chunk
            else:
                yield f"data: {json.dumps(chunk)}"

    return generator


async def _collect(provider, request=None):
    return [event async for event in provider.stream(request or Request(system="", messages=[]))]


async def test_stream_translates_text_thinking_usage_and_finish(monkeypatch):
    monkeypatch.setattr(
        "agt.providers.openai.post_json_stream",
        _lines(
            "event: ping",
            "",
            "data: not-json",
            {
                "usage": {
                    "prompt_tokens": 12,
                    "completion_tokens": 4,
                    "prompt_tokens_details": {"cached_tokens": 3},
                },
                "choices": [
                    {
                        "delta": {"content": "hello", "reasoning_content": "hmm"},
                        "finish_reason": "stop",
                    }
                ],
            },
            {"choices": [{"delta": {"reasoning": "more"}}]},
            "data: [DONE]",
        ),
    )
    events = await _collect(OpenAIProvider(_config()))
    kinds = [event.kind for event in events]
    assert kinds == ["text", "thinking", "thinking", "usage", "done"]
    assert events[0].text == "hello"
    assert events[1].text == "hmm"
    assert events[2].text == "more"
    assert events[3].usage.input_tokens == 12
    assert events[3].usage.output_tokens == 4
    assert events[3].usage.cache_read_tokens == 3
    assert events[4].stop_reason == "end_turn"


async def test_stream_assembles_tool_calls_across_deltas(monkeypatch):
    monkeypatch.setattr(
        "agt.providers.openai.post_json_stream",
        _lines(
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "call_1", "function": {"name": "read", "arguments": '{"pa'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'th": "x.py"}'}}]}}]},
            {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        ),
    )
    events = await _collect(OpenAIProvider(_config()))
    tool = [event for event in events if event.kind == "tool_use"]
    assert len(tool) == 1
    assert tool[0].id == "call_1"
    assert tool[0].name == "read"
    assert tool[0].input == {"path": "x.py"}
    assert events[-1].stop_reason == "tool_use"


async def test_stream_marks_tool_use_when_finish_was_end_turn(monkeypatch):
    monkeypatch.setattr(
        "agt.providers.openai.post_json_stream",
        _lines(
            {"choices": [{"delta": {"tool_calls": [{"function": {"name": "read", "arguments": "{}"}}]}, "finish_reason": "stop"}]},
        ),
    )
    events = await _collect(OpenAIProvider(_config()))
    tool = next(event for event in events if event.kind == "tool_use")
    assert tool.id == "call_read"  # no id in the delta: a name-derived fallback
    assert events[-1].stop_reason == "tool_use"


async def test_stream_skips_unnamed_tool_buffers_and_maps_finish(monkeypatch):
    monkeypatch.setattr(
        "agt.providers.openai.post_json_stream",
        _lines(
            {"choices": [{"delta": {"tool_calls": [{"index": 2, "function": {"arguments": "{}"}}]}, "finish_reason": "length"}]},
        ),
    )
    events = await _collect(OpenAIProvider(_config()))
    assert [event.kind for event in events] == ["usage", "done"]
    assert events[-1].stop_reason == "max_tokens"


async def test_stream_raises_a_provider_error_from_an_error_chunk(monkeypatch):
    monkeypatch.setattr(
        "agt.providers.openai.post_json_stream",
        _lines({"error": {"message": "overloaded"}}),
    )
    with pytest.raises(ProviderError, match="overloaded"):
        await _collect(OpenAIProvider(_config()))


@pytest.mark.parametrize(
    ("reason", "expected"),
    [
        ("stop", "end_turn"),
        ("length", "max_tokens"),
        ("tool_calls", "tool_use"),
        ("function_call", "tool_use"),
        ("content_filter", "refusal"),
        ("something_new", "something_new"),
    ],
)
def test_map_finish(reason, expected):
    assert _map_finish(reason) == expected


def test_parse_json_handles_empty_valid_and_invalid_input():
    assert _parse_json("  ") == {}
    assert _parse_json('{"a": 1}') == {"a": 1}
    assert _parse_json("[1, 2]") == {"value": [1, 2]}
    with pytest.raises(ProviderError, match="not valid JSON"):
        _parse_json("{broken")


# ── the stdlib HTTP transport ──────────────────────────────────────────────
class _Server:
    """Serves one scripted reply; records what it received."""

    def __init__(self, body: bytes = b"", *, status: int = 200, content_type: str = "application/json", sse: list[str] | None = None):
        self.body = body
        self.status = status
        self.content_type = content_type
        self.sse = sse
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                length = int(self.headers.get("content-length", "0"))
                outer.requests.append(
                    {
                        "path": self.path,
                        "headers": dict(self.headers),
                        "body": self.rfile.read(length),
                    }
                )
                self.send_response(outer.status)
                self.send_header("content-type", outer.content_type)
                self.send_header("content-length", str(len(outer.body)))
                self.end_headers()
                self.wfile.write(outer.body)
                self.wfile.flush()

            def log_message(self, *args):
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.httpd.server_address[1]}/v1/thing"


def test_post_json_sends_headers_and_parses_the_reply():
    with _Server(b'{"ok": true}') as server:
        assert post_json(server.url, {"x": 1}, headers={"X-Extra": "yes"}) == {"ok": True}
    request = server.requests[0]
    assert request["path"] == "/v1/thing"
    assert request["headers"]["X-Extra"] == "yes"
    assert request["headers"]["Content-Type"] == "application/json"
    assert request["headers"]["User-Agent"] == "agt-daemon"
    assert json.loads(request["body"]) == {"x": 1}


def test_post_json_empty_reply_is_an_empty_object():
    with _Server(b"") as server:
        assert post_json(server.url, {}) == {}


def test_post_json_http_error_carries_the_body_message():
    with _Server(b'{"error": {"message": "bad key"}}', status=401) as server:
        with pytest.raises(ProviderError) as raised:
            post_json(server.url, {})
    assert raised.value.status == 401
    assert raised.value.retryable is False
    assert "HTTP 401: bad key" in str(raised.value)


def test_post_json_retryable_status():
    with _Server(b'{"message": "slow down"}', status=429) as server:
        with pytest.raises(ProviderError) as raised:
            post_json(server.url, {})
    assert raised.value.retryable is True
    assert "slow down" in str(raised.value)


def test_post_json_http_error_with_a_json_list_body():
    with _Server(b"[1, 2]", status=500) as server:
        with pytest.raises(ProviderError, match=r"HTTP 500: \[1, 2\]"):
            post_json(server.url, {})


def test_post_json_http_error_without_json_body():
    with _Server(b"plain failure", status=500) as server:
        with pytest.raises(ProviderError, match="HTTP 500: plain failure"):
            post_json(server.url, {})


def test_post_json_non_json_reply_is_a_provider_error():
    with _Server(b"<html>nope</html>") as server:
        with pytest.raises(ProviderError, match="was not JSON"):
            post_json(server.url, {})


def test_post_json_connection_failure_is_retryable():
    with pytest.raises(ProviderError) as raised:
        post_json("http://127.0.0.1:1/nothing", {}, timeout=1)
    assert raised.value.retryable is True
    assert "failed" in str(raised.value)


async def test_stream_lines_delivers_lines_then_eof():
    body = b"data: one\n\ndata: two\n\n"
    with _Server(body) as server:
        queue = await stream_lines(server.url, {"x": 1}, headers={"X-Test": "1"})
        lines = []
        while True:
            line = await queue.get()
            queue._agt_release()
            if line is None:
                break
            lines.append(line)
    assert lines == ["data: one", "", "data: two", ""]
    assert json.loads(server.requests[0]["body"]) == {"x": 1}
    assert server.requests[0]["headers"]["Accept"] == "text/event-stream"


async def test_stream_lines_reports_an_http_error_as_a_line():
    with _Server(b'{"error": {"message": "nope"}}', status=400) as server:
        queue = await stream_lines(server.url, {})
        line = await queue.get()
        queue._agt_release()
        assert line.startswith("__error__:")
        info = json.loads(line[len("__error__:") :])
        assert info == {"status": 400, "body": '{"error": {"message": "nope"}}'}
        assert await queue.get() is None


async def test_stream_lines_reports_a_connection_error_as_a_line():
    queue = await stream_lines("http://127.0.0.1:1/nothing", {}, timeout=1)
    line = await queue.get()
    queue._agt_release()
    assert line.startswith("__error__:")
    assert json.loads(line[len("__error__:") :])["status"] is None
    assert await queue.get() is None


async def test_post_json_stream_yields_lines_until_eof():
    with _Server(b"one\ntwo\n") as server:
        lines = [line async for line in post_json_stream(server.url, {})]
    assert lines == ["one", "two"]


async def test_post_json_stream_raises_the_http_error():
    with _Server(b'{"error": {"message": "bad"}}', status=422) as server:
        with pytest.raises(ProviderError) as raised:
            async for _line in post_json_stream(server.url, {}):
                pass
    assert raised.value.status == 422
    assert raised.value.retryable is False


async def test_post_json_stream_raises_a_retryable_transport_error():
    with pytest.raises(ProviderError) as raised:
        async for _line in post_json_stream("http://127.0.0.1:1/nothing", {}, timeout=1):
            pass
    assert raised.value.retryable is True


async def test_post_json_stream_cancels_the_worker_when_the_consumer_stops_early():
    body = b"one\ntwo\nthree\n"
    with _Server(body) as server:
        stream = post_json_stream(server.url, {})
        assert await stream.__anext__() == "one"
        await stream.aclose()
    # The worker was told to stop; nothing hangs on shutdown.


async def test_post_json_stream_keeps_an_error_reply_without_a_status_retryable():
    queue_lines = ['__error__:{"status": null, "body": "connection reset"}']

    async def fake_stream_lines(url, payload, *, headers=None, timeout=120.0):
        queue = asyncio.Queue()
        queue._agt_cancel = threading.Event()
        queue._agt_release = lambda: None
        for line in queue_lines:
            queue.put_nowait(line)
        queue.put_nowait(None)
        return queue

    import agt.providers.http as http_mod

    original = http_mod.stream_lines
    http_mod.stream_lines = fake_stream_lines
    try:
        with pytest.raises(ProviderError) as raised:
            async for _line in post_json_stream("http://example.invalid", {}):
                pass
    finally:
        http_mod.stream_lines = original
    assert raised.value.retryable is True
    assert "connection reset" in str(raised.value)


async def test_stream_lines_applies_backpressure_without_dropping_lines():
    body = "".join(f"line {n}\n" for n in range(200)).encode()
    with _Server(body) as server:
        queue = await stream_lines(server.url, {})
        # Let the worker fill the 64 slots and poll for space at least once.
        await asyncio.sleep(0.25)
        lines = []
        while True:
            line = await queue.get()
            queue._agt_release()
            if line is None:
                break
            lines.append(line)
    assert lines == [f"line {n}" for n in range(200)]


async def test_stream_lines_stops_the_worker_once_cancelled():
    body = "".join(f"line {n}\n" for n in range(200)).encode()
    with _Server(body) as server:
        queue = await stream_lines(server.url, {})
        assert await queue.get() == "line 0"
        queue._agt_release()
        # Wait until the worker is ahead of the consumer before cancelling, so
        # the cancel really lands mid-production rather than before line 1.
        loop = asyncio.get_running_loop()
        deadline = loop.time() + 5
        while queue.empty() and loop.time() < deadline:
            await asyncio.sleep(0.01)
        queue._agt_cancel.set()
        # Wait for the worker thread to exit: it stops delivering once it sees
        # the cancel, and only then are the queue's contents final.
        deadline = loop.time() + 5
        while loop.time() < deadline and any(
            thread.name == "agt-provider-http" and thread.is_alive()
            for thread in threading.enumerate()
        ):
            await asyncio.sleep(0.02)
        queued = []
        while not queue.empty():
            item = queue.get_nowait()
            if item is not None:
                queued.append(item)
        # The worker had at most the 64 in-flight slots; it did not read the rest.
        assert len(queued) <= 64
        assert queued and queued[0] == "line 1"
