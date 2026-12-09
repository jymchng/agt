"""Anthropic Messages wire adapter for agt's ChatGPT sessions."""

import json
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing
from dataclasses import replace

from agt.providers.base import ProviderError, Request, StreamEvent, ToolSpec, Usage
from agt.providers.chatgpt import CodexCredential
from agt_session.completion import DEFAULT_INSTRUCTIONS, NAME, require, session_provider, text_content


def tool_definition(tool: object) -> ToolSpec:
    require(isinstance(tool, dict), "Each tool must be an object.")
    require(
        not (set(tool) - {"type", "name", "description", "input_schema", "cache_control"})
        and tool.get("type", "custom") == "custom",
        "Only client-side custom tools are supported.",
    )
    name = tool.get("name")
    description = tool.get("description", "")
    schema = tool.get("input_schema")
    require(isinstance(name, str) and bool(NAME.fullmatch(name)), "Invalid tool name.")
    require(
        isinstance(description, str) and isinstance(schema, dict), "Invalid tool description or input_schema."
    )
    return ToolSpec(name, description, schema)


def message_content(role: str, content: object) -> str | list[dict]:
    if isinstance(content, str):
        return content
    require(isinstance(content, list) and bool(content), "Message content must be text or a nonempty array.")
    output = []
    for block in content:
        require(isinstance(block, dict), "Each content block must be an object.")
        kind = block.get("type")
        if kind == "text":
            output.append({"type": "text", "text": text_content(block.get("text"))})
        elif kind == "tool_use" and role == "assistant":
            identifier, name, inputs = block.get("id"), block.get("name"), block.get("input")
            require(isinstance(identifier, str) and bool(identifier), "tool_use requires an id.")
            require(isinstance(name, str) and bool(NAME.fullmatch(name)), "Invalid tool name.")
            require(isinstance(inputs, dict), "tool_use input must be an object.")
            output.append({"type": "tool_use", "id": identifier, "name": name, "input": inputs})
        elif kind == "tool_result" and role == "user":
            identifier = block.get("tool_use_id")
            require(isinstance(identifier, str) and bool(identifier), "tool_result requires a tool_use_id.")
            text = text_content(block.get("content", ""))
            output.append({"type": "tool_result", "id": identifier, "content": text})
        else:
            require(False, "Supported content blocks are text, assistant tool_use, and user tool_result.")
    return output


def request_from_messages(body: dict) -> tuple[Request, str, bool]:
    unsupported = set(body) - {
        "model",
        "messages",
        "system",
        "max_tokens",
        "stream",
        "tools",
        "tool_choice",
        "metadata",
    }
    require(not unsupported, f"Unsupported parameters: {', '.join(sorted(unsupported))}.")
    model = body.get("model")
    stream = body.get("stream", False)
    limit = body.get("max_tokens")
    require(isinstance(model, str) and bool(model), "model is required.")
    require(isinstance(stream, bool), "stream must be a boolean.")
    require(type(limit) is int and limit > 0, "max_tokens must be a positive integer.")
    system = text_content(body.get("system", "")).strip() or DEFAULT_INSTRUCTIONS

    raw = body.get("messages")
    require(isinstance(raw, list) and bool(raw), "messages must be a nonempty array.")
    messages = []
    for item in raw:
        require(isinstance(item, dict), "Each message must be an object.")
        role = item.get("role")
        require(role in ("user", "assistant"), "Message role must be user or assistant.")
        messages.append({"role": role, "content": message_content(role, item.get("content"))})

    raw_tools = body.get("tools", [])
    require(isinstance(raw_tools, list), "tools must be an array.")
    tools = [tool_definition(tool) for tool in raw_tools]
    choice = body.get("tool_choice", {"type": "auto"})
    require(
        isinstance(choice, dict) and choice.get("type") in ("auto", "none"),
        "tool_choice must be auto or none.",
    )
    request = Request(system, messages, tools=tools if choice["type"] == "auto" else [], max_tokens=limit)
    return request, model, stream


def anthropic_error(status: int, message: str) -> dict:
    kind = {
        401: "authentication_error",
        403: "permission_error",
        404: "not_found_error",
        413: "request_too_large",
        429: "rate_limit_error",
        503: "overloaded_error",
    }.get(status, "api_error" if status >= 500 else "invalid_request_error")
    return {"type": "error", "error": {"type": kind, "message": message}}


def block_event(kind: str, index: int, **fields) -> dict:
    return {"type": f"content_block_{kind}", "index": index, **fields}


async def message_events(
    request: Request, model: str, credential: CodexCredential
) -> AsyncIterator[StreamEvent]:
    provider = session_provider(model, credential)
    started = False
    try:
        async with aclosing(provider.stream(request)) as events:
            async for event in events:
                started = True
                yield event
        return
    except ProviderError as exc:
        detail = str(exc).lower()
        if (
            started
            or exc.status != 400
            or "max_output_tokens" not in detail
            or not any(term in detail for term in ("unsupported", "not supported", "unknown", "unrecognized"))
        ):
            raise

    # Some Codex models omit this Responses parameter from their allowed input.
    # Preserve the client's preference in the prompt when a hard cap is unavailable.
    fallback = replace(
        request,
        system=f"{request.system}\n\nKeep the response within {request.max_tokens} output tokens.",
        max_tokens=0,
    )
    async with aclosing(provider.stream(fallback)) as events:
        async for event in events:
            yield event


async def generate_message(
    request: Request,
    model: str,
    credential: CodexCredential,
    *,
    stream: bool,
) -> AsyncIterator[dict]:
    message = {
        "id": f"msg_{uuid.uuid4().hex}",
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
    }
    usage = Usage()
    reason = None
    opened = False
    text_open = False
    index = 0
    content = []
    text = []

    async with aclosing(message_events(request, model, credential)) as events:
        async for event in events:
            if event.kind == "error":
                raise ProviderError(event.error)
            if stream and not opened:
                opened = True
                yield {
                    "type": "message_start",
                    "message": {**message, "usage": {"input_tokens": 0, "output_tokens": 0}},
                }
            if event.kind == "text":
                if stream:
                    if not text_open:
                        yield block_event("start", index, content_block={"type": "text", "text": ""})
                        text_open = True
                    yield block_event("delta", index, delta={"type": "text_delta", "text": event.text})
                else:
                    text.append(event.text)
            elif event.kind == "tool_use":
                tool = {"type": "tool_use", "id": event.id, "name": event.name, "input": event.input}
                if stream:
                    if text_open:
                        yield block_event("stop", index)
                        index += 1
                        text_open = False
                    yield block_event("start", index, content_block={**tool, "input": {}})
                    yield block_event(
                        "delta",
                        index,
                        delta={
                            "type": "input_json_delta",
                            "partial_json": json.dumps(event.input),
                        },
                    )
                    yield block_event("stop", index)
                    index += 1
                else:
                    if text:
                        content.append({"type": "text", "text": "".join(text)})
                        text.clear()
                    content.append(tool)
            elif event.kind == "usage" and event.usage is not None:
                usage = event.usage
            elif event.kind == "done" and event.stop_reason in ("end_turn", "tool_use", "max_tokens"):
                reason = event.stop_reason

    if reason is None:
        raise ProviderError("ChatGPT did not finish the message.")
    counts = {"input_tokens": usage.input_tokens, "output_tokens": usage.output_tokens}
    if stream:
        if text_open:
            yield block_event("stop", index)
        yield {
            "type": "message_delta",
            "delta": {"stop_reason": reason, "stop_sequence": None},
            "usage": counts,
        }
        yield {"type": "message_stop"}
    else:
        if text:
            content.append({"type": "text", "text": "".join(text)})
        yield {**message, "content": content, "stop_reason": reason, "usage": counts}
