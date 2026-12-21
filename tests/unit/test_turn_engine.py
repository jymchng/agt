"""The turn scheduler starts one task per turn row, never two.

``_run_turn`` marks a row running only after its first awaits, so a drain that
looks at the queue in that window used to start the same queued row again: two
turn tasks for one prompt, each appending items and each firing the goal
evaluator.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from agt.turns.engine import TurnEngine


async def test_the_same_turn_is_started_only_once(monkeypatch):
    engine = TurnEngine(SimpleNamespace(), provider_factory=lambda _config: None)
    started: list[str] = []

    async def fake_run(session_id: str, turn_id: str) -> None:
        started.append(turn_id)
        await asyncio.sleep(0.05)

    async def no_drain(session_id: str) -> None:
        return None

    monkeypatch.setattr(engine, "_run_turn", fake_run)
    monkeypatch.setattr(engine, "_drain_after_turn", no_drain)

    engine._start("session_1", "turn_1")
    engine._start("session_1", "turn_1")
    await asyncio.sleep(0.1)

    assert started == ["turn_1"]


async def test_a_finished_turn_is_released_and_can_be_started_again(monkeypatch):
    """The guard is per turn id and does not leak after the task is done."""
    engine = TurnEngine(SimpleNamespace(), provider_factory=lambda _config: None)
    started: list[str] = []

    async def fake_run(session_id: str, turn_id: str) -> None:
        started.append(turn_id)

    async def no_drain(session_id: str) -> None:
        return None

    monkeypatch.setattr(engine, "_run_turn", fake_run)
    monkeypatch.setattr(engine, "_drain_after_turn", no_drain)

    engine._start("session_1", "turn_1")
    await asyncio.sleep(0.05)
    engine._start("session_1", "turn_1")
    await asyncio.sleep(0.05)

    assert started == ["turn_1", "turn_1"]
