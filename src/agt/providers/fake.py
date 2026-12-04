"""Deterministic scripted provider for tests and offline runs.

A *script* is a list of turns; each turn is a list of :class:`ScriptStep`
values. The provider hands out the next turn on each ``stream`` call and raises
when the script runs out (so a test fails loudly instead of hanging on a model
that will never answer).

Two ways to build one:

* :class:`FakeProvider` on a :class:`~agt.providers.base.ModelConfig` whose
  ``base_url`` encodes the script path (``fake://<path>``), which is how a pty
  test points a real daemon at a scripted model.
* :func:`scripted_provider` for in-process tests that want the objects direct.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from agt.providers.base import (
    ModelConfig,
    ProviderError,
    Request,
    StreamEvent,
    Usage,
)

__all__ = ["FakeProvider", "ScriptStep", "scripted_provider"]


class ScriptStep:
    """One step of a scripted model turn."""

    __slots__ = ("delay", "input", "kind", "name", "stop_reason", "text", "thinking", "usage")

    def __init__(
        self,
        kind: str,
        *,
        text: str = "",
        name: str = "",
        input: dict[str, Any] | None = None,
        thinking: str = "",
        usage: Usage | None = None,
        stop_reason: str = "",
        delay: float = 0.0,
    ) -> None:
        self.kind = kind
        self.text = text
        self.name = name
        self.input = input or {}
        self.thinking = thinking
        self.usage = usage
        self.stop_reason = stop_reason
        self.delay = delay

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> ScriptStep:
        usage = raw.get("usage")
        return cls(
            raw.get("kind", "text"),
            text=raw.get("text", ""),
            name=raw.get("name", ""),
            input=raw.get("input") or {},
            thinking=raw.get("thinking", ""),
            usage=Usage(**usage) if isinstance(usage, dict) else None,
            stop_reason=raw.get("stop_reason", ""),
            delay=float(raw.get("delay", 0.0)),
        )

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"ScriptStep({self.kind!r}, {self.text!r}, {self.name!r})"


def scripted_provider(script: list[list[ScriptStep]], *, name: str = "fake") -> FakeProvider:
    """A provider that plays *script*, one inner list per model call."""
    return FakeProvider(ModelConfig(name=name, base_url="fake://"), script=script)


class FakeProvider:
    """Plays a fixed script; the last turn repeats if more calls arrive."""

    name = "fake"

    def __init__(self, config: ModelConfig, script: list[list[ScriptStep]] | None = None) -> None:
        self.config = config
        self.script = script if script is not None else []
        self.calls: list[Request] = []
        self._index = 0

    @staticmethod
    def _load(path: str) -> list[list[ScriptStep]]:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw = raw.get("turns", [])
        return [[ScriptStep.from_dict(step) for step in turn] for turn in raw]

    def _resolve_script(self) -> list[list[ScriptStep]]:
        if self.script:
            return self.script
        url = self.config.base_url
        if url.startswith("fake://") and len(url) > len("fake://"):
            self.script = self._load(url[len("fake://") :])
        return self.script

    async def stream(self, request: Request) -> AsyncIterator[StreamEvent]:
        script = self._resolve_script()
        self.calls.append(request)
        if not script:
            raise ProviderError("fake provider has no script")
        turn = script[min(self._index, len(script) - 1)]
        self._index += 1
        usage = Usage()
        stop_reason = ""
        for step in turn:
            if step.delay:
                import asyncio

                await asyncio.sleep(step.delay)
            if step.kind == "text":
                yield StreamEvent(kind="text", text=step.text)
            elif step.kind == "thinking":
                yield StreamEvent(kind="thinking", text=step.thinking)
            elif step.kind == "tool_use":
                yield StreamEvent(
                    kind="tool_use",
                    id=f"call_{self._index}_{step.name}",
                    name=step.name,
                    input=step.input,
                )
                stop_reason = "tool_use"
            elif step.kind == "usage":
                usage.add(step.usage or Usage())
            elif step.kind == "error":
                raise ProviderError(step.text or "scripted error", retryable=False)
            elif step.kind == "stop":
                stop_reason = step.stop_reason
        yield StreamEvent(kind="usage", usage=usage)
        yield StreamEvent(kind="done", stop_reason=stop_reason or "end_turn")
