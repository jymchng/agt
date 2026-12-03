"""Tests for the client registry, misc utils and the task scheduler."""

from __future__ import annotations

import asyncio
import logging

from agt.runtime.registry import ClientRegistry
from agt.tasks.scheduler import TaskScheduler
from agt.utils import new_id, setup_logging


class TestClientRegistry:
    def test_register_and_counts(self):
        registry = ClientRegistry()
        record = registry.register("conn1")
        record.client_kind = "tui"
        assert registry.counts() == {"total": 1, "by_kind": {"tui": 1}}
        assert registry.get("conn1").client_kind == "tui"
        assert registry.get("missing") is None

    def test_event_pattern_matching(self):
        registry = ClientRegistry()
        registry.register("c1")
        registry.set_patterns("c1", ["agent.*"])
        assert registry.matches("c1", "agent.progress")
        assert not registry.matches("c1", "task.progress")
        registry.set_patterns("c1", ["session.created", "runtime.*"])
        assert registry.matches("c1", "session.created")
        assert registry.matches("c1", "runtime.stopped")
        assert not registry.matches("c1", "agent.progress")

    def test_remove_and_snapshot(self):
        registry = ClientRegistry()
        registry.register("c1").agent_id = "agent_1"
        registry.register("c2")
        assert [r["connection_id"] for r in registry.snapshot()] == ["c1", "c2"]
        assert registry.clients_for_agent("agent_1")
        registry.remove("c1")
        assert registry.clients_for_agent("agent_1") == []
        registry.remove("c1")  # idempotent
        assert registry.counts()["total"] == 1

    def test_set_patterns_creates_record(self):
        registry = ClientRegistry()
        patterns = registry.set_patterns("new-conn", ["a", "b"])
        assert patterns == ["a", "b"]
        assert registry.get("new-conn") is not None


def test_setup_logging_idempotent():
    setup_logging("WARNING", None)
    logger = logging.getLogger("agt")
    assert logger.level == logging.WARNING
    setup_logging("DEBUG", None)
    assert logger.level == logging.DEBUG
    assert logger.propagate is False


def test_setup_logging_bad_level_falls_back():
    setup_logging("nonsense", None)
    logger = logging.getLogger("agt")
    # Unknown levels fall back to INFO via the getattr default.
    assert logger.level == logging.INFO
    setup_logging("INFO", None)


def test_setup_logging_with_file(tmp_path):
    log_file = tmp_path / "logs" / "agt.log"
    setup_logging("INFO", log_file)
    logging.getLogger("agt.test.file").info("hello file")
    for handler in logging.getLogger("agt").handlers:
        handler.flush()
    assert log_file.exists()


def test_new_id_basic():
    value = new_id("task")
    assert value.startswith("task_")


class FakeTaskManager:
    def __init__(self) -> None:
        self.assigned: list[tuple[str, str]] = []

    async def list_all(self, session_id=None, agent_id=None, status=None):
        if status == "ready":
            return [
                {"id": "t1", "session_id": "s1", "agent_id": None},
                {"id": "t2", "session_id": "s1", "agent_id": "already"},
            ]
        return []

    async def assign(self, task_id: str, agent_id: str) -> None:
        self.assigned.append((task_id, agent_id))


class FakeAgentManager:
    def __init__(self) -> None:
        self._agents = [
            {"id": "agent_a", "session_id": "s1", "status": "idle"},
            {"id": "agent_b", "session_id": "s1", "status": "idle"},
        ]

    async def list(self, session_id=None, statuses=None):
        return [a for a in self._agents if a["session_id"] == session_id]


async def test_scheduler_assigns_round_robin():
    tasks = FakeTaskManager()
    agents = FakeAgentManager()
    scheduler = TaskScheduler(tasks, agents, interval=0.05)
    assigned = await scheduler.sweep()
    assert assigned == 1  # t2 already has an agent
    assert tasks.assigned[0][0] == "t1"
    # Two sweeps alternate between the two idle agents.
    await scheduler.sweep()
    assert tasks.assigned[-1][1] == "agent_b"
    await scheduler.stop()


async def test_scheduler_loop_runs_and_stops():
    tasks = FakeTaskManager()
    agents = FakeAgentManager()
    scheduler = TaskScheduler(tasks, agents, interval=0.05)
    scheduler.start()
    await asyncio.sleep(0.15)
    await scheduler.stop()
    assert scheduler._task is None
