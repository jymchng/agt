"""Provider layer: wire shapes, SSE translation, retries and the registry.

The HTTP providers are exercised against a real loopback socket serving SSE,
so the streaming path (thread → queue → parser) is tested for real rather than
mocked.
"""

from __future__ import annotations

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
    Usage,
)
from agt.providers.fake import FakeProvider, ScriptStep, scripted_provider
from agt.providers.registry import provider_for, register_provider


# ── a tiny SSE server ────────────────────────────────────────────────────────
class _Server:
    """Serves one scripted response; records the request body it received."""

    def __init__(self, events: list[dict | str], *, status: int = 200, body: bytes | None = None):
        self.events = events
        self.status = status
        self.raw_body = body
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                length = int(self.headers.get("content-length", "0"))
                payload = self.rfile.read(length)
                try:
                    outer.requests.append(
                        {"path": self.path, "headers": dict(self.headers), "json": json.loads(payload)}
                    )
                except ValueError:
                    outer.requests.append(
                        {"path": self.path, "headers": dict(self.headers), "body": payload}
                    )
                if outer.raw_body is not None:
                    self.send_response(outer.status)
                    self.send_header("content-type", "application/json")
                    self.send_header("content-length", str(len(outer.raw_body)))
                    self.end_headers()
                    self.wfile.write(outer.raw_body)
                    return
                self.send_response(outer.status)
                self.send_header("content-type", "text/event-stream")
                self.send_header("cache-control", "no-cache")
                self.send_header("transfer-encoding", "chunked")
                self.end_headers()
                for event in outer.events:
                    line = event if isinstance(event, str) else f"data: {json.dumps(event)}"
                    chunk = f"{line}\n\n".encode()
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

            def log_message(self, *args):  # silence the test output
                pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"


def _config(**overrides) -> ModelConfig:
    values = {
        "name": "claude-sonnet-4-5",
        "base_url": "http://127.0.0.1:1",
        "api_key": "sk-test",
        "protocol": "anthropic",
        "max_tokens": 128,
        "timeout": 5.0,
    }
    values.update(overrides)
    return ModelConfig(**values)


async def _drain(provider, request: Request):
    return [event async for event in provider.stream(request)]


# ── base types ───────────────────────────────────────────────────────────────
def test_usage_add_accumulates():
    total = Usage()
    total.add(Usage(input_tokens=10, output_tokens=2, cache_read_tokens=3))
    total.add(Usage(input_tokens=1, output_tokens=5))
    assert (total.input_tokens, total.output_tokens, total.cache_read_tokens) == (11, 7, 3)


def test_content_block_to_wire_for_each_type():
    assert ContentBlock(type="text", text="hi").to_wire() == {"type": "text", "text": "hi"}
    image = ContentBlock(type="image", media_type="image/png", data="AAA")
    assert image.to_wire()["source"]["media_type"] == "image/png"
    use = ContentBlock(type="tool_use", id="t1", name="Read", input={"a": 1})
    assert use.to_wire() == {"type": "tool_use", "id": "t1", "name": "Read", "input": {"a": 1}}
    result = ContentBlock(type="tool_result", id="t1", content="ok", is_error=True)
    assert result.to_wire()["is_error"] is True
    thinking = ContentBlock(type="thinking", text="hmm", signature="sig")
    assert thinking.to_wire()["signature"] == "sig"


def test_content_block_rejects_unknown_type():
    with pytest.raises(ProviderError):
        ContentBlock(type="bogus").to_wire()  # type: ignore[arg-type]


def test_tool_spec_serializes_for_both_protocols():
    spec = ToolSpec(name="Read", description="read a file", input_schema={"type": "object"})
    assert spec.to_anthropic()["input_schema"] == {"type": "object"}
    openai = spec.to_openai()
    assert openai["type"] == "function"
    assert openai["function"]["name"] == "Read"


def test_model_config_priced_only_with_both_prices():
    assert _config(input_price=3.0, output_price=15.0).priced()
    assert not _config(input_price=3.0).priced()


# ── registry ─────────────────────────────────────────────────────────────────
def test_registry_knows_the_shipped_providers():
    from agt.providers.anthropic import AnthropicProvider
    from agt.providers.openai import OpenAIProvider

    assert isinstance(provider_for(_config(protocol="anthropic")), AnthropicProvider)
    assert isinstance(provider_for(_config(protocol="openai")), OpenAIProvider)
    assert isinstance(provider_for(_config(protocol="fake", base_url="fake://")), FakeProvider)


def test_registry_rejects_an_unknown_protocol():
    with pytest.raises(ProviderError) as excinfo:
        provider_for(_config(protocol="telepathy"))
    assert "telepathy" in str(excinfo.value)


def test_registry_allows_a_test_provider():
    sentinel = object()
    register_provider("sentinel-test", lambda _config: sentinel)
    try:
        assert provider_for(_config(protocol="sentinel-test")) is sentinel
    finally:
        from agt.providers.registry import _REGISTRY

        _REGISTRY.pop("sentinel-test", None)


# ── anthropic wire shape ─────────────────────────────────────────────────────
def test_anthropic_payload_includes_tools_and_system():
    from agt.providers.anthropic import AnthropicProvider

    provider = AnthropicProvider(_config())
    body = provider.payload(
        Request(
            system="be brief",
            messages=[{"role": "user", "content": "hi"}],
            tools=[ToolSpec(name="Read", description="d", input_schema={"type": "object"})],
            max_tokens=64,
            temperature=0.2,
        )
    )
    assert body["system"] == "be brief"
    assert body["max_tokens"] == 64
    assert body["stream"] is True
    assert body["tools"][0]["name"] == "Read"
    assert body["messages"] == [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]


def test_anthropic_thinking_forces_temperature_one():
    from agt.providers.anthropic import AnthropicProvider

    body = AnthropicProvider(_config()).payload(
        Request(system="", messages=[{"role": "user", "content": "x"}], thinking_budget=2048)
    )
    assert body["thinking"] == {"type": "enabled", "budget_tokens": 2048}
    assert body["temperature"] == 1


def test_anthropic_url_appends_messages():
    from agt.providers.anthropic import AnthropicProvider

    assert AnthropicProvider(_config(base_url="https://api.anthropic.com"))._url().endswith(
        "/v1/messages"
    )
    assert AnthropicProvider(_config(base_url="https://proxy/llm/messages"))._url().endswith(
        "/llm/messages"
    )


async def test_anthropic_streams_text_tool_use_and_usage():
    from agt.providers.anthropic import AnthropicProvider

    events = [
        {
            "type": "message_start",
            "message": {"usage": {"input_tokens": 12, "cache_read_input_tokens": 4}},
        },
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Hello "},
        },
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "world"},
        },
        {
            "type": "content_block_start",
            "index": 1,
            "content_block": {"type": "tool_use", "id": "tu1", "name": "Read", "input": {}},
        },
        {
            "type": "content_block_delta",
            "index": 1,
            "delta": {"type": "input_json_delta", "partial_json": '{"path": "a.txt"}'},
        },
        {"type": "content_block_stop", "index": 1},
        {
            "type": "message_delta",
            "delta": {"stop_reason": "tool_use"},
            "usage": {"output_tokens": 20},
        },
        {"type": "message_stop"},
    ]
    with _Server(events) as server:
        provider = AnthropicProvider(_config(base_url=server.base_url))
        got = await _drain(provider, Request(system="", messages=[{"role": "user", "content": "hi"}]))

    text = "".join(event.text for event in got if event.kind == "text")
    assert text == "Hello world"
    tool_events = [event for event in got if event.kind == "tool_use"]
    assert tool_events[0].name == "Read"
    assert tool_events[0].input == {"path": "a.txt"}
    usage = next(event.usage for event in got if event.kind == "usage")
    assert usage.input_tokens == 12
    assert usage.cache_read_tokens == 4
    assert usage.output_tokens == 20
    assert got[-1].kind == "done"
    assert got[-1].stop_reason == "tool_use"
    # The request carried the API key, not the URL.
    assert server.requests[0]["json"]["stream"] is True
    sent = {key.lower(): value for key, value in server.requests[0]["headers"].items()}
    assert sent["x-api-key"] == "sk-test"


async def test_anthropic_reports_a_bad_request_without_retrying():
    from agt.providers.anthropic import AnthropicProvider

    body = json.dumps({"error": {"message": "max_tokens too large"}}).encode()
    with _Server([], status=400, body=body) as server:
        provider = AnthropicProvider(_config(base_url=server.base_url))
        with pytest.raises(ProviderError) as excinfo:
            await _drain(provider, Request(system="", messages=[{"role": "user", "content": "x"}]))
    assert excinfo.value.retryable is False
    assert excinfo.value.status == 400
    assert "max_tokens too large" in str(excinfo.value)


async def test_anthropic_marks_a_rate_limit_as_retryable():
    from agt.providers.anthropic import AnthropicProvider

    body = json.dumps({"error": {"message": "slow down"}}).encode()
    with _Server([], status=429, body=body) as server:
        provider = AnthropicProvider(_config(base_url=server.base_url))
        with pytest.raises(ProviderError) as excinfo:
            await _drain(provider, Request(system="", messages=[{"role": "user", "content": "x"}]))
    assert excinfo.value.retryable is True
    assert excinfo.value.status == 429


async def test_anthropic_sse_rate_limit_payload_preserves_status():
    from agt.providers.anthropic import AnthropicProvider

    event = {"type": "error", "status": 429, "error": {"type": "rate_limit_error", "message": "slow down"}}
    with _Server([event]) as server:
        provider = AnthropicProvider(_config(base_url=server.base_url))
        with pytest.raises(ProviderError) as excinfo:
            await _drain(provider, Request(system="", messages=[{"role": "user", "content": "x"}]))
    assert excinfo.value.retryable is True
    assert excinfo.value.status == 429


# ── openai wire shape and streaming ──────────────────────────────────────────
def test_openai_payload_puts_system_in_messages():
    from agt.providers.openai import OpenAIProvider

    body = OpenAIProvider(_config(protocol="openai")).payload(
        Request(system="be brief", messages=[{"role": "user", "content": "hi"}], max_tokens=32)
    )
    assert body["messages"][0] == {"role": "system", "content": "be brief"}
    assert body["messages"][1]["content"] == "hi"
    assert body["max_tokens"] == 32


async def test_openai_streams_text_and_tool_calls():
    from agt.providers.openai import OpenAIProvider

    events = [
        {"choices": [{"delta": {"role": "assistant", "content": "Hi"}}]},
        {"choices": [{"delta": {"content": " there"}}]},
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {
                                "index": 0,
                                "id": "call_1",
                                "function": {"name": "Read", "arguments": '{"path"'},
                            }
                        ]
                    }
                }
            ]
        },
        {
            "choices": [
                {
                    "delta": {
                        "tool_calls": [
                            {"index": 0, "function": {"arguments": ': "x.txt"}'}}
                        ]
                    }
                }
            ]
        },
        {"choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"choices": [], "usage": {"prompt_tokens": 9, "completion_tokens": 4}},
        "[DONE]",
    ]
    with _Server(events) as server:
        provider = OpenAIProvider(_config(protocol="openai", base_url=server.base_url))
        got = await _drain(provider, Request(system="s", messages=[{"role": "user", "content": "hi"}]))

    assert "".join(event.text for event in got if event.kind == "text") == "Hi there"
    tool = next(event for event in got if event.kind == "tool_use")
    assert tool.name == "Read"
    assert tool.input == {"path": "x.txt"}
    usage = next(event.usage for event in got if event.kind == "usage")
    assert (usage.input_tokens, usage.output_tokens) == (9, 4)


# ── the fake provider ────────────────────────────────────────────────────────
async def test_fake_provider_plays_a_script():
    provider = scripted_provider(
        [
            [
                ScriptStep("text", text="one"),
                ScriptStep("usage", usage=Usage(input_tokens=5, output_tokens=1)),
            ],
            [ScriptStep("tool_use", name="Read", input={"path": "a"})],
        ]
    )
    first = []
    async for event in provider.stream(Request(system="", messages=[])):
        first.append(event)
    assert "".join(event.text for event in first if event.kind == "text") == "one"
    assert first[-1].kind == "done"

    second = [event async for event in provider.stream(Request(system="", messages=[]))]
    assert second[0].kind == "tool_use"
    assert second[-1].stop_reason == "tool_use"


async def test_fake_provider_without_a_script_fails_loudly():
    provider = FakeProvider(_config(protocol="fake", base_url="fake://"))
    with pytest.raises(ProviderError):
        await _drain(provider, Request(system="", messages=[]))


async def test_fake_provider_raises_scripted_errors():
    provider = scripted_provider([[ScriptStep("error", text="boom")]])
    with pytest.raises(ProviderError):
        await _drain(provider, Request(system="", messages=[]))


def test_anthropic_rate_limit_error_uses_rate_limit_type():
    from agt_session.messages import anthropic_error

    assert anthropic_error(429, "slow down") == {
        "type": "error",
        "error": {"type": "rate_limit_error", "message": "slow down"},
    }
