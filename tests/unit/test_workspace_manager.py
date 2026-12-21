"""WorkspaceManager guards against rows that reference a vanished workspace."""

from __future__ import annotations

from typing import cast

import pytest

from agt.exceptions import NotFoundError
from agt.persistence.repositories.workspaces import WorkspaceRepository
from agt.workspaces.manager import WorkspaceManager


class _FakeRepo:
    def __init__(self, worktree: dict | None, workspace: dict | None) -> None:
        self._worktree = worktree
        self._workspace = workspace

    async def get_worktree(self, worktree_id: str) -> dict | None:
        _ = worktree_id
        return self._worktree

    async def get(self, workspace_id: str) -> dict | None:
        _ = workspace_id
        return self._workspace


class _FakeSettings:
    git_timeout = 5.0


async def test_merging_a_worktree_whose_workspace_is_gone_is_not_found() -> None:
    """A stale worktree row names a workspace id that may no longer exist.

    Subscripting the missing row would be a ``TypeError`` in the daemon; the
    caller gets a ``NotFoundError`` naming the workspace instead.
    """
    repo = _FakeRepo(
        {"id": "wt_1", "workspace_id": "ws_gone", "branch": "agt/feature"}, None
    )
    manager = WorkspaceManager(cast(WorkspaceRepository, repo), _FakeSettings())
    with pytest.raises(NotFoundError, match="ws_gone"):
        await manager.merge_worktree_branch("wt_1")
