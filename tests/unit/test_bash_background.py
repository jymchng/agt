"""BG-01, daemon half: the Bash tool's ``run_in_background`` flag.

The row: *"The model's shell tool takes a run-in-background flag. The daemon
starts a managed process owned by the session and returns at once. … Process
start follows the shell permission rules."*

Three things are pinned here, and each of them is a way the feature can be
wrong while looking right:

* **It returns at once.** A backgrounded ``sleep 30`` must not take 30 s: the
  handler spawns and returns, and the elapsed time is the assertion, not just
  the returned string.
* **It is a managed process, not an orphan.** The start goes through
  ``agt.processes.ProcessSupervisor`` (via ``ToolContext.start_background``) with
  ``kind="background_shell"``, so the daemon can count it and kill it with the
  runtime.
* **The permission rules are unchanged.** The flag is a branch *inside* the
  handler, downstream of :meth:`agt.turns.engine.TurnEngine._authorize`, so the
  same mode/grant/human decision applies to a background start as to a
  foreground one — including ``plan`` mode refusing a non-read-only command
  before anything is spawned.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest

from agt.exceptions import PermissionDeniedError, ProtocolError
from agt.sessions.parity import ModeService
from agt.turns.engine import TurnEngine
from agt.turns.tools import BACKGROUND_ROW, ToolContext, get_tool

# ── fakes: only what the code under test reads ──────────────────────────────


class FakeModes:
    """The permission-mode answers, taken from the real :class:`ModeService`.

    The statics are the product code's, so the test cannot drift from the mode
    matrix the daemon really uses; only the "which mode is the session in" part
    is faked.
    """

    def __init__(self, mode: str = "default") -> None:
        self.mode = mode

    async def get(self, session_id: str) -> str:  # pragma: no cover - not used
        return self.mode

    is_plan = staticmethod(ModeService.is_plan)
    bypasses = staticmethod(ModeService.bypasses)
    allows_edits = staticmethod(ModeService.allows_edits)
    denies_asks = staticmethod(ModeService.denies_asks)


class FakeGrants:
    def __init__(self, decision: dict | None = None) -> None:
        self.decision = decision

    async def matches(self, **_kwargs) -> dict | None:
        return self.decision


class FakePermissions:
    """Records *whether a human was asked* and answers with a fixed decision."""

    def __init__(self, status: str = "approved") -> None:
        self.status = status
        self.asked: list[dict] = []

    async def request(self, **kwargs) -> dict[str, Any]:
        self.asked.append(kwargs)
        return {"status": self.status}


class FakeDispatcher:
    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []

    async def emit(self, event_type: str, **payload) -> None:
        self.events.append((event_type, payload))


class FakeRuntime:
    """A runtime whose parts the tool path touches: dispatcher, modes, the rest.

    ``_execute_tool`` reads ``dispatcher.emit``, ``modes.get``, ``grants``,
    ``permissions``, ``_resolve_session_workspace`` and ``_validate_tool_path``;
    a real :class:`agt.runtime.lifecycle.Runtime` would also want a database, a
    provider and a socket for every one of those, so the test supplies exactly
    the surface the engine uses.
    """

    def __init__(self, *, mode: str = "default", grants: dict | None = None,
                 permission_status: str = "approved") -> None:
        self.dispatcher = FakeDispatcher()
        self.modes = FakeModes(mode)
        self.grants = FakeGrants(grants)
        self.permissions = FakePermissions(permission_status)

    async def _resolve_session_workspace(self, session_id: str) -> str | None:
        return None

    def _validate_tool_path(self, root: str, candidate: str):
        from agt.workspaces.worktrees import WorktreeManager

        return WorktreeManager.validate_within_workspace(root, candidate)


def make_engine(runtime: FakeRuntime) -> TurnEngine:
    return TurnEngine(runtime, provider_factory=lambda _config: None)  # type: ignore[arg-type]


def make_ctx(started: list[dict] | None = None) -> ToolContext:
    """A tool context whose ``start_background`` records the request.

    It returns a record shaped like
    :func:`agt.turns.tools.start_background_shell`'s, so the handler is exercised
    against the contract the engine actually wires.
    """

    async def start_background(**kwargs) -> dict:
        if started is not None:
            started.append(kwargs)
        return {"process_id": "proc_bg1", "os_pid": 4242, "status": "running"}

    return ToolContext(
        sandbox_root=None,
        session_id="s_bg",
        agent_id="a_bg",
        start_background=start_background,
    )


TOOL = get_tool("Bash")


# ── the flag starts the command and returns at once ─────────────────────────


async def test_the_flag_starts_the_command_and_does_not_wait_for_it() -> None:
    """``run_in_background`` with a 30 s command returns immediately.

    The foreground form would block for the whole ``sleep``; the assertion is on
    the clock, because "returns the right string, eventually" is precisely the
    behaviour the row forbids.
    """
    started: list[dict] = []
    began = time.monotonic()
    result = await TOOL.handler(
        {"command": "sleep 30", "run_in_background": True}, make_ctx(started)
    )
    elapsed = time.monotonic() - began
    assert elapsed < 1.0, f"the tool blocked for {elapsed:.2f}s; it must return at once"
    assert result.is_error is False
    assert started and started[0]["command"] == "sleep 30"
    assert started[0]["session_id"] == "s_bg"
    assert started[0]["agent_id"] == "a_bg"


async def test_the_result_names_the_process_id_after_the_background_row() -> None:
    """The row is first (the ``⎿`` line), then the id the model needs."""
    result = await TOOL.handler(
        {"command": "make dev", "run_in_background": True}, make_ctx()
    )
    lines = result.content.splitlines()
    assert lines[0] == BACKGROUND_ROW == "Running in the background (↓ to manage)"
    assert "proc_bg1" in lines[1]
    assert result.data["background"] is True
    assert result.data["process_id"] == "proc_bg1"
    # The engine persists ``data``; the structured background block is what a
    # task page keys on, so it must carry the id too.
    assert result.background == {"process_id": "proc_bg1", "os_pid": 4242}


async def test_a_string_true_flag_is_honoured() -> None:
    """A model can send ``"true"``; the flag must not silently run foreground."""
    started: list[dict] = []
    await TOOL.handler({"command": "sleep 5", "run_in_background": "true"}, make_ctx(started))
    assert started, "a string 'true' must take the background path"


async def test_without_a_supervisor_the_tool_refuses_instead_of_forking() -> None:
    """No supervisor is an error, never a bare ``create_subprocess_shell``.

    An unsupervised child would not be counted, listed or killed, which is the
    orphan the row exists to avoid.
    """
    ctx = ToolContext(sandbox_root=None, session_id="s", agent_id="a")
    with pytest.raises(ProtocolError, match="process supervisor"):
        await TOOL.handler({"command": "sleep 1", "run_in_background": True}, ctx)


async def test_an_empty_command_is_still_refused_with_the_flag() -> None:
    with pytest.raises(ProtocolError, match="non-empty command"):
        await TOOL.handler({"command": "   ", "run_in_background": True}, make_ctx())


async def test_without_the_flag_the_command_still_runs_in_the_foreground() -> None:
    """The default path is untouched: the output comes back, there is no process."""
    started: list[dict] = []
    result = await TOOL.handler({"command": "printf 'inline\\n'"}, make_ctx(started))
    assert result.content == "inline"
    assert started == []
    assert result.background is None


async def test_the_tool_schema_offers_the_flag() -> None:
    schema = TOOL.input_schema
    assert "run_in_background" in schema["properties"]
    assert schema["properties"]["run_in_background"]["type"] == "boolean"
    assert "background" in TOOL.description


# ── the shell permission rules still apply ──────────────────────────────────


def _call(**args) -> Any:
    from agt.providers.base import StreamEvent

    return StreamEvent(kind="tool_use", id="toolu_1", name="Bash", input=args)


async def test_a_background_start_asks_a_human_in_manual_mode() -> None:
    """``default`` mode asks before it runs — the flag changes nothing.

    The same call is made twice, once foreground and once backgrounded, and both
    must park a human request with the *same* command: a backgrounded shell is
    not a way to skip the approval prompt.
    """
    for flag in ({}, {"run_in_background": True}):
        runtime = FakeRuntime(mode="default")
        engine = make_engine(runtime)
        await engine._execute_tool(
            "s_bg", {"id": "t1", "prompt": "hi"}, {"id": "a_bg", "name": "root"},
            _call(command="make dev", **flag), "default",
        )
        assert len(runtime.permissions.asked) == 1
        assert runtime.permissions.asked[0]["args"]["command"] == "make dev"
        assert runtime.permissions.asked[0]["category"] == "shell"


async def test_a_refused_prompt_runs_nothing_in_the_background() -> None:
    """A rejection must not spawn: the handler is never reached."""
    runtime = FakeRuntime(mode="default", permission_status="rejected")
    engine = make_engine(runtime)
    result = await engine._execute_tool(
        "s_bg", {"id": "t1", "prompt": "hi"}, {"id": "a_bg", "name": "root"},
        _call(command="rm -rf build", run_in_background=True), "default",
    )
    assert result.is_error is True
    assert "rejected" in result.content
    assert not any(event == "process.started" for event, _payload in runtime.dispatcher.events)


async def test_plan_mode_refuses_a_non_read_only_background_command() -> None:
    """Plan mode is read-only, backgrounded or not."""
    runtime = FakeRuntime(mode="plan")
    engine = make_engine(runtime)
    with pytest.raises(PermissionDeniedError, match="plan mode is read-only"):
        await engine._authorize(
            "s_bg", {"id": "a_bg", "name": "root"}, TOOL,
            {"command": "touch built.txt", "run_in_background": True}, "plan",
        )


async def test_plan_mode_allows_a_read_only_command_in_the_background() -> None:
    """A read-only command stays allowed in plan mode, with the flag too."""
    runtime = FakeRuntime(mode="plan")
    engine = make_engine(runtime)
    await engine._authorize(
        "s_bg", {"id": "a_bg", "name": "root"}, TOOL,
        {"command": "ls -la", "run_in_background": True}, "plan",
    )
    assert runtime.permissions.asked == []


async def test_a_grant_covers_a_background_start() -> None:
    """A "don't ask again" rule for the command covers the backgrounded form."""
    runtime = FakeRuntime(mode="default", grants={"decision": "allow"})
    engine = make_engine(runtime)
    await engine._authorize(
        "s_bg", {"id": "a_bg", "name": "root"}, TOOL,
        {"command": "make dev", "run_in_background": True}, "default",
    )
    assert runtime.permissions.asked == []


async def test_dont_ask_mode_refuses_a_background_start_it_cannot_approve() -> None:
    """``dontAsk`` refuses instead of asking — the background flag is no escape."""
    runtime = FakeRuntime(mode="dontAsk")
    engine = make_engine(runtime)
    result = await engine._execute_tool(
        "s_bg", {"id": "t1", "prompt": "hi"}, {"id": "a_bg", "name": "root"},
        _call(command="make dev", run_in_background=True), "dontAsk",
    )
    assert result.is_error is True
    assert "dontAsk" in result.content
    assert runtime.permissions.asked == [], "dontAsk must never raise a prompt"


# ── the managed process ─────────────────────────────────────────────────────


async def test_start_background_shell_supervises_the_command(runtime) -> None:
    """The starter really spawns via the supervisor, as a background shell.

    A real :class:`agt.processes.ProcessSupervisor` is used, so the assertions
    are on the supervisor's own records: the process exists, it is a
    ``background_shell`` (so the heartbeat monitor leaves it alone and it is
    never restarted), and it is running the command in its own session.
    """
    from agt.processes.models import ProcessKind, ProcessStatus
    from agt.turns.tools import start_background_shell

    record = await start_background_shell(
        runtime,
        session_id="s_bg",
        agent_id="a_bg",
        command="sleep 20",
        description="sleep",
    )
    try:
        assert record["os_pid"]
        instance = runtime.supervisor.get_instance(record["process_id"])
        assert instance.kind == ProcessKind.BACKGROUND_SHELL
        assert instance.session_id == "s_bg"
        assert instance.status is ProcessStatus.RUNNING
        assert instance.argv == ["/bin/sh", "-c", "sleep 20"]
        # The footer's count and the closing line both read this list.
        assert [i.instance_id for i in runtime.supervisor.background_shells("s_bg")] == [
            record["process_id"]
        ]
        # A plain child, not an agent: it registers nothing, and the liveness
        # monitor must not kill it for that silence.
        await runtime.supervisor.check_heartbeats()
        assert runtime.supervisor.get_instance(record["process_id"]).status is ProcessStatus.RUNNING
    finally:
        await runtime.supervisor.terminate_instance(record["process_id"], grace=2.0)
    await asyncio.sleep(0.05)
    assert runtime.supervisor.background_shells("s_bg") == []


async def test_a_background_shell_is_never_restarted(runtime) -> None:
    """``restart_policy="never"``: the command runs once, whatever its exit code."""
    from agt.turns.tools import start_background_shell

    record = await start_background_shell(
        runtime, session_id="s_bg", agent_id="a_bg", command="exit 3"
    )
    await asyncio.sleep(0.4)
    instance = runtime.supervisor.get_instance(record["process_id"])
    assert instance.restart_count == 0
    assert runtime.supervisor.background_shells("s_bg") == []
    assert instance.exit_code == 3


async def test_status_reports_the_shell_count_from_the_supervisor(runtime) -> None:
    """The footer's number is the daemon's: ``status()["background"]["shells"]``.

    The TUI never counts shells itself — it renders what ``runtime.status()``
    says — so this is the join between BG-01's process and BG-02's pill. With
    nothing running the count is a real ``0`` (the daemon *did* answer); it is
    the TUI that then omits the pill rather than drawing "0 shells".
    """
    from agt.tui.background_shell import footer_pill_from_status
    from agt.turns.tools import start_background_shell

    before = await runtime.status()
    assert before["background"]["shells"] == 0
    assert footer_pill_from_status(before) == ""

    record = await start_background_shell(
        runtime, session_id="s_bg", agent_id="a_bg", command="sleep 20"
    )
    try:
        during = await runtime.status()
        assert during["background"]["shells"] == 1
        assert footer_pill_from_status(during) == "1 shell \u00b7 \u2193 to manage"
    finally:
        await runtime.supervisor.terminate_instance(record["process_id"], grace=2.0)
        await asyncio.sleep(0.05)
    after = await runtime.status()
    assert after["background"]["shells"] == 0
    assert footer_pill_from_status(after) == ""


async def test_the_turn_summary_counts_a_shell_left_running(runtime) -> None:
    """``· 1 shell still running`` — the closing line's number, from the daemon.

    ``TurnEngine._finish_summary`` writes ``shells_still_running`` into the
    ``turn_summary`` item's payload; the transcript's own ``turn_summary``
    builder turns that into the tail (the plumbing from item to row is in
    ``agt.tui.items.fill_transcript``, named in the BG-01 row's notes).
    """
    from agt.tui.transcript import turn_summary
    from agt.turns.tools import start_background_shell

    record = await start_background_shell(
        runtime, session_id="s_bg", agent_id="a_bg", command="sleep 20"
    )
    try:
        shells = len(runtime.supervisor.background_shells("s_bg"))
        assert shells == 1
        row = turn_summary(seconds=10, done_at="12:58 PM", shells_running=shells).plain
        assert row.endswith("\u00b7 1 shell still running")
    finally:
        await runtime.supervisor.terminate_instance(record["process_id"], grace=2.0)


async def test_finish_summary_records_the_shell_count_on_the_turn_summary(runtime) -> None:
    """The closing line's input: ``shells_still_running`` on the ``turn_summary`` item.

    The daemon writes the number into the item's payload (and the kinds
    separately, because the line names them). The TUI-side plumbing that turns
    this payload into ``· 1 shell still running`` is the coordinator's
    ``agt.tui.items.fill_transcript`` edit named in the row's notes.
    """
    from agt.providers.base import Usage
    from agt.turns.engine import TurnEngine
    from agt.turns.tools import start_background_shell
    from tests.processes.test_supervisor import seed_agent

    await seed_agent(runtime, "a_bg", "s_bg")
    session = await runtime.sessions.get("s_bg")
    turn = await runtime.turn_store.enqueue(
        session_id="s_bg", prompt="run it in the background", source="user"
    )
    engine = TurnEngine(runtime, provider_factory=lambda _config: None)  # type: ignore[arg-type]
    record = await start_background_shell(
        runtime, session_id="s_bg", agent_id="a_bg", command="sleep 20"
    )
    try:
        await engine._finish_summary(
            "s_bg",
            turn,
            {"id": "a_bg", "name": "root"},
            Usage(),
            "end_turn",
            asyncio.get_running_loop().time(),
        )
        items = await runtime.items.list("s_bg")
        summary = [item for item in items if item["kind"] == "turn_summary"][-1]
        payload = summary["payload"]
        assert payload["shells_still_running"] == 1
        assert payload["monitors_still_running"] == 0
        assert payload["still_running"] == 1
        assert session is not None
    finally:
        await runtime.supervisor.terminate_instance(record["process_id"], grace=2.0)
        await asyncio.sleep(0.05)


async def test_an_agent_process_is_not_counted_as_a_shell(runtime) -> None:
    """The count is about shells: a spawned agent must not inflate it (BG-01/BG-02)."""
    from agt.processes.models import ProcessSpec

    instance = await runtime.supervisor.spawn(
        ProcessSpec(
            agent_id="a_other", session_id="s_bg", argv=["/bin/sh", "-c", "sleep 5"],
            restart_policy="never",
        )
    )
    try:
        assert runtime.supervisor.background_shells("s_bg") == []
        assert runtime.supervisor.background_shells() == []
    finally:
        await runtime.supervisor.terminate_instance(instance.instance_id, grace=2.0)
