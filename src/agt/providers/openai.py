"""OpenAI-compatible chat-completions provider (SSE streaming).

Speaks ``POST {base_url}/chat/completions`` with ``stream: true``, which is the
shape the historical ``[model] base_url`` gateway serves. Tool calls arrive as
``tool_calls`` deltas whose ``function.arguments`` are concatenated.

Provider-neutral messages are translated here: Anthropic-style content blocks
become OpenAI ``content`` arrays and ``tool_calls``/``tool`` messages, and
``tool_use``/``tool_result`` blocks from a prior turn are replayed so a tool
loop works identically on both protocols.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

from agt.providers.base import ModelConfig, ProviderError, Request, StreamEvent, Usage
from agt.providers.http import post_json_stream

__all__ = ["OpenAIProvider"]


class OpenAIProvider:
    """Streams one chat-completions call."""

    name = "openai"

    def __init__(self, config: ModelConfig) -> None:
        self.config = config

    def _url(self) -> str:
        base = self.config.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        if base.endswith("/v1"):
            return f"{base}/chat/completions"
        return f"{base}/v1/chat/completions"

    def _headers(self) -> dict[str, str]:
        headers: dict[str, str] = {}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        return headers

    def payload(self, request: Request) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        if request.system:
            messages.append({"role": "system", "content": request.system})
        for message in request.messages:
            messages.extend(self._messages(message))
        body: dict[str, Any] = {
            "model": self.config.name,
            "messages": messages,
            "stream": True,
            "max_tokens": request.max_tokens or self.config.max_tokens,
            "temperature": request.temperature,
        }
        if request.tools:
            body["tools"] = [tool.to_openai() for tool in request.tools]
        if request.stop:
            body["stop"] = request.stop
        return body

    @staticmethod
    def _messages(message: dict[str, Any]) -> list[dict[str, Any]]:
        role = message["role"]
        content = message.get("content", "")
        if isinstance(content, str):
            return [{"role": role, "content": content}]
        text_parts: list[str] = []
        images: list[dict[str, Any]] = []
        tool_calls: list[dict[str, Any]] = []
        tool_results: list[dict[str, Any]] = []
        for block in content:
            kind = getattr(block, "type", block.get("type") if isinstance(block, dict) else None)
            if kind == "text":
                text_parts.append(getattr(block, "text", block.get("text", "")))
            elif kind == "image":
                images.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": f"data:{getattr(block, 'media_type', '')};base64,{getattr(block, 'data', '')}"
                        },
                    }
                )
            elif kind == "tool_use":
                tool_calls.append(
                    {
                        "id": getattr(block, "id", ""),
                        "type": "function",
                        "function": {
                            "name": getattr(block, "name", ""),
                            "arguments": json.dumps(getattr(block, "input", {})),
                        },
                    }
                )
            elif kind == "tool_result":
                tool_results.append(
                    {
                        "role": "tool",
                        "tool_call_id": getattr(block, "id", ""),
                        "content": getattr(block, "content", ""),
                    }
                )
        out: list[dict[str, Any]] = []
        if images:
            parts: list[dict[str, Any]] = [{"type": "text", "text": "".join(text_parts)}] if text_parts else []
            parts.extend(images)
            out.append({"role": role, "content": parts})
        elif text_parts or not tool_calls:
            out.append({"role": role, "content": "".join(text_parts)})
        if tool_calls:
            out.append({"role": "assistant", "content": None, "tool_calls": tool_calls})
        out.extend(tool_results)
        return out

    async def stream(self, request: Request) -> AsyncIterator[StreamEvent]:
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
                if not data:
                    continue
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                except ValueError:
                    continue
                reported = chunk.get("usage") or {}
                if reported:
                    usage.input_tokens = int(reported.get("prompt_tokens", usage.input_tokens) or 0)
                    usage.output_tokens = int(reported.get("completion_tokens", usage.output_tokens) or 0)
                    usage.cache_read_tokens = int(
                        (reported.get("prompt_tokens_details") or {}).get(
                            "cached_tokens", usage.cache_read_tokens
                        )
                        or 0
                    )
                for choice in chunk.get("choices", []):
                    delta = choice.get("delta") or {}
                    if delta.get("content"):
                        yield StreamEvent(kind="text", text=delta["content"])
                    reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                    if reasoning:
                        yield StreamEvent(kind="thinking", text=reasoning)
                    for position, call in enumerate(delta.get("tool_calls") or []):
                        index = call.get("index", position)
                        buffer = tool_buffers.setdefault(index, {"id": "", "name": "", "json": ""})
                        if call.get("id"):
                            buffer["id"] = call["id"]
                        function = call.get("function") or {}
                        if function.get("name"):
                            buffer["name"] = function["name"]
                        if function.get("arguments"):
                            buffer["json"] += function["arguments"]
                    finish = choice.get("finish_reason")
                    if finish:
                        stop_reason = _map_finish(finish)
                if chunk.get("error"):
                    raise ProviderError(f"provider error: {chunk['error']}", retryable=True)
        except ProviderError:
            raise
        for buffer in tool_buffers.values():
            if buffer["name"]:
                yield StreamEvent(
                    kind="tool_use",
                    id=buffer["id"] or f"call_{buffer['name']}",
                    name=buffer["name"],
                    input=_parse_json(buffer["json"]),
                )
        yield StreamEvent(kind="usage", usage=usage)
        if stop_reason == "end_turn" and tool_buffers:
            stop_reason = "tool_use"
        yield StreamEvent(kind="done", stop_reason=stop_reason or "end_turn")


def _map_finish(reason: str) -> str:
    return {
        "stop": "end_turn",
        "length": "max_tokens",
        "tool_calls": "tool_use",
        "function_call": "tool_use",
        "content_filter": "refusal",
    }.get(reason, reason)


def _parse_json(raw: str) -> dict[str, Any]:
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        raise ProviderError(f"tool input was not valid JSON: {exc}") from None
    return parsed if isinstance(parsed, dict) else {"value": parsed}
