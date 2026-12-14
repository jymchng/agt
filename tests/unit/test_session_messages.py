import json

import pytest
from agt_session import messages
from agt_session.messages import generate_message, request_from_messages

from agt.providers.base import ProviderError, StreamEvent, Usage
from agt.providers.chatgpt import CodexCredential


@pytest.mark.asyncio
async def test_anthropic_tool_results_and_streamed_tool_call(monkeypatch):
    request, model, stream = request_from_messages(
        {
            "model": "sample",
            "max_tokens": 64,
            "stream": True,
            "system": [{"type": "text", "text": "Use a client-side tool."}],
            "messages": [
                {
                    "role": "assistant",
                    "content": [
                        {"type": "tool_use", "id": "call_1", "name": "find", "input": {"id": 3}},
                    ],
                },
                {
                    "role": "user",
                    "content": [
                        {"type": "tool_result", "tool_use_id": "call_1", "content": "Found."},
                    ],
                },
            ],
            "tools": [{"name": "find", "input_schema": {"type": "object"}}],
        }
    )
    assert request.max_tokens == 64
    assert request.system == "Use a client-side tool."
    assert request.messages[1]["content"] == [{"type": "tool_result", "id": "call_1", "content": "Found."}]
    assert request.tools[0].name == "find"

    class Fake:
        async def stream(self, request):
            if request.max_tokens:
                raise ProviderError("Unsupported parameter: max_output_tokens", status=400)
            assert "within 64 output tokens" in request.system
            yield StreamEvent(kind="text", text="Checking.")
            yield StreamEvent(kind="tool_use", id="call_2", name="find", input={"id": 4})
            yield StreamEvent(kind="usage", usage=Usage(input_tokens=8, output_tokens=3))
            yield StreamEvent(kind="done", stop_reason="tool_use")

    monkeypatch.setattr(messages, "session_provider", lambda *_: Fake())
    events = [
        event async for event in generate_message(request, model, CodexCredential("", ""), stream=stream)
    ]
    start = next(event for event in events if event.get("content_block", {}).get("type") == "tool_use")
    delta = next(event for event in events if event.get("delta", {}).get("type") == "input_json_delta")
    assert start["index"] == delta["index"] == 1
    assert json.loads(delta["delta"]["partial_json"]) == {"id": 4}
    assert events[-2]["delta"]["stop_reason"] == "tool_use"


@pytest.mark.asyncio
async def test_anthropic_message_preserves_provider_429(monkeypatch):
    class RateLimited:
        async def stream(self, _request):
            raise ProviderError("slow down", status=429, retryable=True)
            yield  # pragma: no cover

    monkeypatch.setattr(messages, "session_provider", lambda *_: RateLimited())
    request, model, _ = request_from_messages(
        {"model": "sample", "max_tokens": 32, "messages": [{"role": "user", "content": "hi"}]}
    )
    with pytest.raises(ProviderError) as caught:
        _ = [event async for event in generate_message(request, model, CodexCredential("", ""), stream=False)]
    assert caught.value.status == 429
