"""Translate Chat Completions requests and responses through agt's provider."""

import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import aclosing
from typing import Any

from agt.providers.base import ModelConfig, ProviderError, Request, ToolSpec, Usage
from agt.providers.chatgpt import CODEX_BASE_URL, ChatGPTProvider, CodexCredential
from agt.providers.codex_models import KNOWN_MODELS, discover

DEFAULT_MODEL = "agt-session"
DEFAULT_INSTRUCTIONS = "You are a helpful assistant."
NAME = re.compile(r"[a-zA-Z0-9_-]{1,64}")


class InvalidRequest(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise InvalidRequest(message)


def text_content(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list) and all(
        isinstance(part, dict) and part.get("type") == "text" and isinstance(part.get("text"), str)
        for part in content
    ):
        return "".join(part["text"] for part in content)
    raise InvalidRequest("Message content must be text.")


def tool_use(call: Any) -> dict:
    require(isinstance(call, dict) and call.get("type") == "function", "Expected a function tool call.")
    function = call.get("function")
    require(isinstance(call.get("id"), str) and isinstance(function, dict), "Invalid tool call.")
    name = function.get("name")
    arguments = function.get("arguments")
    require(isinstance(name, str) and bool(NAME.fullmatch(name)), "Invalid function name.")
    require(isinstance(arguments, str), "Function arguments must be a JSON string.")
    try:
        parsed = json.loads(arguments)
    except ValueError:
        raise InvalidRequest("Function arguments must be a JSON object.") from None
    require(isinstance(parsed, dict), "Function arguments must be a JSON object.")
    return {"type": "tool_use", "id": call["id"], "name": name, "input": parsed}


def request_from(body: dict) -> tuple[Request, str, bool, bool]:
    unsupported = set(body) - {
        "model",
        "messages",
        "stream",
        "stream_options",
        "tools",
        "n",
        "user",
        "tool_choice",
    }
    require(not unsupported, f"Unsupported parameters: {', '.join(sorted(unsupported))}.")
    require(body.get("n", 1) == 1, "Only n=1 is supported.")
    model = body.get("model")
    require(isinstance(model, str) and bool(model), "model is required.")
    stream = body.get("stream", False)
    options = body.get("stream_options", {})
    require(isinstance(stream, bool), "stream must be a boolean.")
    require(
        isinstance(options, dict)
        and not (set(options) - {"include_usage"})
        and isinstance(options.get("include_usage", False), bool),
        "Invalid stream_options.",
    )

    raw_messages = body.get("messages")
    require(isinstance(raw_messages, list) and bool(raw_messages), "messages must be a nonempty array.")
    instructions = []
    messages = []
    for message in raw_messages:
        require(isinstance(message, dict), "Each message must be an object.")
        role = message.get("role")
        content = message.get("content")
        if role in ("system", "developer"):
            instructions.append(text_content(content))
        elif role == "assistant" and "tool_calls" in message:
            calls = message["tool_calls"]
            require(isinstance(calls, list) and bool(calls), "tool_calls must be a nonempty array.")
            blocks = [{"type": "text", "text": text_content(content)}] if content is not None else []
            blocks.extend(tool_use(call) for call in calls)
            messages.append({"role": role, "content": blocks})
        elif role == "tool":
            call_id = message.get("tool_call_id")
            require(isinstance(call_id, str) and bool(call_id), "tool_call_id is required.")
            messages.append(
                {
                    "role": "user",
                    "content": [{"type": "tool_result", "id": call_id, "content": text_content(content)}],
                }
            )
        else:
            require(role in ("user", "assistant"), "Invalid message role.")
            messages.append({"role": role, "content": text_content(content)})
    require(bool(messages), "Send at least one conversation message.")

    tools = []
    raw_tools = body.get("tools", [])
    require(isinstance(raw_tools, list), "tools must be an array.")
    for tool in raw_tools:
        require(
            isinstance(tool, dict) and tool.get("type") == "function", "Only function tools are supported."
        )
        function = tool.get("function")
        require(isinstance(function, dict), "Tool definition requires a function.")
        name = function.get("name")
        require(isinstance(name, str) and bool(NAME.fullmatch(name)), "Invalid function name.")
        description = function.get("description", "")
        parameters = function.get("parameters", {"type": "object", "properties": {}})
        require(isinstance(description, str) and isinstance(parameters, dict), "Invalid function definition.")
        require(not function.get("strict"), "Strict function schemas are unsupported.")
        tools.append(ToolSpec(name, description, parameters))
    choice = body.get("tool_choice", "auto")
    require(choice in ("auto", "none"), "tool_choice must be auto or none.")
    request = Request(
        "\n\n".join(instructions).strip() or DEFAULT_INSTRUCTIONS,
        messages,
        tools=tools if choice == "auto" else [],
        max_tokens=0,
    )
    return request, model, stream, options.get("include_usage", False)


def available_models(credential: CodexCredential) -> list[str]:
    return discover(CODEX_BASE_URL, credential, timeout=10.0) or list(KNOWN_MODELS)


class SessionProvider(ChatGPTProvider):
    async def _model_for(self, credential: CodexCredential) -> str:
        # The HTTP API already resolved the alias and validated the exact model.
        return self.config.name


def session_provider(model: str, credential: CodexCredential) -> SessionProvider:
    async def credentials() -> CodexCredential:
        return credential

    return SessionProvider(ModelConfig(model, CODEX_BASE_URL, max_tokens=0, timeout=90), credentials)


def openai_usage(usage: Usage) -> dict:
    return {
        "prompt_tokens": usage.input_tokens,
        "completion_tokens": usage.output_tokens,
        "total_tokens": usage.input_tokens + usage.output_tokens,
    }


async def generate(
    request: Request,
    model: str,
    credential: CodexCredential,
    *,
    stream: bool,
    include_usage: bool,
) -> AsyncIterator[dict]:
    provider = session_provider(model, credential)
    response = {
        "id": f"chatcmpl-{uuid.uuid4().hex}",
        "object": "chat.completion.chunk" if stream else "chat.completion",
        "created": int(time.time()),
        "model": model,
    }

    def chunk(delta: dict, reason: str | None = None) -> dict:
        value = {**response, "choices": [{"index": 0, "delta": delta, "finish_reason": reason}]}
        if include_usage:
            value["usage"] = None
        return value

    text = []
    calls = []
    usage = None
    reason = None
    role_sent = False
    async with aclosing(provider.stream(request)) as events:
        async for event in events:
            if event.kind == "error":
                raise ProviderError(event.error)
            if stream and not role_sent:
                role_sent = True
                yield chunk({"role": "assistant", "content": ""})
            if event.kind == "text":
                if stream:
                    yield chunk({"content": event.text})
                else:
                    text.append(event.text)
            elif event.kind == "tool_use":
                call = {
                    "id": event.id,
                    "type": "function",
                    "function": {"name": event.name, "arguments": json.dumps(event.input)},
                }
                if stream:
                    yield chunk({"tool_calls": [{"index": len(calls), **call}]})
                calls.append(call)
            elif event.kind == "usage" and event.usage is not None:
                usage = openai_usage(event.usage)
            elif event.kind == "done":
                reason = {"end_turn": "stop", "max_tokens": "length", "tool_use": "tool_calls"}.get(
                    event.stop_reason
                )

    if reason is None:
        raise ProviderError("ChatGPT did not finish the completion.")
    if stream:
        yield chunk({}, reason)
        if include_usage and usage is not None:
            yield {**response, "choices": [], "usage": usage}
    else:
        message = {"role": "assistant", "content": "".join(text) if text or not calls else None}
        if calls:
            message["tool_calls"] = calls
        response["choices"] = [{"index": 0, "message": message, "finish_reason": reason}]
        if usage is not None:
            response["usage"] = usage
        yield response
