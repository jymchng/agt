"""Tool executor tests: permission gating, sandboxing, streaming events."""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from agt.events.bus import EventBus
from agt.events.dispatcher import EventDispatcher
from agt.events.store import EventStore
from agt.exceptions import PermissionDeniedError, ProtocolError
from agt.permissions.manager import PermissionManager
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.persistence.repositories.events import EventRepository
from agt.persistence.repositories.permissions import PermissionRepository
from agt.runtime.tools import TOOL_CATEGORIES, ToolExecutor


def make_executor(db: Database, overrides: dict | None = None) -> ToolExecutor:
    store = EventStore(EventRepository(db))
    dispatcher = EventDispatcher(store, EventBus())
    permissions = PermissionManager(
        PermissionRepository(db), dispatcher.emit, policy_overrides=overrides
    )
    executor = ToolExecutor(
        permissions, dispatcher.emit, worktree_validator=_validate
    )
    executor.store = store  # exposed for event assertions
    return executor


def _validate(sandbox_root: str, candidate: str) -> Path:
    from agt.workspaces.worktrees import WorktreeManager

    return WorktreeManager.validate_within_workspace(sandbox_root, candidate)


def agent_row() -> dict:
    return {"id": "agent_tool", "session_id": "s_tool"}


@pytest.fixture()
async def db(tmp_path) -> Database:
    database = Database(tmp_path / "tools.db")
    await database.connect()
    await Migrator(database).migrate()
    yield database
    await database.close()


def sandbox(tmp_path: Path) -> str:
    root = tmp_path / "sandbox"
    root.mkdir()
    (root / "hello.txt").write_text("hello world")
    (root / "sub").mkdir()
    (root / "sub" / "nested.txt").write_text("nested")
    return str(root)


def validator(sandbox_root: str, candidate: str) -> Path:
    from agt.workspaces.worktrees import WorktreeManager

    return WorktreeManager.validate_within_workspace(sandbox_root, candidate)


async def test_tool_categories_mapping():
    assert TOOL_CATEGORIES["exec"] == "shell"
    assert TOOL_CATEGORIES["read_file"] is None
    assert TOOL_CATEGORIES["write_file"] == "file_write"
    assert TOOL_CATEGORIES["delete_file"] == "file_delete"
    assert TOOL_CATEGORIES["network_fetch"] == "network"


async def test_unknown_tool_rejected(db, tmp_path):
    executor = make_executor(db)
    with pytest.raises(ProtocolError):
        await executor.execute(
            agent_row=agent_row(), tool="nope", args={}, sandbox_root=sandbox(tmp_path)
        )


async def test_read_file_within_sandbox(db, tmp_path):
    executor = make_executor(db)
    root = sandbox(tmp_path)
    result = await executor.execute(
        agent_row=agent_row(),
        tool="read_file",
        args={"path": "hello.txt"},
        sandbox_root=root,
    )
    assert "hello world" in result["content"]


async def test_read_file_rejects_traversal(db, tmp_path):
    executor = make_executor(db)
    from agt.exceptions import PathSafetyError

    with pytest.raises(PathSafetyError):
        await executor.execute(
            agent_row=agent_row(), tool="read_file", args={"path": "../escape.txt"},
            sandbox_root=sandbox(tmp_path),
        )


async def test_list_files(db, tmp_path):
    executor = make_executor(db)
    result = await executor.execute(
        agent_row=agent_row(), tool="list_files", args={"path": "."}, sandbox_root=sandbox(tmp_path)
    )
    names = [entry["name"] for entry in result["entries"]]
    assert "hello.txt" in names and "sub" in names


async def test_write_file_and_read_back(db, tmp_path):
    executor = make_executor(db, overrides={"file_write": "allow"})
    root = sandbox(tmp_path)
    result = await executor.execute(
        agent_row=agent_row(), tool="write_file",
        args={"path": "out/new.txt", "content": "written"},
        sandbox_root=root,
    )
    assert result["bytes_written"] == 7
    assert (Path(root) / "out" / "new.txt").read_text() == "written"


async def test_write_file_requires_permission(db, tmp_path):
    executor = make_executor(db, overrides={"file_write": "deny"})
    with pytest.raises(PermissionDeniedError):
        await executor.execute(
            agent_row=agent_row(), tool="write_file",
            args={"path": "x.txt", "content": "y"},
            sandbox_root=sandbox(tmp_path),
        )


async def test_a_call_the_user_rejects_does_not_run(db, tmp_path):
    """The rejection came back as a record that nothing read, and the tool ran."""
    executor = make_executor(db)
    root = sandbox(tmp_path)
    task = asyncio.create_task(
        executor.execute(
            agent_row=agent_row(), tool="write_file",
            args={"path": "x.txt", "content": "y"},
            sandbox_root=root,
        )
    )
    async with asyncio.timeout(30):
        while not (pending := await executor.permissions.list_pending()):
            await asyncio.sleep(0.01)
    await executor.permissions.respond(pending[0]["id"], False, note="use y.txt")
    with pytest.raises(PermissionDeniedError, match=r"use y\.txt"):
        await task
    assert not (Path(root) / "x.txt").exists()


async def test_exec_runs_argv_without_shell(db, tmp_path):
    executor = make_executor(db, overrides={"shell": "allow"})
    result = await executor.execute(
        agent_row=agent_row(), tool="exec",
        args={"argv": ["/bin/echo", "argv-safe"]},
        sandbox_root=sandbox(tmp_path),
    )
    assert result["exit_code"] == 0
    assert "argv-safe" in result["stdout"]


async def test_exec_rejects_shell_strings(db, tmp_path):
    executor = make_executor(db, overrides={"shell": "allow"})
    with pytest.raises(ProtocolError):
        await executor.execute(
            agent_row=agent_row(), tool="exec",
            args={"argv": "echo hello > file"},
            sandbox_root=sandbox(tmp_path),
        )


async def test_exec_captures_stderr_and_exit_code(db, tmp_path):
    executor = make_executor(db, overrides={"shell": "allow"})
    result = await executor.execute(
        agent_row=agent_row(), tool="exec",
        args={"argv": ["/bin/sh", "-c", "echo out; echo err >&2; exit 7"]},
        sandbox_root=sandbox(tmp_path),
    )
    assert result["exit_code"] == 7
    assert "out" in result["stdout"]
    assert "err" in result["stderr"]


async def test_exec_timeout_kills_process(db, tmp_path):
    executor = make_executor(db, overrides={"shell": "allow"})
    with pytest.raises(TimeoutError):
        await executor.execute(
            agent_row=agent_row(), tool="exec",
            args={"argv": ["/bin/sleep", "5"], "timeout": 0.2},
            sandbox_root=sandbox(tmp_path),
        )


async def test_delete_file(db, tmp_path):
    executor = make_executor(db, overrides={"file_delete": "allow"})
    root = sandbox(tmp_path)
    result = await executor.execute(
        agent_row=agent_row(), tool="delete_file",
        args={"path": "hello.txt"}, sandbox_root=root,
    )
    assert result["deleted"] is True
    assert not (Path(root) / "hello.txt").exists()


async def test_delete_missing_file_raises(db, tmp_path):
    executor = make_executor(db, overrides={"file_delete": "allow"})
    from agt.exceptions import NotFoundError

    with pytest.raises(NotFoundError):
        await executor.execute(
            agent_row=agent_row(), tool="delete_file",
            args={"path": "missing.txt"}, sandbox_root=sandbox(tmp_path),
        )


async def test_missing_sandbox_rejected(db):
    executor = make_executor(db)
    from agt.exceptions import PathSafetyError

    with pytest.raises(PathSafetyError):
        await executor.execute(
            agent_row=agent_row(), tool="read_file", args={"path": "x"}, sandbox_root=None
        )


async def test_ask_policy_parks_tool_until_approval(db, tmp_path):
    executor = make_executor(db, overrides={"shell": "ask"})
    task = asyncio.create_task(
        executor.execute(
            agent_row=agent_row(), tool="exec",
            args={"argv": ["/bin/echo", "asked"]},
            sandbox_root=sandbox(tmp_path),
        )
    )
    await asyncio.sleep(0.1)
    # Approve via the same permission manager the executor uses.
    pending = await executor.permissions.list_pending()
    assert len(pending) == 1
    await executor.permissions.respond(pending[0]["id"], True)
    result = await asyncio.wait_for(task, timeout=5)
    assert result["exit_code"] == 0


async def test_tool_events_streamed(db, tmp_path):
    executor = make_executor(db, overrides={"shell": "allow"})
    await executor.execute(
        agent_row=agent_row(), tool="exec",
        args={"argv": ["/bin/true"]}, sandbox_root=sandbox(tmp_path),
    )
    events = await executor.store.query(event_type="tool.execution.completed", limit=5)
    assert len(events) >= 1
