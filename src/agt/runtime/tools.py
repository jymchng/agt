"""Structured tool execution with permission enforcement (PRD section 13).

The runtime executes agent tools; tool execution events stream through the
runtime event system so the TUI renders structured activity instead of raw
process output.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agt.agents.tool_limits import may_use, why_not
from agt.events.models import (
    TOOL_COMPLETED,
    TOOL_FAILED,
    TOOL_OUTPUT,
    TOOL_STARTED,
)
from agt.exceptions import (
    NotFoundError,
    PathSafetyError,
    PermissionDeniedError,
    ProtocolError,
)
from agt.permissions.manager import PermissionManager
from agt.plugins import points, registry
from agt.seams import table_limit
from agt.turns.tools import SHELL_SPAWN
from agt.utils import truncate

logger = logging.getLogger(__name__)

Emitter = Callable[..., Awaitable[None]]

MAX_TOOL_OUTPUT = 64 * 1024
MAX_TOOL_TIMEOUT = 120.0


@dataclass(frozen=True)
class RuntimeTool:
    """One tool an agent process can ask the daemon to run."""

    #: Permission category (None = implicitly allowed, read-only).
    category: str | None
    handler: Callable[[ToolExecutor, dict, str | None], Awaitable[dict]]
    #: The model's tool that does the same. An agent whose definition does not
    #: give it that one does not have this one either (None = this tool's own name).
    model_tool: str | None = None


async def _no_network(executor: ToolExecutor, args: dict, sandbox_root: str | None) -> dict:
    raise ProtocolError("network_fetch is not available in this release")


RUNTIME_TOOLS = registry(
    "runtime.tools",
    {
        "exec": RuntimeTool("shell", lambda ex, args, root: ex._exec(args, root), "Bash"),
        "read_file": RuntimeTool(None, lambda ex, args, root: ex._read_file(args, root), "Read"),
        "list_files": RuntimeTool(None, lambda ex, args, root: ex._list_files(args, root), "Glob"),
        "write_file": RuntimeTool("file_write", lambda ex, args, root: ex._write_file(args, root), "Write"),
        # Of the model's tools only a shell deletes.
        "delete_file": RuntimeTool("file_delete", lambda ex, args, root: ex._delete_file(args, root), "Bash"),
        "network_fetch": RuntimeTool("network", _no_network, "WebFetch"),
    },
    "The tools an agent process runs through the daemon: name -> RuntimeTool.",
)

LIMITS = registry(
    "runtime.tools.limits",
    {
        "output_chars": MAX_TOOL_OUTPUT,
        "timeout_max": MAX_TOOL_TIMEOUT,
        "stdout_chars": 8000,
        "stderr_chars": 4000,
        "list_entries": 500,
    },
    "Sizes and timeouts of the agent-process tools, read on every call.",
)

ARGS = points.declare(
    "runtime.tool.args",
    "filter",
    "The arguments of an agent process's tool call, before the permission gate (context: tool, agent).",
)
EXECUTE = points.declare(
    "runtime.tool.execute", "around", "(tool, args, sandbox_root) -> dict: run one authorised call."
)
RESULT = points.declare(
    "runtime.tool.result", "filter", "The result dict of an agent process's call (context: tool, args)."
)


def _limit(name: str, default: Any) -> Any:
    return table_limit(LIMITS, name, default)


class _Categories(Mapping[str, str | None]):
    """``tool -> permission category``, always read from the tools in effect."""

    def __getitem__(self, name: str) -> str | None:
        return RUNTIME_TOOLS[name].category

    def __iter__(self) -> Iterator[str]:
        return iter(RUNTIME_TOOLS)

    def __len__(self) -> int:
        return len(RUNTIME_TOOLS)


TOOL_CATEGORIES: Mapping[str, str | None] = _Categories()


class ToolExecutor:
    """Executes agent tool calls with permission gating and event streaming."""

    def __init__(
        self,
        permissions: PermissionManager,
        emitter: Emitter,
        *,
        worktree_validator: Callable[[str, str], Path] | None = None,
        default_timeout: float = 30.0,
    ) -> None:
        self.permissions = permissions
        self.emitter = emitter
        self._validator = worktree_validator
        self.default_timeout = default_timeout
        self.active: dict[str, dict] = {}

    async def execute(
        self,
        *,
        agent_row: dict,
        tool: str,
        args: dict,
        sandbox_root: str | None = None,
        still_wanted: Callable[[], bool] = lambda: True,
        on_requested: Callable[[str], Awaitable[None]] | None = None,
    ) -> dict:
        """Run one tool call; returns a structured result payload.

        *still_wanted* is asked once the call is allowed: the answer may come
        long after the agent that asked has gone. *on_requested* gets the id of
        the permission request that the call waits for.
        """
        if tool not in TOOL_CATEGORIES:
            raise ProtocolError(f"unknown tool {tool!r}")
        wanted = RUNTIME_TOOLS[tool].model_tool or tool
        if not may_use(agent_row, wanted):
            raise PermissionDeniedError(f"this agent does not have the tool {tool!r}: {why_not(agent_row, wanted)}")
        # Where the call is confined now: a link put there while the user
        # thinks about the request must not move what they approve.
        place = Path(sandbox_root).resolve() if sandbox_root else None
        # Before the permission gate, so what is approved is what runs.
        args = await points.apply_async(ARGS, args, tool=tool, agent=agent_row)
        execution_id = f"tool_{time.time_ns()}"
        session_id = agent_row["session_id"]
        agent_id = agent_row["id"]
        self.active[execution_id] = {"tool": tool, "agent_id": agent_id}
        started = time.monotonic()
        await self.emitter(
            TOOL_STARTED,
            session_id=session_id,
            agent_id=agent_id,
            execution_id=execution_id,
            tool=tool,
            args=args,
        )
        try:
            category = TOOL_CATEGORIES[tool]
            if category is not None:
                decision = await self.permissions.request(
                    agent_id=agent_id,
                    session_id=session_id,
                    category=category,
                    operation=tool,
                    args=args,
                    reason=f"tool execution requested by agent {agent_id}"
                    # The agent chose it, and "rm -r build" means something else there.
                    + (f" in {sandbox_root}" if sandbox_root != agent_row.get("workspace_path") else ""),
                    on_requested=on_requested,
                )
                if decision.get("status") not in {"approved", "auto_approved"}:
                    note = decision.get("note")
                    raise PermissionDeniedError(f"Not run · rejected{': ' + str(note) if note else ''}")
            if not still_wanted():
                raise PermissionDeniedError("Not run · the agent that asked has gone")
            if sandbox_root and Path(sandbox_root).resolve() != place:
                raise PathSafetyError(f"{sandbox_root!r} no longer leads to where it did when this was asked")
            result = await points.call(EXECUTE, self._run, tool, args, sandbox_root)
            result = await points.apply_async(RESULT, result, tool=tool, args=args)
            duration_ms = int((time.monotonic() - started) * 1000)
            await self.emitter(
                TOOL_COMPLETED,
                session_id=session_id,
                agent_id=agent_id,
                execution_id=execution_id,
                tool=tool,
                duration_ms=duration_ms,
            )
            return {"execution_id": execution_id, "duration_ms": duration_ms, **result}
        except PermissionDeniedError as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            await self.emitter(
                TOOL_FAILED,
                session_id=session_id,
                agent_id=agent_id,
                execution_id=execution_id,
                tool=tool,
                error=str(exc),
                duration_ms=duration_ms,
            )
            raise
        except Exception as exc:
            duration_ms = int((time.monotonic() - started) * 1000)
            await self.emitter(
                TOOL_FAILED,
                session_id=session_id,
                agent_id=agent_id,
                execution_id=execution_id,
                tool=tool,
                error=str(exc),
                duration_ms=duration_ms,
            )
            raise
        finally:
            self.active.pop(execution_id, None)

    async def _run(self, tool: str, args: dict, sandbox_root: str | None) -> dict:
        entry = RUNTIME_TOOLS.get(tool)
        if entry is None:
            raise ProtocolError(f"unknown tool {tool!r}")
        return await entry.handler(self, args, sandbox_root)

    # ------------------------------------------------------------ helpers
    def _resolve(self, path_value: str, sandbox_root: str | None) -> Path:
        if not sandbox_root:
            raise PathSafetyError("tool requires a sandboxed workspace root")
        if self._validator is None:
            raise PathSafetyError("no path validator configured")
        return self._validator(sandbox_root, path_value)

    async def _exec(self, args: dict, sandbox_root: str | None) -> dict:
        argv = args.get("argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise ProtocolError("exec requires a non-empty list of argv strings (shell strings are rejected)")
        timeout = min(float(args.get("timeout", self.default_timeout)), _limit("timeout_max", MAX_TOOL_TIMEOUT))
        cwd = sandbox_root
        from agt.processes.backend import spawn

        process = await points.call(SHELL_SPAWN, spawn, list(argv), cwd=cwd, new_session=False)
        assert process.stdout is not None and process.stderr is not None
        try:
            _returncode, out_bytes, err_bytes = await asyncio.wait_for(
                asyncio.gather(
                    process.wait(),
                    process.stdout.read(),
                    process.stderr.read(),
                ),
                timeout=timeout,
            )
        except TimeoutError:
            process.kill()
            await process.wait()
            raise TimeoutError(f"exec timed out after {timeout}s") from None
        out = out_bytes.decode(errors="replace")
        err = err_bytes.decode(errors="replace")
        max_output = _limit("output_chars", MAX_TOOL_OUTPUT)
        if len(out) > max_output:
            await self.emitter(
                TOOL_OUTPUT,
                execution_id=None,
                output=truncate(out, 2000),
                truncated=True,
            )
            out = out[:max_output]
        return {
            "exit_code": process.returncode,
            "stdout": truncate(out, _limit("stdout_chars", 8000)),
            "stderr": truncate(err, _limit("stderr_chars", 4000)),
        }

    async def _read_file(self, args: dict, sandbox_root: str | None) -> dict:
        path = self._resolve(str(args.get("path", "")), sandbox_root)
        if not path.is_file():
            raise NotFoundError(f"file {args.get('path')!r} not found")
        content = path.read_text(errors="replace")
        return {"path": str(path), "content": truncate(content, _limit("output_chars", MAX_TOOL_OUTPUT))}

    async def _list_files(self, args: dict, sandbox_root: str | None) -> dict:
        path = self._resolve(str(args.get("path", ".")), sandbox_root)
        if not path.is_dir():
            raise NotFoundError(f"directory {args.get('path')!r} not found")
        entries = []
        for child in sorted(path.iterdir())[: _limit("list_entries", 500)]:
            entries.append({"name": child.name, "type": "dir" if child.is_dir() else "file"})
        return {"path": str(path), "entries": entries}

    async def _write_file(self, args: dict, sandbox_root: str | None) -> dict:
        path = self._resolve(str(args.get("path", "")), sandbox_root)
        content = args.get("content", "")
        if not isinstance(content, str):
            raise ProtocolError("write_file content must be a string")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return {"path": str(path), "bytes_written": len(content.encode())}

    async def _delete_file(self, args: dict, sandbox_root: str | None) -> dict:
        path = self._resolve(str(args.get("path", "")), sandbox_root)
        if not path.exists():
            raise NotFoundError(f"file {args.get('path')!r} not found")
        path.unlink()
        return {"path": str(path), "deleted": True}
