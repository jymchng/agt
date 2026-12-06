"""The Responses API, authenticated with a ChatGPT subscription.

This is a separate provider from :mod:`agt.providers.openai`, not a variant of
it, because it differs in three load-bearing ways:

1. **Responses, not Chat Completions.** The conversation is a flat ``input``
   array of *items* (``message``, ``function_call``, ``function_call_output``)
   instead of a list of role/content messages with ``tool_calls`` on the
   assistant turn. :func:`to_responses_input` is that translation and nothing
   else in this module knows about the agt message shape.
2. **Two auth headers.** ``Authorization: Bearer`` **and**
   ``chatgpt-account-id``. The account id is not derivable from the access
   token: it lives in the id token's ``https://api.openai.com/auth`` claim.
3. **``store: false``.** The subscription path runs under the user's own
   account, so the conversation is not retained server-side on our instruction.

Two measurement-driven details decide the reader, and both are recorded because
guessing either produces a wrong diagnosis:

* **A successful stream may carry no ``content-type`` at all.** Deciding
  "stream or JSON" from the header sent a valid answer down the JSON path in the
  reference implementation, which surfaced as "the response was neither an SSE
  stream nor JSON". The **body** decides here.
* **A truncated tool call is flagged, not blamed on the model.** The Responses
  API reports a length stop as ``response.incomplete``; a stream that simply
  stops — a proxy closing the body — looks identical to a complete one. Both
  are kept as a flag, so "the arguments are not valid JSON" is not reported for
  a truncation the model did not choose.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

from agt.providers.base import ModelConfig, ProviderError, Request, StreamEvent, Usage
from agt.providers.codex_models import discover, pick_default
from agt.providers.http import post_json_stream

logger = logging.getLogger(__name__)

__all__ = ["ChatGPTProvider", "CodexCredential", "to_responses_input"]

#: Where inference lives. ``chatgpt.com/backend-api/codex`` is measured to
#: answer the Codex protocol; ``api.openai.com/v1`` is the documented public
#: surface, which rejects the protocol headers rather than ignoring them.
CODEX_BASE_URL = "https://chatgpt.com/backend-api/codex"
PUBLIC_BASE_URL = "https://api.openai.com/v1"

#: The protocol headers. Identifiers, not secrets: the CLI sends
#: ``codex_cli_rs``, and ``session_id`` is what groups a turn.
ORIGINATOR = "agt"


class CodexCredential:
    """One credential for one request: the token, the account and a session id."""

    __slots__ = ("access_token", "account_id", "session_id")

    def __init__(self, access_token: str, account_id: str, session_id: str = "") -> None:
        self.access_token = access_token
        self.account_id = account_id
        self.session_id = session_id


CredentialSource = Callable[[], Awaitable[CodexCredential]]


class ChatGPTProvider:
    """Streams one Responses call, spending a ChatGPT account's access token.

    The token is not this provider's to manage. A provider is asked to
    generate; refreshing a token is a thing that must happen *before* the
    request and only when the token is stale, and it changes state the provider
    does not own. So the provider takes a :data:`CredentialSource` — one
    coroutine that yields a usable credential, refreshing first if it must — and
    never refreshes or stores anything itself. That is also what keeps it
    testable with no clock and no storage.
    """

    name = "chatgpt"

    def __init__(self, config: ModelConfig, credentials: CredentialSource) -> None:
        self.config = config
        self._credentials = credentials
        self._session_id = str(uuid.uuid4())
        #: The model actually sent. ``None`` until the first request resolves it
        #: against the plan's catalogue (see :meth:`_model_for`).
        self._resolved_model: str | None = None

    async def _model_for(self, credential: CodexCredential) -> str:
        """The configured model, or the plan's own first choice when it is not allowed.

        A model name is a property of the *account*, not of agt, so a config
        written on one plan fails on another with
        ``The 'gpt-5.1-codex' model is not supported when using Codex with a
        ChatGPT account`` — an error that reads like broken authentication but is
        not. Ask the catalogue once, then send a name this plan accepts.
        """
        if self._resolved_model is not None:
            return self._resolved_model
        configured = self.config.name
        if self._is_public():
            self._resolved_model = configured
            return configured
        available = discover(self._url(), credential, timeout=self.config.timeout)
        if available is None:
            # The catalogue could not be read. Try the configured name rather
            # than rewriting a config that may be perfectly correct.
            self._resolved_model = configured
            return configured
        chosen = pick_default(configured, available)
        if chosen != configured:
            logger.warning(
                "model %r is not offered to this ChatGPT plan; using %r from its catalogue"
                " (available: %s)",
                configured,
                chosen,
                ", ".join(available[:6]),
            )
        self._resolved_model = chosen
        return chosen

    def _url(self) -> str:
        base = self.config.base_url.rstrip("/")
        if base.endswith("/responses"):
            return base
        return f"{base}/responses"

    def _is_public(self) -> bool:
        """True when this endpoint is the documented public API, not the Codex backend."""
        return "api.openai.com" in self._url()

    def _headers(self, credential: CodexCredential) -> dict[str, str]:
        headers = {
            "Authorization": f"Bearer {credential.access_token}",
            "Accept": "text/event-stream",
        }
        if self._is_public():
            # A Sign in with ChatGPT token is bound by its ``resource`` claim to
            # the documented ``/v1`` API, which rejects the Codex protocol
            # headers instead of ignoring them.
            return headers
        headers.update(
            {
                "chatgpt-account-id": credential.account_id,
                "openai-beta": "responses=experimental",
                "originator": ORIGINATOR,
                "session_id": credential.session_id or self._session_id,
            }
        )
        return headers

    def payload(self, request: Request, model: str | None = None) -> dict[str, Any]:
        instructions, items = to_responses_input(request)
        body: dict[str, Any] = {
            "model": model or self.config.name,
            "instructions": instructions,
            "input": items,
            "stream": True,
            "store": False,
            # Accepted, and it is what tells the endpoint to run tools rather
            # than narrate them.
            "tool_choice": "auto",
            "parallel_tool_calls": False,
        }
        if request.tools:
            body["tools"] = [
                {
                    "type": "function",
                    "name": tool.name,
                    "description": tool.description,
                    # Tools are in the flat Responses shape, not the
                    # Chat Completions ``{"function": {...}}`` shape.
                    "strict": False,
                    "parameters": tool.input_schema,
                }
                for tool in request.tools
            ]
        budget = request.max_tokens or self.config.max_tokens
        if budget:
            body["max_output_tokens"] = budget
        return body

    async def stream(self, request: Request) -> AsyncIterator[StreamEvent]:
        try:
            credential = await self._credentials()
        except ProviderError:
            raise
        except Exception as exc:  # a credential failure is not a model failure
            raise ProviderError(f"could not obtain a ChatGPT credential: {exc}") from None

        model = await self._model_for(credential)

        scanner = _Scan()
        usage = Usage()
        try:
            async for line in post_json_stream(
                self._url(),
                self.payload(request, model),
                headers=self._headers(credential),
                timeout=self.config.timeout,
            ):
                for kind, event in scanner.feed(line):
                    if kind == "text":
                        yield StreamEvent(kind="text", text=str(event))
                    elif kind == "tool_use":
                        yield StreamEvent(kind="tool_use", **event)  # type: ignore[arg-type]
                    elif kind == "usage":
                        usage = event  # type: ignore[assignment]
                    elif kind == "error":
                        yield StreamEvent(kind="error", error=str(event))
        except ProviderError as exc:
            if scanner.saw_stream and not scanner.saw_terminal:
                raise ProviderError(
                    f"{exc} (the stream ended before the response completed)"
                ) from None
            raise

        if scanner.whole_body is not None:
            async for produced in self._from_body(scanner.whole_body, request):
                yield produced
            return

        for call in scanner.calls():
            yield StreamEvent(
                kind="tool_use",
                id=call["id"],
                name=call["name"],
                input=_parse_arguments(
                    call["arguments"],
                    truncated=not scanner.saw_terminal,
                    identifier=call["id"] or call["name"],
                ),
            )
        if usage.input_tokens or usage.output_tokens:
            yield StreamEvent(kind="usage", usage=usage)
        if scanner.stream_error:
            yield StreamEvent(kind="error", error=scanner.stream_error)
            yield StreamEvent(kind="done", stop_reason="error")
            return
        if scanner.calls():
            stop_reason = "tool_use"
        elif scanner.incomplete:
            stop_reason = "max_tokens"
        else:
            stop_reason = "end_turn"
        yield StreamEvent(kind="done", stop_reason=stop_reason)

    # ── the whole-body path ─────────────────────────────────────────────────

    async def _from_body(self, body: dict[str, Any], request: Request) -> AsyncIterator[StreamEvent]:
        """Turn a non-streamed Responses body into the same event sequence."""
        error = body.get("error")
        if isinstance(error, dict):
            # An error shipped as JSON under a 200 is still an error; without
            # this it reads as an empty answer, the most expensive kind of wrong.
            message = error.get("message") or "an error"
            code = f" ({error['code']})" if error.get("code") else ""
            raise ProviderError(f"the endpoint reported {message} under HTTP 200{code}")
        output = body.get("output") or []
        text = "".join(
            part.get("text", "")
            for item in output
            if isinstance(item, dict)
            for part in (item.get("content") or [])
            if isinstance(part, dict) and part.get("type") == "output_text"
        )
        if text:
            yield StreamEvent(kind="text", text=text)
        calls = [
            item
            for item in output
            if isinstance(item, dict) and item.get("type") == "function_call" and item.get("name")
        ]
        for item in calls:
            yield StreamEvent(
                kind="tool_use",
                id=str(item.get("call_id") or ""),
                name=str(item.get("name") or ""),
                input=_parse_arguments(str(item.get("arguments") or "{}")),
            )
        reported = body.get("usage")
        if isinstance(reported, dict):
            usage = Usage(
                input_tokens=int(reported.get("input_tokens") or 0),
                output_tokens=int(reported.get("output_tokens") or 0),
            )
            if usage.input_tokens or usage.output_tokens:
                yield StreamEvent(kind="usage", usage=usage)
        yield StreamEvent(kind="done", stop_reason="tool_use" if calls else "end_turn")


class _Scan:
    """An incremental reader for one Responses stream.

    A class rather than inline code in ``stream`` because three facts have to
    survive the loop — whether anything streamed at all, whether the endpoint
    said the answer ended, and whether a whole JSON body arrived instead — and
    each of them changes what a failure *means*. Keeping them together is what
    makes the truncation flag possible.
    """

    __slots__ = (
        "_calls",
        "incomplete",
        "order",
        "saw_stream",
        "saw_terminal",
        "stream_error",
        "whole_body",
    )

    def __init__(self) -> None:
        self.order: list[str] = []
        self.whole_body: dict[str, Any] | None = None
        self.saw_stream = False
        self.saw_terminal = False
        self.incomplete = ""
        self.stream_error = ""
        self._calls: dict[str, dict[str, Any]] = {}

    def calls(self) -> list[dict[str, str]]:
        """The tool calls in the order they were announced, with names filled in."""
        return [
            self._calls[key] for key in self.order if self._calls.get(key, {}).get("name")
        ]

    def feed(self, line: str) -> list[tuple[str, Any]]:
        """Consume one stream line; return the events it produced.

        ``kind`` is ``text`` (with the delta), ``tool_use`` (a dispatched call —
        never emitted here, because the arguments arrive across many lines and
        are only complete at the end), ``usage`` (a :class:`Usage`) or ``error``.
        """
        current = line.strip()
        if not current:
            return []
        if current.startswith(("event:", "id:", ":", "retry:")):
            if current.startswith("event:"):
                self.saw_stream = True
            return []

        if current.startswith("data:"):
            self.saw_stream = True
            raw = current[len("data:") :].strip()
            if not raw:
                return []
            if raw == "[DONE]":
                # A proxy may send ``[DONE]`` where the endpoint would send
                # ``response.completed``; counting it as a terminator is what
                # keeps a properly ended answer from being reported as cut off.
                self.saw_terminal = True
                return []
            event = _loads(raw)
            return self._event(event) if isinstance(event, dict) else []

        event = _loads(current)
        if isinstance(event, dict):
            if "type" in event:
                self.saw_stream = True
                return self._event(event)
            # A whole JSON body: a proxy buffered it, or the endpoint answered
            # without streaming. Decide from the *body*, never from a header.
            self.whole_body = event
            return []
        if not self.saw_stream:
            raise ProviderError(
                "the endpoint answered with a body that is neither an event stream nor JSON "
                f'(first characters: "{current[:120]}")'
            )
        return []

    def _event(self, event: dict[str, Any]) -> list[tuple[str, Any]]:
        kind = event.get("type") or ""
        if kind == "response.output_text.delta":
            delta = event.get("delta")
            return [("text", delta)] if isinstance(delta, str) and delta else []
        if kind == "response.output_item.added":
            self._added(event)
            return []
        if kind == "response.function_call_arguments.delta":
            self._argument_delta(event)
            return []
        if kind == "response.function_call_arguments.done":
            entry = next(reversed(self._calls.values()), None) if self._calls else None
            arguments = event.get("arguments")
            if entry is not None and isinstance(arguments, str):
                entry["arguments"] = arguments
            return []
        if kind == "response.output_item.done":
            self._done_item(event)
            return []
        if kind in {"response.completed", "response.incomplete"}:
            self.saw_terminal = True
            response = event.get("response") or {}
            reported = response.get("usage") or {}
            usage = Usage(
                input_tokens=int(reported.get("input_tokens") or 0) if isinstance(reported, dict) else 0,
                output_tokens=int(reported.get("output_tokens") or 0) if isinstance(reported, dict) else 0,
            )
            if response.get("status") == "incomplete":
                details = response.get("incomplete_details") or {}
                self.incomplete = str(details.get("reason") or "the response was incomplete")
            return [("usage", usage)] if (usage.input_tokens or usage.output_tokens) else []
        if kind in {"response.failed", "error"}:
            self.saw_terminal = True
            response = event.get("response") or {}
            error = response.get("error") or {}
            self.stream_error = str(
                error.get("message") or event.get("message") or "the response failed"
            )
            return []
        if kind == "response.refusal.delta":
            # A refusal is an *answer*, not a failure: the surface that would
            # carry it is the transcript. Mapped to ``text`` because that is the
            # only event kind the turn engine records — a ``thought``-style kind
            # of its own would be a row the engine silently drops, which is a
            # worse outcome than showing the refusal as what the agent said.
            delta = event.get("delta")
            return [("text", delta)] if isinstance(delta, str) and delta else []
        return []

    def _added(self, event: dict[str, Any]) -> None:
        item = event.get("item") or {}
        if item.get("type") != "function_call":
            return
        key = str(item.get("id") or item.get("call_id") or f"call-{len(self._calls)}")
        if key not in self._calls:
            self.order.append(key)
        self._calls[key] = {
            "id": str(item.get("call_id") or ""),
            "name": str(item.get("name") or ""),
            "arguments": str(item.get("arguments") or ""),
        }

    def _argument_delta(self, event: dict[str, Any]) -> None:
        item = event.get("item") or {}
        key = item.get("id")
        entry = self._calls.get(str(key)) if isinstance(key, str) else None
        if entry is None and self._calls:
            # Deltas carry an ``item_id`` matching the item's own ``id``;
            # falling back to the newest call keeps a server that omits it
            # working, and costs nothing when it is present.
            entry = next(reversed(self._calls.values()))
        delta = event.get("delta")
        if entry is not None and isinstance(delta, str):
            entry["arguments"] += delta

    def _done_item(self, event: dict[str, Any]) -> None:
        item = event.get("item") or {}
        if item.get("type") != "function_call":
            return
        # The ``done`` item is authoritative: it carries the complete arguments
        # even when no deltas were emitted.
        key = str(item.get("id") or item.get("call_id") or "call-0")
        entry = self._calls.get(key) or {"id": "", "name": "", "arguments": ""}
        self._calls[key] = {
            "id": str(item.get("call_id") or entry["id"]),
            "name": str(item.get("name") or entry["name"]),
            "arguments": str(item.get("arguments") or entry["arguments"]),
        }
        if key not in self.order:
            self.order.append(key)


def to_responses_input(request: Request) -> tuple[str, list[dict[str, Any]]]:
    """The system prompt, and the conversation as Responses ``input`` items.

    The system prompt becomes ``instructions`` — the endpoint takes one, and
    leaving it in ``input`` as well would duplicate it. An assistant turn with
    both text and tool calls keeps the text as its own item first, so nothing
    the model said is dropped. Tool results become ``function_call_output``
    items keyed by the **same** ``call_id`` as their call, which is what lets
    the model match a result to it.
    """
    instructions = request.system.strip()
    items: list[dict[str, Any]] = []
    for message in request.messages:
        role = message.get("role", "user")
        content = message.get("content", "")
        if isinstance(content, str):
            items.append(_message_item(role, content))
            continue
        texts: list[str] = []
        calls: list[dict[str, Any]] = []
        for block in content or []:
            kind = getattr(block, "type", None) or (block.get("type") if isinstance(block, dict) else None)
            if kind == "text":
                texts.append(getattr(block, "text", "") or _get(block, "text"))
            elif kind == "tool_use":
                calls.append(
                    {
                        "type": "function_call",
                        "name": getattr(block, "name", "") or _get(block, "name"),
                        "arguments": json.dumps(getattr(block, "input", {}) or _get(block, "input", {})),
                        "call_id": getattr(block, "id", "") or _get(block, "id"),
                    }
                )
            elif kind == "tool_result":
                items.append(
                    {
                        "type": "function_call_output",
                        "call_id": getattr(block, "id", "") or _get(block, "id"),
                        "output": getattr(block, "content", "") or _get(block, "content", ""),
                    }
                )
        if texts:
            items.append(_message_item(role, "".join(texts)))
        items.extend(calls)
    return instructions, items


def _get(block: Any, key: str, default: Any = "") -> Any:
    return block.get(key, default) if isinstance(block, dict) else default


def _message_item(role: str, text: str) -> dict[str, Any]:
    if role == "assistant":
        return {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}
    return {"type": "message", "role": role, "content": [{"type": "input_text", "text": text}]}


def _loads(raw: str) -> Any:
    try:
        return json.loads(raw)
    except ValueError:
        return None


def _parse_arguments(raw: str, *, truncated: bool = False, identifier: str = "") -> dict[str, Any]:
    """Parse a tool call's arguments, naming a truncation as a truncation.

    ``finishReason`` answers two questions at once — what the loop should do, and
    whether the answer ended — and the reference implementation records that
    answering the first with it erased the second, so a half-written argument
    string read as "the model wrote bad JSON". The flag is carried into the
    sentence instead.
    """
    if not raw.strip():
        return {}
    try:
        parsed = json.loads(raw)
    except ValueError as exc:
        if truncated:
            raise ProviderError(
                f"the tool call {identifier or '(unnamed)'} was cut off before its arguments were "
                f"complete — the endpoint ended the response early. Retry, and ask for less per "
                f"call if it repeats. ({exc})"
            ) from None
        raise ProviderError(f"tool input was not valid JSON: {exc}") from None
    return parsed if isinstance(parsed, dict) else {"value": parsed}
