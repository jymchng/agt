"""Workspace management: registration, worktrees, inspection and integration."""

from __future__ import annotations

import logging
from pathlib import Path

from agt.events.models import WORKSPACE_UPDATED
from agt.exceptions import NotFoundError, WorkspaceError
from agt.persistence.repositories.workspaces import WorkspaceRepository
from agt.utils import iso_now, new_id
from agt.workspaces.git import GitAdapter
from agt.workspaces.worktrees import WorktreeManager

logger = logging.getLogger(__name__)


class WorkspaceManager:
    """Registers project workspaces and manages per-agent isolated worktrees."""

    def __init__(self, repo: WorkspaceRepository, settings, emitter=None) -> None:
        self.repo = repo
        self.settings = settings
        self.git = GitAdapter(timeout=settings.git_timeout)
        self.worktrees = WorktreeManager(repo, self.git, emitter)
        self.emitter = emitter

    # ------------------------------------------------------------- registry
    async def register(self, path: str | Path, name: str | None = None) -> dict:
        """Register a project directory as a workspace (path-safety validated)."""
        resolved = Path(path).expanduser().resolve()
        if not resolved.is_dir():
            raise WorkspaceError(f"workspace path {path!r} does not exist or is not a directory")
        existing = await self.repo.get_by_path(str(resolved))
        if existing is not None:
            return existing
        workspace_id = new_id("ws")
        row = await self.repo.insert(
            workspace_id=workspace_id, path=str(resolved), name=name or resolved.name
        )
        if self.emitter is not None:
            await self.emitter(WORKSPACE_UPDATED, workspace_id=workspace_id, path=str(resolved))
        logger.info("workspace registered: %s -> %s", resolved, workspace_id)
        return row

    async def get(self, workspace_id: str) -> dict:
        row = await self.repo.get(workspace_id)
        if row is None:
            raise NotFoundError(f"workspace {workspace_id!r} not found")
        return row

    async def list(self) -> list[dict]:
        return await self.repo.list_all()

    async def workspace_path(self, workspace_id: str) -> str:
        return (await self.get(workspace_id))["path"]

    # ------------------------------------------------------------- worktrees
    async def ensure_agent_worktree(self, agent_row: dict) -> dict | None:
        """Provision an isolated worktree for an agent when configured."""
        if not self.settings.default_isolated_worktrees:
            return None
        session_id = agent_row["session_id"]
        workspace = await self._workspace_for_session(session_id)
        if workspace is None:
            return None
        return await self.worktrees.create_for_agent(
            workspace["path"], workspace["id"], agent_row
        )

    async def release_agent_worktree(self, agent_id: str, *, cleanup_git: bool = True) -> dict | None:
        if self.settings.cleanup_completed_worktrees:
            return await self.worktrees.remove_for_agent(agent_id, cleanup_git=cleanup_git)
        return await self.worktrees.remove_for_agent(agent_id, cleanup_git=False) if cleanup_git else None

    async def _workspace_for_session(self, session_id: str) -> dict | None:
        # Sessions store workspace_id; resolve via a callback injected by runtime
        # to avoid a circular dependency on SessionManager.
        resolver = getattr(self, "session_workspace_resolver", None)
        if resolver is None:
            return None
        workspace_id = await resolver(session_id)
        if not workspace_id:
            return None
        return await self.repo.get(workspace_id)

    async def worktree_by_id(self, worktree_id: str) -> dict | None:
        return await self.repo.get_worktree(worktree_id)

    async def worktree_for_agent(self, agent_id: str) -> dict | None:
        return await self.repo.worktree_for_agent(agent_id)

    async def list_worktrees(self, workspace_id: str) -> list[dict]:
        return await self.repo.list_worktrees(workspace_id)

    # ------------------------------------------------------------- inspection
    async def status(self, path: str | Path) -> dict:
        return await self.git.status(path)

    async def changed_files(self, path: str | Path) -> list[str]:
        return await self.git.changed_files(path)

    async def diff(self, path: str | Path, *, staged: bool = False) -> str:
        return await self.git.diff(path, staged=staged)

    async def commit_history(self, path: str | Path, limit: int = 20) -> list[dict]:
        return await self.git.log(path, limit=limit)

    # ------------------------------------------------------------- integration
    async def commit_worktree(self, worktree_path: str | Path, message: str, author: str | None = None) -> dict:
        """Commit all changes in a worktree (associated with its workspace)."""
        worktree = await self.repo.get_worktree_by_path(str(Path(worktree_path).resolve()))
        if worktree is None:
            raise WorkspaceError(f"path {worktree_path!r} is not a tracked worktree")
        await self.git.commit_all(worktree_path, message, author)
        branch = await self.git.current_branch(worktree_path)
        if self.emitter is not None:
            await self.emitter(
                WORKSPACE_UPDATED, worktree_id=worktree["id"], committed=True, branch=branch
            )
        return {"worktree_id": worktree["id"], "branch": branch, "committed": True}

    async def merge_worktree_branch(self, worktree_id: str) -> dict:
        """Merge an agent's branch back into the workspace default branch."""
        worktree = await self.repo.get_worktree(worktree_id)
        if worktree is None:
            raise NotFoundError(f"worktree {worktree_id!r} not found")
        workspace = await self.repo.get(worktree["workspace_id"])
        branch = worktree.get("branch")
        if not branch:
            raise WorkspaceError("worktree has no branch recorded")
        result = await self.git.merge_branch(workspace["path"], branch)
        if result["merged"] and self.emitter is not None:
            await self.emitter(
                WORKSPACE_UPDATED, workspace_id=workspace["id"], merged_branch=branch
            )
        return result

    async def cleanup_worktree(self, worktree_id: str) -> dict:
        worktree = await self.repo.get_worktree(worktree_id)
        if worktree is None:
            raise NotFoundError(f"worktree {worktree_id!r} not found")
        return (await self.worktrees.remove_for_agent(worktree["agent_id"] or "", cleanup_git=True)) or {}

    async def register_workspace_for_session(self, session_id: str, path: str) -> dict:
        """Helper used by session creation flow to register + link a workspace."""
        workspace = await self.register(path)
        _ = session_id
        return workspace


_ = iso_now  # referenced for exports
