"""Model-facing tools: specs offered to the model and their execution.

Claude Code's agent loop owns a small tool set (Bash, Read, Write, Edit,
Glob/Grep, TodoWrite, Task, AskUserQuestion, Monitor, …). This module is the
agt equivalent: every tool declares a name, a description (the text the model
sees), a JSON-schema ``input_schema`` and a permission category. The turn
engine converts those to :class:`~agt.providers.base.ToolSpec` values, runs
each call through :class:`~agt.turns.engine.TurnEngine` and feeds the result
back to the model.

Execution itself is deliberately thin: each handler takes the already-resolved
arguments and the calling agent's sandbox root, and returns a
:class:`ToolResult`. Permission checks, transcript rows and usage accounting
live in the engine so a new tool cannot forget them.

Everything here is open to plugins (``docs/plugins/tools.md``): the tools are
the ``tools`` registry, each run goes through :func:`run_tool`, each shell
command through :func:`run_shell` or :func:`start_background_shell`.
"""

from __future__ import annotations

import asyncio
import contextlib
import fnmatch
import logging
import os
import re
import signal
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from agt.exceptions import NotFoundError, PathSafetyError, ProtocolError
from agt.plugins import PluginVeto, points, registry
from agt.processes.backend import spawn
from agt.seams import table_limit
from agt.utils import truncate

logger = logging.getLogger(__name__)

__all__ = [
    "BUILTIN_TOOLS",
    "LIMITS",
    "READ_ONLY_COMMANDS",
    "TOOL_CATEGORIES",
    "ToolContext",
    "ToolResult",
    "ToolSpecEntry",
    "get_tool",
    "is_read_only_command",
    "limit",
    "run_shell",
    "run_tool",
    "shell_argv",
    "start_background_shell",
    "subject_for",
    "tool_specs",
]

MAX_OUTPUT = 64 * 1024
MAX_TIMEOUT = 600.0
#: How long a foreground command runs when the model names no timeout.
DEFAULT_TIMEOUT = 120.0

#: How much of a written file travels on ``tool.execution.completed`` so the
#: transcript can draw the numbered preview under the row. Claude Code shows
#: the file's lines for a ``Write``; the TUI caps what it draws at
#: :data:`agt.tui.transcript.OUTPUT_ROWS` anyway, so this only has to be large
#: enough to fill that, with room for a long line.
PREVIEW_MAX_CHARS = 8192

#: The result line Claude Code draws under a backgrounded shell call (BG-01).
#: It is the *first* line of the tool result, which is what makes the existing
#: transcript drawing put it under the ``⎿`` result marker: the TUI renders a
#: tool result's head lines as its ``⎿`` rows, so the row the user sees comes
#: from this string rather than from a second renderer.
#: ``agt.tui.background_shell`` builds the same row from the glyph set; the two
#: are kept in step by ``tests/tui/test_background_shell.py``.
BACKGROUND_ROW = "Running in the background (↓ to manage)"

LIMITS = registry(
    "tools.limits",
    {
        "output_chars": MAX_OUTPUT,
        "timeout": DEFAULT_TIMEOUT,
        "timeout_max": MAX_TIMEOUT,
        "preview_chars": PREVIEW_MAX_CHARS,
        "read_lines": 2000,
        "glob_results": 500,
        "grep_results": 250,
        "grep_line_chars": 200,
    },
    "Sizes and timeouts of the model tools, read on every call.",
)

SPEC = points.declare(
    "tool.spec", "filter", "A tool as offered, authorised and run (a ToolSpecEntry; context: name)."
)
RESOLVE = points.declare("tool.resolve", "around", "(name) -> ToolSpecEntry: find the tool the model called.")
ARGS = points.declare(
    "tool.args",
    "filter",
    "The arguments of a call, before hooks and permissions see them (context: tool, session_id, agent, turn).",
)
EXECUTE = points.declare(
    "tool.execute", "around", "(tool, args, ctx) -> ToolResult: run one authorised tool call."
)
RESULT = points.declare("tool.result", "filter", "The ToolResult of a call (context: tool, args, ctx).")
READ_ONLY = points.declare(
    "tool.command.read_only", "around", "(command) -> bool: may a shell command run without asking?"
)
SHELL_ARGV = points.declare(
    "tool.shell.argv", "around", "(command, *, cwd, background) -> argv that runs a shell string."
)
SHELL_SPAWN = points.declare(
    "tool.shell.spawn", "around", "(argv, *, cwd, new_session) -> process: start a foreground command."
)
SHELL_KILL = points.declare("tool.shell.kill", "around", "(process): stop a command and its children.")
SHELL_RUN = points.declare(
    "tool.shell.run", "around", "(command, *, cwd, timeout, emit) -> ToolResult: run a command and wait."
)
SHELL_BACKGROUND = points.declare(
    "tool.shell.background",
    "around",
    "(runtime, *, session_id, agent_id, command, description, cwd) -> dict: start a background command.",
)


def limit(name: str, default: Any) -> Any:
    """The limit in effect; *default* is agt's own, read from its constant now."""
    return table_limit(LIMITS, name, default)


@dataclass
class ToolContext:
    """Everything a tool handler may read: its sandbox, the runtime hooks."""

    sandbox_root: str | None
    session_id: str
    agent_id: str
    runtime: Any = None
    permissions: Any = None
    resolve: Callable[[str, str | None], Path] | None = None
    #: Emit a live output line to clients (``tool.execution.output``).
    emit_output: Callable[[str], Awaitable[None]] | None = None
    #: Register a background monitor for a process the tool starts.
    start_monitor: Callable[..., Awaitable[dict]] | None = None
    #: Start a command as a managed process owned by this session and return at
    #: once (BG-01). The engine wires this to the process supervisor, so a
    #: background shell is supervised, listed by the daemon and killed with the
    #: runtime — not a bare ``subprocess`` orphan.
    start_background: Callable[..., Awaitable[dict]] | None = None
    #: Ask the human to approve a plan (wired by the engine in plan mode).
    approve_plan: Callable[[str], Awaitable[bool]] | None = None

    def path(self, value: str) -> Path:
        if not self.sandbox_root:
            raise PathSafetyError("tool requires a sandboxed workspace root")
        if self.resolve is None:
            root = Path(self.sandbox_root).resolve()
            candidate = (root / value).resolve() if not os.path.isabs(value) else Path(value).resolve()
            if root != candidate and root not in candidate.parents:
                raise PathSafetyError(f"path {value!r} escapes the workspace")
            return candidate
        return self.resolve(self.sandbox_root, value)


@dataclass
class ToolResult:
    """What a tool returns to the model and to the transcript."""

    content: str
    is_error: bool = False
    #: A structured payload the engine may persist (a diff, a todo list …).
    data: dict[str, Any] = field(default_factory=dict)
    #: A running command kept in the background: ``{"process_id": …}``.
    background: dict[str, Any] | None = None
    #: How long the tool itself ran, in milliseconds. The engine times the
    #: handler, not the whole call: time a human spent on an approval prompt is
    #: not the tool working (REND-18).
    duration_ms: int = 0


Handler = Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]


@dataclass(frozen=True)
class ToolSpecEntry:
    """One tool: what the model sees, and how the daemon runs it."""

    name: str
    description: str
    input_schema: dict[str, Any]
    category: str | None
    handler: Handler
    #: Claude Code renders these tools as file edits (diff prompts, snapshots).
    edits_files: bool = False
    #: Tools with side effects outside the workspace (never in plan mode).
    mutating: bool = True

    def to_provider(self):
        from agt.providers.base import ToolSpec

        return ToolSpec(name=self.name, description=self.description, input_schema=self.input_schema)


# ── handlers ────────────────────────────────────────────────────────────────


async def _drain_stream(
    stream: asyncio.StreamReader,
    *,
    chunks: list[str],
    emit: Callable[[str], Awaitable[None]] | None,
) -> None:
    """Read *stream* line by line, appending and emitting each line as it lands.

    One task per stream, so stdout and stderr are drained *concurrently*: this
    is why :func:`_bash` used ``communicate()`` before, and reading the two
    sequentially would deadlock as soon as the child fills the pipe of the one
    being ignored (64 KiB on Linux — reachable by a few hundred log lines).

    ``readline`` rather than ``read``: a line is the unit the live tail shows,
    and it is also the unit the model sees, so a client can render each line the
    moment the program produced it. A chunk without a newline therefore waits
    for its ``\\n`` (or EOF), which is what a terminal does too.

    The line is emitted *unsanitised*: the daemon does not know what a client
    can draw, and the TUI sanitises every daemon string on the way in
    (:func:`agt.tui.sanitize.sanitize`).

    A failing ``emit`` must never stop the drain — a client that disconnected
    mid-command would otherwise leave the pipe unread and hang the command with
    the timeout as the only way out — so a raise is swallowed and logged.
    """
    while True:
        raw = await stream.readline()
        if not raw:
            return
        text = raw.decode(errors="replace")
        if text.endswith("\n"):
            text = text[:-1]
        chunks.append(text)
        if emit is None:
            continue
        try:
            await emit(text)
        except asyncio.CancelledError:
            raise
        except Exception:
            # A bad subscriber (a client that disconnected mid-command) must
            # not stop the drain: an unread pipe would hang the command.
            logger.debug("tool output subscriber failed", exc_info=True)


def _kill_tree(process) -> None:
    points.call(SHELL_KILL, _kill_process_group, process)


def _kill_process_group(process) -> None:
    """Kill *process* and, where the platform has process groups, its children.

    :func:`_bash` starts the shell in its own session (``start_new_session``),
    so the whole command is one process group. Killing only the shell would
    leave its children running — ``printf x; sleep 30`` killed at the shell
    leaves a ``sleep`` that still holds the stdout pipe open, so the read side
    never reaches EOF and the tool would appear to hang until the child exits
    on its own. On a platform without ``killpg`` this degrades to ``kill``.
    """
    # Only a backend that put the child in its own group may use killpg: a
    # thread-backed child shares the daemon's group, and killing that group
    # would kill the daemon (agt.processes.backend).
    from agt.processes.backend import get_backend

    killpg = getattr(os, "killpg", None)
    if killpg is not None and get_backend().has_process_groups:
        try:
            group = os.getpgid(process.pid)
            # A plugin's launcher may not have given the child its own group.
            if group != os.getpgrp():
                killpg(group, signal.SIGKILL)
                return
        except (ProcessLookupError, PermissionError, OSError, TypeError):
            pass
    try:
        process.kill()
    except ProcessLookupError:  # already gone
        pass


def _truthy(value: object) -> bool:
    """Whether a model-supplied flag is set (``true``, ``"true"``, ``1`` …)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return value.strip().casefold() in {"true", "1", "yes", "on"}
    if isinstance(value, (int, float)):
        return bool(value)
    return False


async def _bash_background(command: str, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Start *command* as a managed process and return at once (BG-01).

    Claude Code's Bash tool takes ``run_in_background``: the command keeps
    running after the tool returns, the session owns it, the user manages it
    with the ``↓ to manage`` panel and the closing line counts it.

    The process is started by :class:`agt.processes.ProcessSupervisor` (through
    ``ctx.start_background``, which the engine wires to a
    ``ProcessKind.BACKGROUND_SHELL`` spec), never by a bare
    ``create_subprocess_shell``: a supervised process is listed by the daemon,
    shows up in the footer's shell count, and is killed with the runtime instead
    of being orphaned when the daemon exits.

    The permission decision has already happened: this handler is only reached
    after :meth:`agt.turns.engine.TurnEngine._authorize`, exactly as the
    foreground path is, so a background start cannot slip past the shell rules.

    The result's *first* line is :data:`BACKGROUND_ROW`, because that is what
    the transcript draws under the tool row's ``⎿`` marker; the second names the
    process id, which is what the model needs to watch or stop it.
    """
    if ctx.start_background is None:
        raise ProtocolError("Bash cannot run in the background without a process supervisor")
    record = await ctx.start_background(
        session_id=ctx.session_id,
        agent_id=ctx.agent_id,
        command=command,
        description=str(args.get("description") or ""),
        cwd=ctx.sandbox_root or None,
    )
    process_id = str(record.get("process_id") or "")
    return ToolResult(
        # The row first (the TUI's ``⎿`` line), then the id the model needs.
        content=(
            f"{BACKGROUND_ROW}\n"
            f"Background command started as process {process_id}; watch it with "
            f'Monitor(process_id="{process_id}") or stop it with a task cancel.'
        ),
        data={
            "background": True,
            "process_id": process_id,
            "os_pid": record.get("os_pid"),
            "command": command,
        },
        background={"process_id": process_id, "os_pid": record.get("os_pid")},
    )


def shell_argv(command: str, *, cwd: str | None = None, background: bool = False) -> list[str]:
    """The argv that runs *command*, a shell string."""
    return points.call(SHELL_ARGV, _shell_argv, command, cwd=cwd, background=background)


def _shell_argv(command: str, *, cwd: str | None, background: bool) -> list[str]:
    _ = cwd
    shell = "/bin/sh" if background else (os.environ.get("SHELL") or "/bin/sh")
    return [shell, "-c", command]


async def start_background_shell(
    runtime: Any,
    *,
    session_id: str,
    agent_id: str,
    command: str,
    description: str = "",
    cwd: str | None = None,
) -> dict:
    """Start *command* as a managed process owned by *session_id* (BG-01)."""
    return await points.call(
        SHELL_BACKGROUND,
        _start_background_shell,
        runtime,
        session_id=session_id,
        agent_id=agent_id,
        command=command,
        description=description,
        cwd=cwd,
    )


async def _start_background_shell(
    runtime: Any,
    *,
    session_id: str,
    agent_id: str,
    command: str,
    description: str = "",
    cwd: str | None = None,
) -> dict:
    """Start *command* as a managed process owned by *session_id* (BG-01).

    The process is spawned by the runtime's existing
    :class:`agt.processes.ProcessSupervisor` — no second supervisor — with
    ``kind="background_shell"``, so the liveness monitor does not mistake it for
    an agent that never registered and the restart policy never re-runs it.
    Nothing waits for the command: the caller gets the process id at once.

    It is *not* a monitor (BG-11): a monitor wakes the model with the output,
    a background shell just keeps running and appears in the footer's count.
    """
    from agt.processes.models import ProcessKind, ProcessSpec, ProcessStatus

    supervisor = getattr(runtime, "supervisor", None)
    if supervisor is None:
        raise ProtocolError("Bash cannot run in the background without a process supervisor")
    spec = ProcessSpec(
        agent_id=agent_id,
        session_id=session_id,
        argv=shell_argv(command, cwd=cwd, background=True),
        cwd=cwd,
        # A background shell runs once; restarting it would run the command
        # twice, which is never what the model asked for.
        restart_policy="never",
        kind=ProcessKind.BACKGROUND_SHELL,
    )
    instance = await supervisor.spawn(spec)
    # A non-agent process never registers, so nothing would ever move it out of
    # ``starting``; it is running from the moment it was spawned. A command that
    # already exited has been classified by the exit watcher (which can run
    # during the ``spawn`` await): it must not be relabelled ``running``, or the
    # footer would count a shell that is already gone.
    if instance.status is ProcessStatus.STARTING:
        instance.status = ProcessStatus.RUNNING
        repo = getattr(runtime, "processes_repo", None)
        if repo is not None:
            await repo.update_fields(instance.instance_id, status=ProcessStatus.RUNNING.value)
    dispatcher = getattr(runtime, "dispatcher", None)
    if dispatcher is not None:
        # Durable, so a client that attaches later still learns the shell exists.
        await dispatcher.emit(
            "shell.background_started",
            session_id=session_id,
            agent_id=agent_id,
            process_id=instance.instance_id,
            os_pid=instance.os_pid,
            command=description or command,
        )
    return {
        "process_id": instance.instance_id,
        "os_pid": instance.os_pid,
        # The real status: a command that already exited must not be reported
        # as running, or the footer counts a shell that is gone.
        "status": instance.status.value,
    }


async def run_shell(
    command: str,
    *,
    cwd: str | None = None,
    timeout: float | None = None,
    emit: Callable[[str], Awaitable[None]] | None = None,
) -> ToolResult:
    """Run *command* and return its result, streaming each line to *emit*.

    The one shell runner in the daemon: the model's ``Bash`` tool
    (:func:`_bash`) and the user's own ``!command`` prompt (COMP-19,
    ``session.shell``) both go through it, so a command typed by a human
    behaves exactly like one the model ran — same timeout, same
    :data:`MAX_OUTPUT` truncation, same ``Error: Exit code N`` /
    ``(no output)`` shapes, same ordered stdout+stderr buffer.

    The caller owns the *permission* decision. ``_bash`` has already been
    authorised by the engine; ``session.shell`` asks the same permission
    service before calling this, which is why an approval card appears for a
    mutating command typed with ``!``.
    """
    command = command.strip()
    if not command:
        raise ProtocolError("a shell command must not be empty")
    if timeout is None:
        timeout = limit("timeout", DEFAULT_TIMEOUT)
    timeout = min(float(timeout), limit("timeout_max", MAX_TIMEOUT))
    return await points.call(SHELL_RUN, _run_shell, command, cwd=cwd, timeout=timeout, emit=emit)


async def _run_shell(
    command: str,
    *,
    cwd: str | None,
    timeout: float,
    emit: Callable[[str], Awaitable[None]] | None,
) -> ToolResult:
    # A shell string is run by the platform shell, through the process backend
    # so WASIX (no ``start_new_session``, no asyncio pipe transports) can run
    # commands at all (agt.processes.backend).
    process = await points.call(
        SHELL_SPAWN, spawn, shell_argv(command, cwd=cwd), cwd=cwd, new_session=True
    )
    assert process.stdout is not None and process.stderr is not None
    # stdout and stderr share one ordered buffer: the reader that got there
    # first wins, which is how the terminal showed it to whoever ran the
    # command by hand. Line counts stay separate for the result's metadata.
    chunks: list[str] = []
    counts = {"stdout": 0, "stderr": 0}

    async def drain(stream: asyncio.StreamReader, name: str) -> None:
        before = len(chunks)
        await _drain_stream(stream, chunks=chunks, emit=emit)
        counts[name] += len(chunks) - before

    readers = [
        asyncio.create_task(drain(process.stdout, "stdout")),
        asyncio.create_task(drain(process.stderr, "stderr")),
    ]
    timed_out = False
    try:
        # ``gather`` over the process *and* both readers: ``process.wait`` alone
        # can return while a pipe still holds buffered output, and the tail of
        # a command's output is exactly what a user is waiting to read.
        await asyncio.wait_for(asyncio.gather(process.wait(), *readers), timeout=timeout)
    except TimeoutError:
        timed_out = True
        _kill_tree(process)
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        try:
            await asyncio.wait_for(process.wait(), timeout=5.0)
        except TimeoutError:  # pragma: no cover - SIGKILL to the group is immediate
            logger.warning("bash process %s survived SIGKILL", process.pid)
    except asyncio.CancelledError:
        # The turn was interrupted: do not leave the command running.
        for reader in readers:
            reader.cancel()
        await asyncio.gather(*readers, return_exceptions=True)
        if process.returncode is None:
            _kill_tree(process)
            with contextlib.suppress(Exception):
                await process.wait()
        raise
    finally:
        for reader in readers:
            if not reader.done():  # pragma: no cover - defensive
                reader.cancel()

    if timed_out:
        return ToolResult(content=f"Error: command timed out after {timeout}s", is_error=True)

    body = "\n".join(chunks)
    max_output = limit("output_chars", MAX_OUTPUT)
    if process.returncode not in (0, None):
        return ToolResult(
            content=truncate(f"{body}\nError: Exit code {process.returncode}", max_output),
            is_error=True,
            data={"exit_code": process.returncode},
        )
    return ToolResult(
        content=truncate(body or "(no output)", max_output),
        data={"exit_code": 0, "stdout_lines": counts["stdout"]},
    )


async def _bash(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Run a shell command, streaming its output to clients while it runs.

    REND-10: the daemon must stream tool output live. :func:`run_shell` drains
    both pipes and hands each line to ``ctx.emit_output`` (the engine wires that
    to ``tool.execution.output``) as it arrives, so a client can show a live
    tail instead of a frozen ``Running…``. The same lines are assembled into the
    :class:`ToolResult` the model receives, so streaming changes nothing about
    the answer.

    What is preserved exactly: the timeout (``Error: command timed out after
    {timeout}s``, process killed and reaped, reader tasks cancelled),
    :data:`MAX_OUTPUT` truncation, ``exit_code`` in ``data``, and the
    ``(no output)`` fallback for a silent command.
    """
    command = str(args.get("command", "")).strip()
    if not command:
        raise ProtocolError("Bash requires a non-empty command")
    if _truthy(args.get("run_in_background")):
        # BG-01: the session keeps the command, the turn does not wait for it.
        # This is a *branch of the same tool*, after the engine's permission
        # check, so a background start follows the shell rules identically.
        return await _bash_background(command, args, ctx)
    timeout = float(args.get("timeout") or limit("timeout", DEFAULT_TIMEOUT))
    return await run_shell(
        command, cwd=ctx.sandbox_root or None, timeout=timeout, emit=ctx.emit_output
    )


async def _read(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = ctx.path(str(args.get("file_path") or args.get("path") or ""))
    if not path.is_file():
        raise NotFoundError(f"file {args.get('file_path') or args.get('path')!r} not found")
    offset = int(args.get("offset", 0) or 0)
    count = int(args.get("limit") or limit("read_lines", 2000))
    lines = path.read_text(errors="replace").splitlines()
    chunk = lines[offset : offset + count]
    numbered = "\n".join(f"{index + offset + 1}\t{line}" for index, line in enumerate(chunk))
    more = len(lines) - (offset + len(chunk))
    tail = f"\n… +{more} lines" if more > 0 else ""
    return ToolResult(
        content=truncate(numbered + tail, limit("output_chars", MAX_OUTPUT)),
        data={"path": str(path), "lines": len(chunk), "total_lines": len(lines)},
    )


async def _write(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = ctx.path(str(args.get("file_path") or args.get("path") or ""))
    content = str(args.get("content", ""))
    existed = path.exists()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    count = content.count("\n") + (1 if content and not content.endswith("\n") else 0)
    verb = "Updated" if existed else "Wrote"
    data: dict[str, Any] = {
        "path": str(path),
        "lines": count,
        "created": not existed,
        "content": content,
    }
    # Small files carry their content to the transcript so a finished row draws
    # the numbered preview Claude Code shows (``⎿  Wrote 2 lines to demo.py``
    # then ``  1 def hello():``). It is the write's own input — the daemon
    # already had it, so nothing is read back off disk, which also means the
    # preview is what the model *sent* even if a later edit changed the file.
    # Bounded because a whole-file write of a large file would put megabytes on
    # the event stream and fill the screen with lines nobody can scan.
    if len(content) <= limit("preview_chars", PREVIEW_MAX_CHARS):
        data["preview"] = {"after": content}
    return ToolResult(
        content=f"{verb} {count} lines to {path.name}",
        data=data,
    )


def _apply_edit(text: str, old: str, new: str, *, replace_all: bool) -> tuple[str, int]:
    if old == "":
        raise ProtocolError("Edit requires a non-empty old_string")
    occurrences = text.count(old)
    if occurrences == 0:
        raise ProtocolError("old_string not found in file")
    if occurrences > 1 and not replace_all:
        raise ProtocolError(f"old_string appears {occurrences} times; pass replace_all or more context")
    if replace_all:
        return text.replace(old, new), occurrences
    return text.replace(old, new, 1), 1


async def _edit(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    path = ctx.path(str(args.get("file_path") or args.get("path") or ""))
    if not path.is_file():
        raise NotFoundError(f"file {args.get('file_path')!r} not found")
    original = path.read_text(errors="replace")
    updated, count = _apply_edit(
        original,
        str(args.get("old_string", "")),
        str(args.get("new_string", "")),
        replace_all=bool(args.get("replace_all", False)),
    )
    path.write_text(updated)
    return ToolResult(
        content=f"Updated {path.name}",
        data={"path": str(path), "replacements": count, "before": original, "after": updated},
    )


def _files_under(ctx: ToolContext, root: Path) -> Iterator[tuple[Path, Path]]:
    """``(path as found, path to read)`` of every file below *root* a tool may read.

    Each one passes the check a direct read makes: a link in the workspace may
    lead out of it.
    """
    for candidate in sorted(root.rglob("*")):
        if not candidate.is_file():
            continue
        try:
            yield candidate, ctx.path(str(candidate))
        except (PathSafetyError, PluginVeto):
            continue


async def _glob(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    pattern = str(args.get("pattern", "**/*"))
    root = ctx.path(str(args.get("path", ".") or "."))
    base = ctx.path(".")
    matches = sorted(str(found.relative_to(base)) for found, _ in _files_under(ctx, root))
    hits = [m for m in matches if fnmatch.fnmatch(m, pattern) or fnmatch.fnmatch(Path(m).name, pattern)]
    return ToolResult(
        content="\n".join(hits[: limit("glob_results", 500)]) or "(no matches)",
        data={"count": len(hits)},
    )


async def _grep(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    pattern = str(args.get("pattern", ""))
    if not pattern:
        raise ProtocolError("Grep requires a pattern")
    try:
        regex = re.compile(pattern)
    except re.error:
        regex = re.compile(re.escape(pattern))
    root = ctx.path(str(args.get("path", ".") or "."))
    max_hits = int(args.get("head_limit") or limit("grep_results", 250))
    line_chars = limit("grep_line_chars", 200)
    hits: list[str] = []
    for candidate, readable in _files_under(ctx, root):
        # Hidden is judged below the root: the workspace may itself be in a
        # dot-directory, and a hidden root was asked for by name.
        if any(part.startswith(".") for part in candidate.relative_to(root).parts):
            continue
        try:
            text = readable.read_text(errors="replace")
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if regex.search(line):
                hits.append(f"{candidate.relative_to(root)}:{number}:{line[:line_chars]}")
                if len(hits) >= max_hits:
                    break
        if len(hits) >= max_hits:
            break
    return ToolResult(content="\n".join(hits) or "(no matches)", data={"count": len(hits)})


async def _todo_write(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    items = args.get("todos") or []
    if ctx.runtime is None:
        return ToolResult(content="todo list updated", data={"todos": items})
    await ctx.runtime.todos.replace(ctx.session_id, items, owner_agent_id=ctx.agent_id)
    done = sum(1 for item in items if item.get("status") == "completed")
    return ToolResult(
        content=f"{len(items)} tasks ({done} done)",
        data={"todos": items},
    )


async def _ask_user_question(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    questions = args.get("questions") or []
    if not questions:
        raise ProtocolError("AskUserQuestion requires at least one question")
    if ctx.runtime is None:
        raise ProtocolError("AskUserQuestion needs a runtime")
    answer = await ctx.runtime.questions.ask(
        session_id=ctx.session_id,
        agent_id=ctx.agent_id,
        questions=questions,
    )
    rendered = "\n".join(
        f"{item.get('question')}: {item.get('answer', '')}" for item in answer.get("answers", [])
    )
    return ToolResult(content=rendered or "(no answer)", data=answer)


async def _monitor(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    description = str(args.get("description") or args.get("command") or "monitor")
    if ctx.start_monitor is None:
        raise ProtocolError("Monitor is unavailable without a process supervisor")
    # ``pattern`` is the reference's line filter (STANCE-04): only matching
    # lines wake the model, so a chatty command can be left running without
    # spending a turn on every burst. ``pattern_is_regex`` says which reading of
    # the string was meant, since ``ERROR`` and ``error:\\s+\\w+`` are not
    # distinguishable after the fact.
    record = await ctx.start_monitor(
        session_id=ctx.session_id,
        agent_id=ctx.agent_id,
        description=description,
        command=args.get("command"),
        process_id=args.get("process_id"),
        deadline=args.get("timeout"),
        source=args.get("source", "process"),
        pattern=args.get("pattern"),
        pattern_is_regex=bool(args.get("pattern_is_regex", False)),
    )
    return ToolResult(content=f"Monitor started · task {record['id']}", data=record)


async def _task(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    if ctx.runtime is None:
        raise ProtocolError("Task needs a runtime")
    subagent = str(args.get("subagent_type") or "general-purpose")
    description = str(args.get("description") or "subagent")
    prompt = str(args.get("prompt") or "")
    background = bool(args.get("run_in_background", False))
    record = await ctx.runtime.delegation.run(
        parent_agent_id=ctx.agent_id,
        session_id=ctx.session_id,
        subagent_type=subagent,
        description=description,
        prompt=prompt,
        background=background,
        backend=str(args.get("backend") or "") or None,
    )
    return ToolResult(content=record.get("result") or record.get("status", ""), data=record)


async def _send_message(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Deliver a message to another agent in this session.

    The model names a *handle* (``@reviewer``, ``reviewer``, ``rev`` or an id);
    resolution refuses an ambiguous one instead of guessing, so a message never
    lands on the wrong agent.
    """
    from agt.agents.messaging import Messenger

    if ctx.runtime is None:
        raise ProtocolError("SendMessage needs a runtime")
    target = str(args.get("to") or args.get("target") or "").strip()
    content = str(args.get("message") or args.get("content") or "")
    if not target:
        raise ProtocolError("SendMessage needs a `to` handle")
    if not content:
        raise ProtocolError("SendMessage needs a `message`")
    result = await Messenger(ctx.runtime).send(
        sender_agent_id=ctx.agent_id,
        session_id=ctx.session_id,
        target=target,
        content=content,
        summary=str(args.get("summary") or ""),
        in_reply_to=str(args.get("in_reply_to") or ""),
        notify_when_idle=bool(args.get("notify_when_idle", False)),
    )
    if not result.get("delivered"):
        # A tool error the model can act on: list the agents and retry.
        return ToolResult(content=str(result.get("error")), is_error=True, data=result)
    return ToolResult(
        content=f"Message delivered to {result.get('to')}", data=result
    )


async def _list_agents(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Who is in this session, with the handles ``SendMessage`` accepts."""
    from agt.agents.messaging import Messenger

    if ctx.runtime is None:
        raise ProtocolError("ListAgents needs a runtime")
    _ = args
    rows = await Messenger(ctx.runtime).list_agents(ctx.session_id, me=ctx.agent_id)
    lines = []
    for row in rows:
        marker = " (you)" if row["self"] else ""
        lines.append(f"{row['handle']} — {row['status']}{marker}")
    return ToolResult(content="\n".join(lines) or "no agents", data={"agents": rows})


async def _exit_plan_mode(args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Ask the human to approve the plan; the engine applies the answer.

    The approval itself belongs to the turn engine (it changes the session's
    permission mode), so the handler only records the plan text and asks
    through ``ToolContext.approve_plan``, which the engine wires up.
    """
    plan = str(args.get("plan") or "").strip()
    if not plan:
        raise ProtocolError("ExitPlanMode needs the plan text")
    if ctx.runtime is None or ctx.approve_plan is None:
        return ToolResult(content="plan recorded", data={"plan": plan, "approved": False})
    approved = await ctx.approve_plan(plan)
    if approved:
        return ToolResult(
            content="The user approved the plan. Plan mode is off; carry it out.",
            data={"plan": plan, "approved": True},
        )
    return ToolResult(
        content=(
            "The user rejected the plan and asked for changes. Stay in plan mode, "
            "revise the plan and call ExitPlanMode again."
        ),
        data={"plan": plan, "approved": False},
    )


#: Shell commands that are safe to run while planning. Claude Code allows a
#: read-only allow-list in plan mode; anything not matching is refused.
READ_ONLY_COMMANDS = registry(
    "tools.read_only_commands",
    dict.fromkeys((
        "ls", "cat", "head", "tail", "wc", "grep", "rg", "find", "fd", "file",
        "stat", "pwd", "echo", "which", "type", "du", "df", "tree", "jq", "sort",
        "uniq", "cut", "diff", "sed -n", "git status", "git diff", "git log",
        "git show", "git branch", "git rev-parse", "git blame", "git ls-files",
        "pytest --collect-only", "python --version", "node --version",
    ), True),
    "Leading words of the shell commands that never ask; only the keys count.",
)
#: Command fragments that make a shell command unsafe even with a safe verb.
_UNSAFE_FRAGMENTS = registry(
    "tools.unsafe_fragments",
    dict.fromkeys((
        ">", ">>", "|&", "&&", "||", ";", "`", "$(",
        " rm ", " mv ", " cp ", " dd ", " tee ", " chmod ", " chown ", " mkdir ",
        " touch ", " truncate ", " install ", " ln ", " sudo ", " su ", " kill ",
        " pkill ", " shutdown ", " reboot ", " systemctl ", " service ",
        " git commit", " git push", " git checkout", " git reset", " git clean",
        " git merge", " git rebase", " git apply", " git stash", " npm install",
        " pip install", " apt", " brew",
    ), True),
    "Fragments that make any shell command unsafe; only the keys count.",
)


def is_read_only_command(command: str) -> bool:
    """Whether *command* is safe to run in plan mode.

    Deliberately conservative: one unsafe fragment, or a leading verb outside
    the allow-list, is enough to refuse. False positives only cost a prompt.
    """
    return bool(points.call(READ_ONLY, _is_read_only_command, command))


def _is_read_only_command(command: str) -> bool:
    text = " ".join(str(command or "").split())
    if not text:
        return False
    for fragment in _UNSAFE_FRAGMENTS:
        if fragment in f" {text} ":
            return False
    return any(text == allowed or text.startswith(allowed + " ") for allowed in READ_ONLY_COMMANDS)


BUILTIN_TOOLS = registry(
    "tools",
    {
        "Bash": ToolSpecEntry(
            name="Bash",
            description=(
                "Run a shell command in the session's workspace and return its output. "
                "State persists between calls (same working directory, same environment). "
                "Pass run_in_background to start a long-running command as a managed "
                "background process instead of waiting for it."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string", "description": "The command to run"},
                    "timeout": {"type": "number", "description": "Timeout in seconds (max 600)"},
                    "description": {"type": "string", "description": "A short description of the command"},
                    "run_in_background": {
                        "type": "boolean",
                        "description": (
                            "Start the command as a managed background process and return "
                            "at once with its process id"
                        ),
                    },
                },
                "required": ["command"],
            },
            category="shell",
            handler=_bash,
        ),
        "Read": ToolSpecEntry(
            name="Read",
            description="Read a file from the workspace, with line numbers.",
            input_schema={
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "offset": {"type": "integer"},
                    "limit": {"type": "integer"},
                },
                "required": ["file_path"],
            },
            category=None,
            handler=_read,
            mutating=False,
        ),
        "Write": ToolSpecEntry(
            name="Write",
            description="Write a whole file to the workspace (creates parent directories).",
            input_schema={
                "type": "object",
                "properties": {"file_path": {"type": "string"}, "content": {"type": "string"}},
                "required": ["file_path", "content"],
            },
            category="file_write",
            handler=_write,
            edits_files=True,
        ),
        "Edit": ToolSpecEntry(
            name="Edit",
            description="Replace an exact string in a file with another string.",
            input_schema={
                "type": "object",
                "properties": {
                    "file_path": {"type": "string"},
                    "old_string": {"type": "string"},
                    "new_string": {"type": "string"},
                    "replace_all": {"type": "boolean"},
                },
                "required": ["file_path", "old_string", "new_string"],
            },
            category="file_write",
            handler=_edit,
            edits_files=True,
        ),
        "Glob": ToolSpecEntry(
            name="Glob",
            description="List files whose path matches a glob pattern.",
            input_schema={
                "type": "object",
                "properties": {"pattern": {"type": "string"}, "path": {"type": "string"}},
                "required": ["pattern"],
            },
            category=None,
            handler=_glob,
            mutating=False,
        ),
        "Grep": ToolSpecEntry(
            name="Grep",
            description="Search the workspace for a regular expression and return matching lines.",
            input_schema={
                "type": "object",
                "properties": {
                    "pattern": {"type": "string"},
                    "path": {"type": "string"},
                    "head_limit": {"type": "integer"},
                },
                "required": ["pattern"],
            },
            category=None,
            handler=_grep,
            mutating=False,
        ),
        "TodoWrite": ToolSpecEntry(
            name="TodoWrite",
            description="Replace the session's todo checklist with the given items.",
            input_schema={
                "type": "object",
                "properties": {
                    "todos": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "subject": {"type": "string"},
                                "activeForm": {"type": "string"},
                                "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
                            },
                            "required": ["subject", "status"],
                        },
                    }
                },
                "required": ["todos"],
            },
            category=None,
            handler=_todo_write,
            mutating=False,
        ),
        "AskUserQuestion": ToolSpecEntry(
            name="AskUserQuestion",
            description="Ask the user one or more questions and wait for the answer.",
            input_schema={
                "type": "object",
                "properties": {
                    "questions": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "header": {"type": "string"},
                                "question": {"type": "string"},
                                "options": {
                                    "type": "array",
                                    "items": {
                                        "type": "object",
                                        "properties": {
                                            "label": {"type": "string"},
                                            "description": {"type": "string"},
                                        },
                                        "required": ["label"],
                                    },
                                },
                                "multiSelect": {"type": "boolean"},
                            },
                            "required": ["question", "options"],
                        },
                    }
                },
                "required": ["questions"],
            },
            category=None,
            handler=_ask_user_question,
            mutating=False,
        ),
        "Monitor": ToolSpecEntry(
            name="Monitor",
            description=(
                "Watch a background process: each batch of new stdout lines wakes you with a turn. "
                "Returns immediately."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "command": {"type": "string"},
                    "process_id": {"type": "string"},
                    "description": {"type": "string"},
                    "timeout": {"type": "number"},
                    "source": {"type": "string", "enum": ["process", "websocket"]},
                },
            },
            category="shell",
            handler=_monitor,
            mutating=False,
        ),
        "Task": ToolSpecEntry(
            name="Task",
            description=(
                "Delegate a self-contained task to a subagent and return its result. "
                "Set backend to \"wasmer\" to run the subagent inside a Wasmer sandbox."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "subagent_type": {
                        "type": "string",
                        "description": (
                            "The name of an agent definition of the project or the user; "
                            "general-purpose, the default, has your own tools"
                        ),
                    },
                    "description": {"type": "string"},
                    "prompt": {"type": "string"},
                    "run_in_background": {"type": "boolean"},
                    "backend": {
                        "type": "string",
                        "enum": ["asyncio", "thread", "wasmer"],
                        "description": "Run the subagent on this backend; wasmer sandboxes it.",
                    },
                },
                "required": ["description", "prompt"],
            },
            category="agent_spawn",
            handler=_task,
            mutating=False,
        ),
        "SendMessage": ToolSpecEntry(
            name="SendMessage",
            description=(
                "Send a message to another agent in this session (a teammate or a "
                "subagent). Use `ListAgents` to see who can be addressed. The "
                "target may be a name or a unique prefix of one."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "to": {"type": "string", "description": "An agent name or @handle"},
                    "message": {"type": "string"},
                    "summary": {"type": "string", "description": "A short label"},
                    "in_reply_to": {"type": "string", "description": "The message id being answered"},
                    "notify_when_idle": {
                        "type": "boolean",
                        "description": "Ask to be told when the target has nothing left to do",
                    },
                },
                "required": ["to", "message"],
            },
            category="agent_message",
            handler=_send_message,
            # Sending is not mutating: it changes no file and asks no permission.
            mutating=False,
        ),
        "ListAgents": ToolSpecEntry(
            name="ListAgents",
            description="List the agents in this session and the handles they answer to.",
            input_schema={"type": "object", "properties": {}},
            category=None,
            handler=_list_agents,
            mutating=False,
        ),
        "ExitPlanMode": ToolSpecEntry(
            name="ExitPlanMode",
            description=(
                "Present the plan you have written and ask the user to approve it. "
                "Call this once the plan is ready; the user's decision decides whether "
                "the session leaves plan mode."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "plan": {"type": "string", "description": "The plan, in full, as markdown"},
                },
                "required": ["plan"],
            },
            # Read-only: asking the human to approve a plan changes no files.
            category=None,
            handler=_exit_plan_mode,
            mutating=False,
        ),
    },
    "The tools a model can call: name -> ToolSpecEntry.",
)


class _Categories(Mapping[str, str | None]):
    """``tool -> permission category``, always read from the tools in effect."""

    def __getitem__(self, name: str) -> str | None:
        return _effective(name, BUILTIN_TOOLS[name]).category

    def __iter__(self) -> Iterator[str]:
        return iter(BUILTIN_TOOLS)

    def __len__(self) -> int:
        return len(BUILTIN_TOOLS)



def _path_subject(args: dict[str, Any]) -> str:
    return str(args.get("file_path") or args.get("path") or args.get("pattern") or "").strip()


SUBJECTS = registry(
    "tools.subjects",
    {"Bash": lambda args: str(args.get("command", "")).strip()},
    "What a grant's pattern is matched against: tool -> (args) -> str. Other tools use their path.",
)


def subject_for(tool_name: str, args: dict[str, Any]) -> str:
    """The text of a call that a "don't ask again" rule matches."""
    return SUBJECTS.get(tool_name, _path_subject)(args)


#: Kept for callers that only need the permission mapping.
TOOL_CATEGORIES: Mapping[str, str | None] = _Categories()


def _effective(name: str, entry: ToolSpecEntry) -> ToolSpecEntry:
    """*entry* as everything downstream sees it: offered, authorised and run."""
    if entry.name != name:
        # The model calls a tool by its key in the table, whatever the entry says.
        entry = replace(entry, name=name)
    return points.apply(SPEC, entry, name=name)


class NoSuchToolError(ProtocolError):
    """The model called a tool that it does not have."""


def get_tool(name: str) -> ToolSpecEntry:
    return points.call(RESOLVE, _get_tool, name)


def _get_tool(name: str) -> ToolSpecEntry:
    try:
        return _effective(name, BUILTIN_TOOLS[name])
    except KeyError:
        raise NoSuchToolError(f"unknown tool {name!r}") from None


def tool_specs(names: list[str] | None = None) -> list[ToolSpecEntry]:
    """The tools to offer the model, in a stable order."""
    wanted = list(BUILTIN_TOOLS) if names is None else names
    return [_effective(name, BUILTIN_TOOLS[name]) for name in wanted if name in BUILTIN_TOOLS]


async def run_tool(tool: ToolSpecEntry, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    """Run one call that the engine has already authorised."""
    result = await points.call(EXECUTE, _run_handler, tool, args, ctx)
    return await points.apply_async(RESULT, result, tool=tool, args=args, ctx=ctx)


async def _run_handler(tool: ToolSpecEntry, args: dict[str, Any], ctx: ToolContext) -> ToolResult:
    return await tool.handler(args, ctx)
