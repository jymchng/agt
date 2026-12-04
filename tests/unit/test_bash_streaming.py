"""REND-10, daemon half: the Bash tool streams its output live.

``agt.turns.tools._bash`` used ``process.communicate()``, which returns only
when the command has finished: a client could not show a live tail of a slow
command because no line reached it until the end. These tests pin the new
behaviour — each line is handed to ``ToolContext.emit_output`` *as it is
produced* — and pin everything the old implementation guaranteed: the timeout
string, the kill, ``MAX_OUTPUT`` truncation, ``exit_code`` and the
``(no output)`` fallback.

The assertions are on timing as well as content, because "all the lines arrive
at the end" is exactly the bug: the emitter records the monotonic time of each
call and the test compares it against the process's own clock.
"""

from __future__ import annotations

import asyncio
import time

import pytest

from agt.turns.tools import MAX_OUTPUT, ToolContext, get_tool


def make_ctx(emitted: list[str] | None = None, *, clock: list[float] | None = None) -> ToolContext:
    async def emit(line: str) -> None:
        if emitted is not None:
            emitted.append(line)
        if clock is not None:
            clock.append(time.monotonic())

    return ToolContext(
        sandbox_root=None,
        session_id="s_bash",
        agent_id="a_bash",
        emit_output=emit if emitted is not None or clock is not None else None,
    )


async def run_bash(args: dict, ctx: ToolContext):
    return await get_tool("Bash").handler(args, ctx)


# ── streaming ────────────────────────────────────────────────────────────────


async def test_output_lines_reach_the_emitter_while_the_command_runs() -> None:
    """The first line is emitted *before* the command's last line is printed.

    ``printf a; sleep 0.4; printf b``: with ``communicate()`` both lines would
    arrive together at ~0.4 s. The test fails unless ``a`` was delivered at
    least ~0.3 s earlier, which is the whole point of the row.
    """
    emitted: list[str] = []
    clock: list[float] = []
    started = time.monotonic()
    result = await run_bash(
        {"command": "printf 'first\\n'; sleep 0.6; printf 'second\\n'"},
        make_ctx(emitted, clock=clock),
    )
    assert emitted == ["first", "second"]
    assert result.is_error is False
    assert clock[0] - started < 0.4, "the first line must not wait for the command"
    assert clock[1] - clock[0] > 0.3, "the second line must arrive separately"


async def test_streaming_preserves_the_full_output_for_the_model() -> None:
    """Streaming changes nothing about the answer the model receives."""
    emitted: list[str] = []
    result = await run_bash(
        {"command": "printf 'one\\ntwo\\nthree\\n'"},
        make_ctx(emitted),
    )
    assert emitted == ["one", "two", "three"]
    assert result.content == "one\ntwo\nthree"
    assert result.data["exit_code"] == 0
    assert result.data["stdout_lines"] == 3


async def test_stderr_is_streamed_too() -> None:
    emitted: list[str] = []
    result = await run_bash({"command": "printf 'oops\\n' >&2"}, make_ctx(emitted))
    assert emitted == ["oops"]
    assert "oops" in result.content


async def test_streaming_without_an_emitter_still_works() -> None:
    """``emit_output`` is optional: a unit-test or CLI context has none."""
    ctx = ToolContext(sandbox_root=None, session_id="s", agent_id="a")
    result = await run_bash({"command": "printf 'quiet\\n'"}, ctx)
    assert result.content == "quiet"


async def test_a_failing_emitter_does_not_hang_or_fail_the_command() -> None:
    """A subscriber that raises (a disconnected client) is ignored, not fatal."""
    calls: list[str] = []

    async def broken(line: str) -> None:
        calls.append(line)
        raise RuntimeError("client gone")

    ctx = ToolContext(
        sandbox_root=None, session_id="s", agent_id="a", emit_output=broken
    )
    result = await run_bash({"command": "printf 'a\\nb\\n'"}, ctx)
    assert calls == ["a", "b"]
    assert result.content == "a\nb"


async def test_large_output_does_not_deadlock() -> None:
    """Both pipes are drained concurrently, so a full pipe cannot wedge the child.

    ``MAX_OUTPUT`` (64 KiB) of output on each of stdout and stderr is far more
    than the ~64 KiB pipe buffer: reading the streams one after the other
    would block for ever. The test only has to finish.
    """
    emitted: list[str] = []
    result = await asyncio.wait_for(
        run_bash(
            {
                "command": (
                    "for i in $(seq 1 4000); do "
                    "echo 'stdout line with some padding to fill the pipe buffer'; "
                    "echo 'stderr line with some padding to fill the pipe buffer' >&2; "
                    "done"
                )
            },
            make_ctx(emitted),
        ),
        timeout=60,
    )
    assert result.is_error is False
    assert len(emitted) == 8000
    # Truncation still applies to what the model sees.
    assert result.content.endswith("chars]")
    assert len(result.content) > MAX_OUTPUT


async def test_interleaved_stdout_and_stderr_are_both_kept() -> None:
    emitted: list[str] = []
    result = await run_bash(
        {"command": "printf 'a\\n'; printf 'b\\n' >&2; printf 'c\\n'"},
        make_ctx(emitted),
    )
    assert sorted(emitted) == ["a", "b", "c"]
    assert "a" in result.content and "b" in result.content and "c" in result.content


# ── preserved behaviour ──────────────────────────────────────────────────────


async def test_timeout_still_returns_the_timeout_error_and_kills_the_process() -> None:
    """The string the row and the model both rely on is unchanged."""
    emitted: list[str] = []
    started = time.monotonic()
    result = await asyncio.wait_for(
        run_bash({"command": "printf 'started\\n'; sleep 30", "timeout": 0.4}, make_ctx(emitted)),
        timeout=15,
    )
    elapsed = time.monotonic() - started
    assert result.is_error is True
    assert result.content == "Error: command timed out after 0.4s"
    assert elapsed < 5, "the process must be killed, not waited out"
    # The lines the command did produce were streamed before the timeout.
    assert emitted == ["started"]


async def test_a_nonzero_exit_keeps_its_exit_code_and_error_suffix() -> None:
    emitted: list[str] = []
    result = await run_bash({"command": "printf 'bad\\n'; exit 3"}, make_ctx(emitted))
    assert result.is_error is True
    assert result.data["exit_code"] == 3
    assert result.content.endswith("Error: Exit code 3")
    assert emitted == ["bad"]


async def test_a_silent_command_still_says_no_output() -> None:
    emitted: list[str] = []
    result = await run_bash({"command": "true"}, make_ctx(emitted))
    assert result.content == "(no output)"
    assert emitted == []


async def test_an_empty_command_is_a_protocol_error() -> None:
    from agt.exceptions import ProtocolError

    with pytest.raises(ProtocolError):
        await run_bash({"command": "   "}, make_ctx([]))
