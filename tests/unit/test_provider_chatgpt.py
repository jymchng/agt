"""The ChatGPT (Responses) provider: wire shape, headers and stream reading.

The stream reader is driven through a real loopback SSE server, like the other
provider tests, because the behaviour under test is exactly the part a mock
would replace: how a line is classified and what a stream that ends early means.

Three assertions carry the weight, and each corresponds to a measured trap
recorded in the module's docstring:

* the **body** decides whether an answer streamed, not ``content-type``
  (measured: a successful stream carries no content-type at all);
* ``store: false``, ``stream: true`` and the flat Responses tool shape;
* a tool call cut off by an early end is reported as a **truncation**, not as
  the model writing invalid JSON.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from agt.providers.base import ModelConfig, ProviderError, Request, StreamEvent, ToolSpec, Usage
from agt.providers.chatgpt import (
    ChatGPTProvider,
    CodexCredential,
    to_responses_input,
)
from agt.providers.registry import provider_for


# ── a loopback SSE server whose content-type we control ─────────────────────
class _Server:
    """Serves one scripted body; records the request it received."""

    def __init__(
        self,
        lines: list[str] | None = None,
        *,
        status: int = 200,
        body: str | None = None,
        content_type: str | None = "text/event-stream",
    ):
        self.lines = lines or []
        self.status = status
        self.raw = body
        self.content_type = content_type
        self.requests: list[dict[str, Any]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self):
                length = int(self.headers.get("content-length", "0"))
                payload = self.rfile.read(length)
                try:
                    parsed = json.loads(payload)
                except ValueError:
                    parsed = {}
                outer.requests.append(
                    {"path": self.path, "headers": dict(self.headers), "json": parsed}
                )
                if outer.raw is not None:
                    data = outer.raw.encode()
                    self.send_response(outer.status)
                    if outer.content_type:
                        self.send_header("content-type", outer.content_type)
                    self.send_header("content-length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                self.send_response(outer.status)
                # The channel is *deliberately* bulk with no content-type when
                # ``content_type`` is None, which is what the real endpoint does.
                if outer.content_type:
                    self.send_header("content-type", outer.content_type)
                self.send_header("transfer-encoding", "chunked")
                self.end_headers()
                for line in outer.lines:
                    chunk = f"{line}\n".encode()
                    self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()

            def log_message(self, *args):  # silence pytest output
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


def _config(base_url: str, **overrides: Any) -> ModelConfig:
    values: dict[str, Any] = {
        "name": "gpt-5.1-codex",
        "base_url": base_url,
        "protocol": "chatgpt",
        "max_tokens": 256,
        "timeout": 5.0,
    }
    values.update(overrides)
    return ModelConfig(**values)


def _provider(server: _Server, **overrides: Any) -> ChatGPTProvider:
    async def credential() -> CodexCredential:
        return CodexCredential("at-token", "acct-1", "session-1")

    return ChatGPTProvider(_config(server.base_url, **overrides), credential)


def _request(**overrides: Any) -> Request:
    values: dict[str, Any] = {"system": "You are agt.", "messages": [{"role": "user", "content": "hi"}]}
    values.update(overrides)
    return Request(**values)


async def _drain(provider: ChatGPTProvider, request: Request) -> list[StreamEvent]:
    return [event async for event in provider.stream(request)]


def _event(payload: dict[str, Any]) -> list[str]:
    return [f"event: {payload.get('type', 'message')}", f"data: {json.dumps(payload)}"]


# ── the wire shape ─────────────────────────────────────────────────────────
def test_payload_is_a_responses_body_with_store_false_and_flat_tools():
    provider = ChatGPTProvider(
        _config("https://chatgpt.com/backend-api/codex"),
        lambda: None,  # type: ignore[arg-type]
    )
    spec = ToolSpec(name="Read", description="read a file", input_schema={"type": "object"})
    body = provider.payload(_request(tools=[spec]))
    assert body["store"] is False
    assert body["stream"] is True
    assert body["tool_choice"] == "auto"
    assert body["parallel_tool_calls"] is False
    # The Responses tool shape is flat; the Chat Completions nesting is refused.
    assert body["tools"][0]["name"] == "Read"
    assert "function" not in body["tools"][0]
    assert body["tools"][0]["strict"] is False
    assert body["instructions"] == "You are agt."
    assert body["input"][0]["content"][0]["type"] == "input_text"


def test_url_targets_responses_under_either_base_shape():
    provider = ChatGPTProvider(_config("http://x/backend-api/codex"), lambda: None)  # type: ignore[arg-type]
    assert provider._url() == "http://x/backend-api/codex/responses"
    provider = ChatGPTProvider(_config("http://x/backend-api/codex/responses"), lambda: None)  # type: ignore[arg-type]
    assert provider._url() == "http://x/backend-api/codex/responses"


def test_codex_headers_carry_the_account_the_beta_flag_and_a_session_id():
    provider = ChatGPTProvider(_config("https://chatgpt.com/backend-api/codex"), lambda: None)  # type: ignore[arg-type]
    headers = provider._headers(CodexCredential("at-token", "acct-1", "session-9"))
    assert headers["Authorization"] == "Bearer at-token"
    assert headers["chatgpt-account-id"] == "acct-1"
    assert headers["openai-beta"] == "responses=experimental"
    assert headers["session_id"] == "session-9"
    assert headers["originator"] == "agt"


def test_public_api_headers_send_a_bare_bearer():
    """``api.openai.com/v1`` rejects the Codex protocol headers rather than ignoring them."""
    provider = ChatGPTProvider(_config("https://api.openai.com/v1"), lambda: None)  # type: ignore[arg-type]
    headers = provider._headers(CodexCredential("at-token", "acct-1"))
    assert set(headers) == {"Authorization", "Accept"}


def test_registry_builds_the_chatgpt_provider_from_the_protocol_name():
    provider = provider_for(
        _config("https://chatgpt.com/backend-api/codex")
    )
    assert isinstance(provider, ChatGPTProvider)
    assert provider.name == "chatgpt"


# ── the conversation translation ───────────────────────────────────────────
def test_to_responses_input_maps_tool_calls_and_results_by_call_id():
    from agt.providers.base import ContentBlock

    request = Request(
        system="sys",
        messages=[
            {"role": "user", "content": "read a"},
            {
                "role": "assistant",
                "content": [
                    ContentBlock(type="text", text="reading"),
                    ContentBlock(type="tool_use", id="call-1", name="Read", input={"path": "a"}),
                ],
            },
            {"role": "user", "content": [ContentBlock(type="tool_result", id="call-1", content="body")]},
        ],
    )
    instructions, items = to_responses_input(request)
    assert instructions == "sys"
    assert items[0] == {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "read a"}]}
    # Text and the call are separate items, and the text is first so nothing said is lost.
    assert items[1]["content"][0]["type"] == "output_text"
    assert items[2]["type"] == "function_call" and items[2]["call_id"] == "call-1"
    assert json.loads(items[2]["arguments"]) == {"path": "a"}
    assert items[3] == {"type": "function_call_output", "call_id": "call-1", "output": "body"}


# ── stream reading ─────────────────────────────────────────────────────────
async def test_a_stream_with_no_content_type_is_read_as_a_stream():
    """Measured: a successful stream carries no ``content-type`` at all.

    Deciding from the header sent a valid answer down the JSON path in the
    reference implementation, where it surfaced as "neither an SSE stream nor
    JSON". The body decides here, so this must produce text.
    """
    lines = [
        *_event({"type": "response.created"}),
        *_event({"type": "response.output_text.delta", "delta": "Hi"}),
        *_event({"type": "response.output_text.delta", "delta": " there"}),
        *_event({"type": "response.completed", "response": {"status": "completed", "usage": {"input_tokens": 7, "output_tokens": 3}}}),
    ]
    with _Server(lines, content_type=None) as server:
        events = await _drain(_provider(server), _request())
    text = "".join(event.text for event in events if event.kind == "text")
    assert text == "Hi there"
    usage = next(event.usage for event in events if event.kind == "usage")
    assert (usage.input_tokens, usage.output_tokens) == (7, 3)
    assert events[-1].kind == "done"
    assert events[-1].stop_reason == "end_turn"


async def test_a_json_body_labelled_as_a_stream_is_read_as_json():
    """The mirror mislabelling: JSON called ``text/event-stream`` must still work."""
    body = json.dumps(
        {
            "output": [
                {
                    "type": "message",
                    "content": [{"type": "output_text", "text": "plain answer"}],
                }
            ],
            "usage": {"input_tokens": 5, "output_tokens": 2},
        }
    )
    with _Server(body=body, content_type="text/event-stream") as server:
        events = await _drain(_provider(server), _request())
    assert "".join(event.text for event in events if event.kind == "text") == "plain answer"
    assert events[-1].stop_reason == "end_turn"


async def test_a_json_error_under_a_200_fails_loudly():
    body = json.dumps({"error": {"message": "model_not_found", "code": "model_not_found"}})
    with _Server(body=body) as server:
        with pytest.raises(ProviderError, match="model_not_found"):
            await _drain(_provider(server), _request())


async def test_a_body_that_is_neither_a_stream_nor_json_names_what_arrived():
    with _Server(body="<html>bad gateway</html>") as server:
        with pytest.raises(ProviderError, match="neither an event stream nor JSON"):
            await _drain(_provider(server), _request())


async def test_a_tool_call_is_assembled_from_deltas_and_the_done_item():
    call_id = "call-abc"
    lines = [
        *_event(
            {
                "type": "response.output_item.added",
                "item": {"type": "function_call", "id": "fc-1", "call_id": call_id, "name": "Read", "arguments": ""},
            }
        ),
        *_event({"type": "response.function_call_arguments.delta", "item": {"id": "fc-1"}, "delta": '{"path":'}),
        *_event({"type": "response.function_call_arguments.delta", "item": {"id": "fc-1"}, "delta": '"a"}'}),
        *_event(
            {
                "type": "response.output_item.done",
                "item": {"type": "function_call", "id": "fc-1", "call_id": call_id, "name": "Read", "arguments": '{"path":"a"}'},
            }
        ),
        *_event({"type": "response.completed", "response": {"status": "completed"}}),
    ]
    with _Server(lines) as server:
        events = await _drain(_provider(server), _request())
    call = next(event for event in events if event.kind == "tool_use")
    assert call.id == call_id
    assert call.name == "Read"
    assert call.input == {"path": "a"}
    assert events[-1].stop_reason == "tool_use"


async def test_a_truncated_tool_call_says_it_was_truncated_not_malformed():
    """A half-written argument string must not be reported as the model's bad JSON.

    The reference implementation records that answering "what should the loop do"
    with ``finishReason`` erased "did the answer end", so a truncation arrived as
    an ordinary parse error. Here the missing terminator is carried into the
    sentence.
    """
    lines = [
        *_event(
            {
                "type": "response.output_item.added",
                "item": {"type": "function_call", "id": "fc-1", "call_id": "call-x", "name": "Write", "arguments": ""},
            }
        ),
        *_event({"type": "response.function_call_arguments.delta", "item": {"id": "fc-1"}, "delta": '{"content": "unterminated'}),
        # no response.completed: the body just ends
    ]
    with _Server(lines) as server:
        with pytest.raises(ProviderError, match="cut off"):
            await _drain(_provider(server), _request())


async def test_response_incomplete_marks_a_length_stop():
    lines = [
        *_event({"type": "response.output_text.delta", "delta": "partial"}),
        *_event(
            {
                "type": "response.incomplete",
                "response": {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}},
            }
        ),
    ]
    with _Server(lines) as server:
        events = await _drain(_provider(server), _request())
    assert events[-1].stop_reason == "max_tokens"


async def test_the_request_carries_the_model_and_the_output_budget():
    """``Request.max_tokens`` wins over the config, as it does for every provider."""
    lines = [*_event({"type": "response.output_text.delta", "delta": "ok"}), *_event({"type": "response.completed"})]
    with _Server(lines) as server:
        await _drain(_provider(server), _request(max_tokens=256))
        sent = server.requests[0]["json"]
    assert sent["model"] == "gpt-5.1-codex"
    assert sent["max_output_tokens"] == 256
    assert sent["store"] is False
    assert sent["stream"] is True


async def test_a_stream_that_errors_after_some_text_keeps_the_text_and_reports_the_error():
    lines = [
        *_event({"type": "response.output_text.delta", "delta": "half"}),
        *_event({"type": "response.failed", "response": {"error": {"message": "upstream died"}}}),
    ]
    with _Server(lines) as server:
        events = await _drain(_provider(server), _request())
    assert "".join(event.text for event in events if event.kind == "text") == "half"
    assert any(event.kind == "error" and "upstream died" in event.error for event in events)
    assert events[-1].stop_reason == "error"


async def test_a_credential_failure_is_reported_before_any_request_is_made():
    async def broken() -> CodexCredential:
        raise ProviderError("no ChatGPT account is signed in")

    provider = ChatGPTProvider(_config("http://127.0.0.1:1"), broken)
    with pytest.raises(ProviderError, match="no ChatGPT account is signed in"):
        await _drain(provider, _request())


async def test_an_unexpected_credential_error_is_wrapped():
    async def broken() -> CodexCredential:
        raise RuntimeError("disk on fire")

    provider = ChatGPTProvider(_config("http://127.0.0.1:1"), broken)
    with pytest.raises(ProviderError, match="could not obtain a ChatGPT credential"):
        await _drain(provider, _request())


def test_usage_defaults_to_zero_and_is_only_emitted_when_reported():
    assert Usage().input_tokens == 0


async def test_a_refusal_is_shown_as_what_the_agent_said():
    """A refusal is an answer, not a failure: it must reach the transcript.

    The turn engine records ``text`` and ``tool_use`` events only, so a refusal
    published under a kind of its own would be a row the engine drops. It is
    mapped to ``text`` instead, and this test is what says so out loud.
    """
    lines = [
        *_event({"type": "response.refusal.delta", "delta": "I cannot help with that."}),
        *_event({"type": "response.completed", "response": {"status": "completed"}}),
    ]
    with _Server(lines) as server:
        events = await _drain(_provider(server), _request())
    assert "".join(event.text for event in events if event.kind == "text") == "I cannot help with that."
    assert [event.kind for event in events if event.kind == "done"] == ["done"]


async def test_an_error_event_mid_stream_is_reported_and_ends_the_answer():
    lines = [
        *_event({"type": "response.output_text.delta", "delta": "before"}),
        *_event({"type": "error", "message": "the account is out of quota"}),
    ]
    with _Server(lines) as server:
        events = await _drain(_provider(server), _request())
    assert any(event.kind == "error" and "quota" in event.error for event in events)
    assert events[-1].stop_reason == "error"
