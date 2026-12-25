"""Headless runs (``agt -p "<prompt>"``).

A headless run creates a session, submits one turn, waits for it to finish and
prints the answer. Nothing is drawn: no TUI, no trust dialog, no spinner. The
formats match Claude Code's ``--output-format``:

``text``
    Only the assistant's final text, one line per paragraph (the default).
``json``
    One JSON object with ``type``, ``subtype``, ``is_error``, ``result``,
    ``session_id``, ``duration_ms``, ``duration_api_ms``, ``num_turns``,
    ``total_cost_usd``, ``usage`` and ``model_usage``.
``stream-json``
    One JSON object per line, emitted as the turn progresses
    (``system``/``assistant``/``user``/``result``), so a parent process can
    follow the run without a TUI.

Costs come from the daemon's usage records. A model without prices reports
``total_cost_usd: null`` rather than a made-up zero (ARCH-04).
"""

from __future__ import annotations

import asyncio
import json
import sys
import time
from typing import Any, TextIO

from agt.ipc.client import RuntimeClient
from agt.plugins import points, registry

__all__ = ["FORMATS", "OutputFormat", "Writer", "format_result", "run_headless"]

RUN = points.declare(
    "headless.run", "around", "One headless run: (client, prompt, session_id=, output_format=, ...) -> result dict."
)
RESULT = points.declare(
    "headless.result", "filter", "The result object before it is written (context: session_id, items)."
)

#: The events a headless run follows.
TOPICS = ("turn.*", "session.mode_changed", "permission.*", "monitor.*")


class OutputFormat:
    TEXT = "text"
    JSON = "json"
    STREAM_JSON = "stream-json"


class Writer:
    """One output format: told what happens in the run, writes what it likes to ``stream``."""

    #: Event topics to subscribe to.
    topics: tuple[str, ...] = TOPICS

    def __init__(self, stream: TextIO, session_id: str) -> None:
        self.stream = stream
        self.session_id = session_id

    def start(self, info: dict[str, Any]) -> None:
        """The run begins; *info* has the model and the permission mode asked for."""

    def on_event(self, payload: dict[str, Any]) -> None:
        """One daemon event, as it happens."""

    def finish(self, result: dict[str, Any]) -> None:
        """The run is over."""

    @staticmethod
    def render(result: dict[str, Any]) -> str:
        """*result* as one string, for :func:`format_result`."""
        return json.dumps(result, ensure_ascii=False)


async def run_headless(client: RuntimeClient, prompt: str, **options: Any) -> dict:
    """Run one prompt headlessly and return the result object; see :func:`_run` for the options."""
    return await points.call(RUN, _run, client, prompt, **options)


async def _run(
    client: RuntimeClient,
    prompt: str,
    *,
    session_id: str | None = None,
    workspace_path: str | None = None,
    name: str = "headless",
    model: str | None = None,
    output_format: str = OutputFormat.TEXT,
    permission_mode: str | None = None,
    max_turns: int = 1,
    timeout: float = 900.0,
    out: TextIO | None = None,
) -> dict:
    """Run one prompt headlessly and return the result object.

    The result is also written to ``out`` in the requested format, so callers
    (tests, the CLI) can inspect the same data the user sees.
    """
    make_writer = FORMATS.get(output_format)
    if make_writer is None:
        raise ValueError(f"unknown output format {output_format!r}; expected one of {tuple(FORMATS)}")
    stream = out or sys.stdout
    started = time.monotonic()

    if session_id is None:
        created = await client.request(
            "session.create",
            {
                "name": name,
                "prompt": None,
                "model": model,
                **({"workspace_path": workspace_path} if workspace_path else {}),
            },
        )
        session_id = created["session"]["id"]
    if permission_mode:
        await client.request(
            "session.mode.set", {"session_id": session_id, "mode": permission_mode}
        )

    writer = make_writer(stream, session_id)
    writer.start({"model": model, "permission_mode": permission_mode})

    def on_event(frame) -> None:
        writer.on_event(frame.payload)

    client.on_push("event", on_event)
    await client.subscribe_events(list(writer.topics))

    submitted = await client.request(
        "turn.submit",
        {"session_id": session_id, "prompt": prompt, "source": "user", "model": model},
    )
    turn = submitted["turn"]

    finished = await _await_turn(client, session_id, turn["id"], timeout=timeout)
    turns_used = int(max_turns)

    items = await client.request("items.list", {"session_id": session_id, "limit": 2000})
    answer = _final_text(items["items"], turn["id"])
    usage = await _usage(client, session_id)

    duration_ms = int((time.monotonic() - started) * 1000)
    result = {
        "type": "result",
        "subtype": finished["status"],
        "is_error": finished["status"] not in {"completed"},
        "result": answer,
        "session_id": session_id,
        "duration_ms": duration_ms,
        "duration_api_ms": finished.get("duration_ms") or 0,
        "num_turns": turns_used,
        "total_cost_usd": usage["total_cost_usd"],
        "usage": usage["usage"],
        "model_usage": usage["model_usage"],
        "stop_reason": finished.get("stop_reason"),
        "error": finished.get("error"),
    }
    if not result["is_error"]:
        result["subtype"] = "success"

    result = points.apply(RESULT, result, session_id=session_id, items=items["items"])
    writer.finish(result)
    return result


async def _await_turn(
    client: RuntimeClient, session_id: str, turn_id: str, *, timeout: float
) -> dict:
    """Poll the turn until it reaches a terminal status."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        detail = await client.request("turn.get", {"turn_id": turn_id})
        row = detail["turn"]
        if row["status"] in {"completed", "failed", "cancelled"}:
            return row
        if loop.time() > deadline:
            await client.request(
                "turn.cancel", {"session_id": session_id, "turn_id": turn_id}
            )
            raise TimeoutError(f"turn did not finish within {timeout:.0f}s")
        await asyncio.sleep(0.1)


async def _usage(client: RuntimeClient, session_id: str) -> dict:
    report = await client.request("session.usage", {"session_id": session_id})
    usage = report["usage"]
    total = usage.get("totals") or {}
    return {
        "total_cost_usd": total.get("cost_usd"),
        "usage": {
            "input_tokens": total.get("input_tokens", 0),
            "output_tokens": total.get("output_tokens", 0),
            "cache_read_input_tokens": total.get("cache_read_tokens", 0),
            "cache_creation_input_tokens": total.get("cache_write_tokens", 0),
        },
        "model_usage": usage.get("by_model") or {},
    }


def _final_text(items: list[dict], turn_id: str) -> str:
    """The assistant text of the last assistant item in this turn."""
    texts = [
        item.get("content") or ""
        for item in items
        if item.get("kind") == "assistant" and item.get("turn_id") == turn_id
    ]
    if texts:
        return texts[-1].strip()
    return ""


class _Text(Writer):
    """Only the answer."""

    def finish(self, result: dict[str, Any]) -> None:
        if result["result"]:
            print(result["result"], file=self.stream)

    @staticmethod
    def render(result: dict[str, Any]) -> str:
        return result.get("result") or ""


class _Json(Writer):
    """One object at the end."""

    def finish(self, result: dict[str, Any]) -> None:
        print(json.dumps(result, ensure_ascii=False), file=self.stream)


class _StreamJson(Writer):
    """Emits ``stream-json`` lines as the daemon reports progress."""

    def __init__(self, stream: TextIO, session_id: str) -> None:
        super().__init__(stream, session_id)
        self._partial: dict[str, list[str]] = {}

    def _emit(self, payload: dict[str, Any]) -> None:
        payload.setdefault("session_id", self.session_id)
        print(json.dumps(payload, ensure_ascii=False), file=self.stream, flush=True)

    def start(self, info: dict[str, Any]) -> None:
        self._emit({"type": "system", "subtype": "init", **info})

    def finish(self, result: dict[str, Any]) -> None:
        self._emit(result)

    def on_event(self, payload: dict[str, Any]) -> None:
        event_type = payload.get("event_type") or payload.get("type")
        data = payload.get("payload") or {}
        if event_type == "turn.delta":
            kind = data.get("kind")
            if kind != "text":
                return
            text = data.get("text") or ""
            buffer = self._partial.setdefault(data.get("turn_id", ""), [])
            buffer.append(text)
            self._emit(
                {
                    "type": "assistant",
                    "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
                    "partial": True,
                    "turn_id": data.get("turn_id"),
                }
            )
        elif event_type == "turn.completed":
            turn_id = data.get("turn_id", "")
            text = "".join(self._partial.pop(turn_id, []))
            self._emit(
                {
                    "type": "assistant",
                    "message": {"role": "assistant", "content": [{"type": "text", "text": text}]},
                    "turn_id": turn_id,
                    "stop_reason": data.get("stop_reason"),
                }
            )
        elif event_type == "tool.execution.started":
            self._emit(
                {
                    "type": "user",
                    "message": {
                        "role": "user",
                        "content": [
                            {
                                "type": "tool_use",
                                "name": data.get("tool"),
                                "id": data.get("execution_id"),
                            }
                        ],
                    },
                }
            )
        elif event_type in {"turn.failed", "turn.cancelled"}:
            self._emit(
                {
                    "type": "result",
                    "subtype": "error",
                    "is_error": True,
                    "result": data.get("error") or data.get("reason") or event_type,
                }
            )


FORMATS = registry(
    "headless.formats",
    {OutputFormat.TEXT: _Text, OutputFormat.JSON: _Json, OutputFormat.STREAM_JSON: _StreamJson},
    "--output-format -> Writer class (or factory(stream, session_id)).",
)


def format_result(result: dict, output_format: str) -> str:
    """Render a result object for printing (used by the CLI and tests)."""
    return getattr(FORMATS.get(output_format, _Text), "render", _Text.render)(result)
