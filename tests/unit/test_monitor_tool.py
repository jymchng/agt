"""The ``Monitor`` tool really starts a monitor (REND-16, MON-01).

The row ``● Monitor(<description>)`` / ``⎿ Monitor started · task <id>`` is only
honest if something starts a monitor. Before this test the tool was *declared*
and unusable: ``_monitor`` refuses with "Monitor is unavailable without a process
supervisor" whenever ``ToolContext.start_monitor`` is ``None``, and nothing ever
set it — the runtime had no such method, so every call from the model failed.

What is asserted here is the wiring, not the monitor's own behaviour: the runtime
method exists, it reaches ``MonitorManager.start`` with the arguments the tool
passes, the tool's result text carries the task id the row prints, and a runtime
built without monitoring refuses in words rather than with an ``AttributeError``.
"""

from __future__ import annotations

from functools import partial

import pytest

from agt.turns.tools import ToolContext, ToolResult, _monitor


class _FakeMonitors:
    """A stand-in for ``MonitorManager`` that records how it was called."""

    def __init__(self) -> None:
        self.calls: list[dict] = []
        self.raise_with: Exception | None = None

    async def start(self, **kwargs) -> dict:
        self.calls.append(kwargs)
        if self.raise_with is not None:
            raise self.raise_with
        return {"id": "mon_abc123", "description": kwargs.get("description")}


class _FakeRuntime:
    def __init__(self, monitors: _FakeMonitors | None) -> None:
        self.monitors = monitors


def _bound(runtime: _FakeRuntime):
    """The real ``Runtime.start_monitor``, bound to a stand-in runtime.

    Using the unbound method keeps the *production* body in the test while the
    manager and the database stay fake — the alternative, a lambda in the test,
    would prove only that the lambda was called.
    """
    from agt.runtime.lifecycle import Runtime

    return partial(Runtime.start_monitor, runtime)


def _context(runtime: _FakeRuntime) -> ToolContext:
    """A context whose ``start_monitor`` is the runtime's method, as the engine wires it."""
    return ToolContext(
        sandbox_root=None,
        session_id="sess_1",
        agent_id="agent_1",
        # The engine binds the *runtime's* ``start_monitor``, so this exercises
        # the real method rather than a lambda that could drift from it.
        start_monitor=_bound(runtime),
    )


# ── the runtime method ───────────────────────────────────────────────────────


async def test_the_runtime_exposes_start_monitor() -> None:
    """The field the engine reads must exist, or the tool is dead code."""
    from agt.runtime.lifecycle import Runtime

    assert hasattr(Runtime, "start_monitor")
    assert callable(Runtime.start_monitor)


async def test_start_monitor_reaches_the_manager_with_the_tools_arguments() -> None:
    from agt.runtime.lifecycle import Runtime

    monitors = _FakeMonitors()
    runtime = _FakeRuntime(monitors)
    record = await Runtime.start_monitor(
        runtime,  # type: ignore[arg-type]
        session_id="sess_1",
        agent_id="agent_1",
        description="watch the build",
        command="make -s watch",
        deadline=60.0,
        source="process",
    )
    assert record["id"] == "mon_abc123"
    assert monitors.calls == [
        {
            "session_id": "sess_1",
            "agent_id": "agent_1",
            "description": "watch the build",
            "command": "make -s watch",
            "process_id": None,
            "deadline": 60.0,
            "source": "process",
            # No pattern asked for: the filter is off, and saying so explicitly
            # keeps the tool's contract visible at the call site.
            "pattern": None,
            "pattern_is_regex": False,
        }
    ]


async def test_a_runtime_without_monitoring_refuses_in_words() -> None:
    """``monitor_enabled=False`` must say so, not raise ``AttributeError``."""
    from agt.runtime.lifecycle import Runtime

    with pytest.raises(RuntimeError, match="monitoring is disabled"):
        await Runtime.start_monitor(
            _FakeRuntime(None),  # type: ignore[arg-type]
            session_id="s",
            agent_id=None,
            description="d",
        )


async def test_the_tool_cannot_start_when_the_runtime_has_no_manager() -> None:
    """The same refusal, reached the way a model reaches it."""
    from agt.exceptions import ProtocolError

    runtime = _FakeRuntime(None)
    from agt.runtime.lifecycle import Runtime

    ctx = ToolContext(
        sandbox_root=None,
        session_id="s",
        agent_id="a",
        start_monitor=lambda **kwargs: Runtime.start_monitor(runtime, **kwargs),  # type: ignore[arg-type]
    )
    with pytest.raises(RuntimeError, match="monitoring is disabled"):
        await _monitor({"description": "watch"}, ctx)
    del ProtocolError


# ── the tool ─────────────────────────────────────────────────────────────────


async def test_the_monitor_tool_starts_a_monitor_and_names_its_task() -> None:
    monitors = _FakeMonitors()
    runtime = _FakeRuntime(monitors)
    started = await _monitor({"command": "make -s watch", "description": "the build"}, _context(runtime))
    assert isinstance(started, ToolResult)
    assert started.content == "Monitor started · task mon_abc123"
    assert monitors.calls[0]["command"] == "make -s watch"
    assert monitors.calls[0]["description"] == "the build"


async def test_the_tool_passes_its_deadline_and_source_through() -> None:
    monitors = _FakeMonitors()
    await _monitor(
        {"command": "sleep 1", "timeout": 30, "source": "process"},
        _context(_FakeRuntime(monitors)),
    )
    assert monitors.calls[0]["deadline"] == 30
    assert monitors.calls[0]["source"] == "process"


async def test_a_monitor_that_cannot_start_fails_the_call_instead_of_lying() -> None:
    """A tool that cannot monitor must not return a row claiming it did."""
    from agt.exceptions import ProtocolError

    ctx = ToolContext(
        sandbox_root=None,
        session_id="s",
        agent_id="a",
        start_monitor=None,
    )
    with pytest.raises(ProtocolError, match="unavailable"):
        await _monitor({"description": "watch"}, ctx)
