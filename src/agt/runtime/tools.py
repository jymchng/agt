"""Structured tool execution with permission enforcement (PRD section 13).

The runtime executes agent tools; tool execution events stream through the
runtime event system so the TUI renders structured activity instead of raw
process output.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from pathlib import Path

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
from agt.utils import truncate

logger = logging.getLogger(__name__)

Emitter = Callable[..., Awaitable[None]]

MAX_TOOL_OUTPUT = 64 * 1024
MAX_TOOL_TIMEOUT = 120.0

# tool -> permission category (None = implicitly allowed, read-only)
TOOL_CATEGORIES = {
    "exec": "shell",
    "read_file": None,
    "list_files": None,
    "write_file": "file_write",
    "delete_file": "file_delete",
    "network_fetch": "network",
}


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
    ) -> dict:
        """Run one tool call; returns a structured result payload."""
        if tool not in TOOL_CATEGORIES:
            raise ProtocolError(f"unknown tool {tool!r}")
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
                await self.permissions.request(
                    agent_id=agent_id,
                    session_id=session_id,
                    category=category,
                    operation=tool,
                    args=args,
                    reason=f"tool execution requested by agent {agent_id}",
                )
            result = await self._run(tool, args, sandbox_root)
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
        if tool == "exec":
            return await self._exec(args, sandbox_root)
        if tool == "read_file":
            return await self._read_file(args, sandbox_root)
        if tool == "list_files":
            return await self._list_files(args, sandbox_root)
        if tool == "write_file":
            return await self._write_file(args, sandbox_root)
        if tool == "delete_file":
            return await self._delete_file(args, sandbox_root)
        if tool == "network_fetch":
            raise ProtocolError("network_fetch is not available in this release")
        raise ProtocolError(f"unknown tool {tool!r}")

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
        timeout = min(float(args.get("timeout", self.default_timeout)), MAX_TOOL_TIMEOUT)
        cwd = sandbox_root
        from agt.processes.backend import spawn

        process = await spawn(list(argv), cwd=cwd, new_session=False)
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
        if len(out) > MAX_TOOL_OUTPUT:
            await self.emitter(
                TOOL_OUTPUT,
                execution_id=None,
                output=truncate(out, 2000),
                truncated=True,
            )
            out = out[:MAX_TOOL_OUTPUT]
        return {
            "exit_code": process.returncode,
            "stdout": truncate(out, 8000),
            "stderr": truncate(err, 4000),
        }

    async def _read_file(self, args: dict, sandbox_root: str | None) -> dict:
        path = self._resolve(str(args.get("path", "")), sandbox_root)
        if not path.is_file():
            raise NotFoundError(f"file {args.get('path')!r} not found")
        content = path.read_text(errors="replace")
        return {"path": str(path), "content": truncate(content, MAX_TOOL_OUTPUT)}

    async def _list_files(self, args: dict, sandbox_root: str | None) -> dict:
        path = self._resolve(str(args.get("path", ".")), sandbox_root)
        if not path.is_dir():
            raise NotFoundError(f"directory {args.get('path')!r} not found")
        entries = []
        for child in sorted(path.iterdir())[:500]:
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
