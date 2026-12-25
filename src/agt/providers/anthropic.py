"""Anthropic Messages API provider (SSE streaming).

Speaks ``POST {base_url}/v1/messages`` with ``stream: true``. The wire shape is
the published Messages API: ``system`` as a string, ``messages`` with content
blocks, ``tools`` with ``input_schema``, and SSE events ``message_start``,
``content_block_start``/``delta``/``stop``, ``message_delta`` and
``message_stop``.

The provider yields :class:`~agt.providers.base.StreamEvent` values and never
raises for a well-formed refusal: a ``stop_reason`` of ``refusal`` is data.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from agt.providers.base import (
    ModelConfig,
    ProviderError,
    Request,
    StreamEvent,
    Usage,
    with_api_key,
)
from agt.providers.http import post_json_stream, provider_error

__all__ = ["AnthropicProvider"]

ANTHROPIC_VERSION = "2023-06-01"


class AnthropicProvider:
    """Streams one Messages API call."""

    name = "anthropic"

    def __init__(self, config: ModelConfig) -> None:
        self.config = config

    # ── request shaping ─────────────────────────────────────────────────────
    def _url(self) -> str:
        base = self.config.base_url.rstrip("/")
        if base.endswith("/messages"):
            return base
        if base.endswith("/v1"):
            return f"{base}/messages"
        return f"{base}/v1/messages"

    def _headers(self) -> dict[str, str]:
        headers = {"anthropic-version": ANTHROPIC_VERSION}
        if self.config.api_key:
            headers["x-api-key"] = self.config.api_key
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def payload(self, request: Request) -> dict[str, Any]:
        messages = [self._message(message) for message in request.messages]
        body: dict[str, Any] = {
            "model": self.config.name,
            "max_tokens": request.max_tokens or self.config.max_tokens,
            "messages": messages,
            "stream": True,
        }
        if request.system:
            body["system"] = request.system
        if request.temperature is not None:
            body["temperature"] = request.temperature
        if request.tools:
            body["tools"] = [tool.to_anthropic() for tool in request.tools]
        if request.stop:
            body["stop_sequences"] = request.stop
        budget = request.thinking_budget if request.thinking_budget is not None else self.config.thinking_budget
        if budget:
            body["thinking"] = {"type": "enabled", "budget_tokens": int(budget)}
            # Extended thinking requires temperature 1 on the Messages API.
            body["temperature"] = 1
        return body

    @staticmethod
    def _message(message: dict[str, Any]) -> dict[str, Any]:
        content = message.get("content", "")
        if isinstance(content, str):
            blocks: list[dict[str, Any]] = [{"type": "text", "text": content}]
        else:
            blocks = []
            for block in content:
                if hasattr(block, "to_wire"):
                    blocks.append(block.to_wire())
                elif isinstance(block, dict):
                    blocks.append(block)
            if not blocks:
                blocks = [{"type": "text", "text": ""}]
        return {"role": message["role"], "content": blocks}

    # ── streaming ───────────────────────────────────────────────────────────
    async def stream(self, request: Request) -> AsyncIterator[StreamEvent]:
        self.config = await with_api_key(self.config)
        url = self._url()
        payload = self.payload(request)
        tool_buffers: dict[int, dict[str, Any]] = {}
        usage = Usage()
        stop_reason = ""
        try:
            async for line in post_json_stream(
                url, payload, headers=self._headers(), timeout=self.config.timeout
            ):
                if not line.startswith("data:"):
                    continue
                data = line[len("data:") :].strip()
                if not data or data == "[DONE]":
                    continue
                try:
                    event = json.loads(data)
                except ValueError:
                    continue
                kind = event.get("type", "")
                if kind == "message_start":
                    reported = event.get("message", {}).get("usage", {})
                    usage.input_tokens = int(reported.get("input_tokens", 0) or 0)
                    usage.cache_read_tokens = int(reported.get("cache_read_input_tokens", 0) or 0)
                    usage.cache_write_tokens = int(reported.get("cache_creation_input_tokens", 0) or 0)
                    usage.output_tokens = int(reported.get("output_tokens", 0) or 0)
                elif kind == "content_block_start":
                    block = event.get("content_block", {})
                    if block.get("type") == "tool_use":
                        tool_buffers[event.get("index", 0)] = {
                            "id": block.get("id", ""),
                            "name": block.get("name", ""),
                            "json": "",
                        }
                    elif block.get("type") == "text" and block.get("text"):
                        yield StreamEvent(kind="text", text=block["text"])
                    elif block.get("type") == "thinking" and block.get("thinking"):
                        yield StreamEvent(
                            kind="thinking",
                            text=block["thinking"],
                            signature=block.get("signature", ""),
                        )
                elif kind == "content_block_delta":
                    delta = event.get("delta", {})
                    delta_type = delta.get("type")
                    if delta_type == "text_delta":
                        yield StreamEvent(kind="text", text=delta.get("text", ""))
                    elif delta_type == "thinking_delta":
                        yield StreamEvent(kind="thinking", text=delta.get("thinking", ""))
                    elif delta_type == "signature_delta":
                        yield StreamEvent(kind="thinking", text="", signature=delta.get("signature", ""))
                    elif delta_type == "input_json_delta":
                        buffer = tool_buffers.setdefault(
                            event.get("index", 0), {"id": "", "name": "", "json": ""}
                        )
                        buffer["json"] += delta.get("partial_json", "")
                elif kind == "content_block_stop":
                    buffer = tool_buffers.pop(event.get("index", 0), None)
                    if buffer is not None:
                        yield StreamEvent(
                            kind="tool_use",
                            id=buffer["id"],
                            name=buffer["name"],
                            input=_parse_json(buffer["json"]),
                        )
                elif kind == "message_delta":
                    delta = event.get("delta", {})
                    stop_reason = delta.get("stop_reason") or stop_reason
                    reported = event.get("usage", {})
                    if reported:
                        usage.output_tokens = int(reported.get("output_tokens", usage.output_tokens) or 0)
                        usage.input_tokens = int(reported.get("input_tokens", usage.input_tokens) or 0)
                        usage.cache_read_tokens = int(
                            reported.get("cache_read_input_tokens", usage.cache_read_tokens) or 0
                        )
                        usage.cache_write_tokens = int(
                            reported.get("cache_creation_input_tokens", usage.cache_write_tokens) or 0
                        )
                elif kind == "message_stop":
                    break
                elif kind == "error":
                    error = event.get("error", {})
                    status = event.get("status")
                    if status is None and error.get("type") == "rate_limit_error":
                        status = 429
                    raise provider_error(
                        ProviderError(
                            f"provider error: {error.get('message', error)}",
                            retryable=status == 429
                            or error.get("type") in {"overloaded_error", "rate_limit_error", "api_error"},
                            status=status,
                        ),
                        data,
                    )
        except ProviderError:
            raise
        yield StreamEvent(kind="usage", usage=usage)
        yield StreamEvent(kind="done", stop_reason=stop_reason or "end_turn")


def _parse_json(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ProviderError(f"tool input was not valid JSON: {exc}") from None
    return parsed if isinstance(parsed, dict) else {"value": parsed}
