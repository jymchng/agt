"""Git worktree management with central ownership tracking (PRD 11.2)."""

from __future__ import annotations

import logging
import re
from pathlib import Path

from agt.events.models import WORKTREE_CREATED, WORKTREE_REMOVED
from agt.exceptions import PathSafetyError, WorkspaceError
from agt.instructions.external import confine
from agt.persistence.repositories.workspaces import WorkspaceRepository
from agt.seams import operation
from agt.utils import iso_now, new_id
from agt.workspaces.git import GitAdapter

logger = logging.getLogger(__name__)

WORKTREE_DIRNAME = ".agt-worktrees"
_SAFE_NAME = re.compile(r"[^a-zA-Z0-9_-]+")


def sanitize(name: str) -> str:
    return _SAFE_NAME.sub("-", name).strip("-")[:40] or "agent"


class WorktreeManager:
    """Creates and cleans up isolated worktrees for concurrent agents."""

    def __init__(
        self,
        repo: WorkspaceRepository,
        git: GitAdapter,
        emitter=None,
    ) -> None:
        self.repo = repo
        self.git = git
        self.emitter = emitter

    @operation(
        "worktree.path", "Where an agent worktree goes: (manager, workspace_path, agent_name, agent_id) -> Path."
    )
    def worktree_path(self, workspace_path: str | Path, agent_name: str, agent_id: str) -> Path:
        """Deterministic worktree location under ``<workspace>/.agt-worktrees``."""
        root = Path(workspace_path).resolve()
        short = agent_id.split("_")[-1][:8]
        path = root / WORKTREE_DIRNAME / f"{sanitize(agent_name)}-{short}"
        confine(root, path)
        return path

    @operation("worktree.branch", "What its branch is called: (manager, agent_name, agent_id) -> str.")
    def branch_name(self, agent_name: str, agent_id: str) -> str:
        short = agent_id.split("_")[-1][:8]
        return f"agt/{sanitize(agent_name)}-{short}"

    @staticmethod
    @operation(
        "workspace.validate_path", "Confine a path to a workspace: (root, candidate) -> Path, or raise PathSafetyError."
    )
    def validate_within_workspace(workspace_path: str | Path, candidate: str | Path) -> Path:
        """Reject paths outside the workspace (path-traversal protection).

        Relative candidates are resolved against the sandbox root itself,
        never against the process working directory. Both sides are resolved
        first, symlinks included, and compared by path component: as text,
        ``/ws-evil`` starts with ``/ws``.
        """
        root = Path(workspace_path).resolve()
        candidate_path = Path(candidate)
        if candidate_path.is_absolute():
            resolved = candidate_path.resolve()
        else:
            resolved = (root / candidate_path).resolve()
        if not resolved.is_relative_to(root):
            raise PathSafetyError(
                f"path {candidate!r} escapes workspace root {str(root)!r}"
            )
        return resolved

    @operation("worktree.create", "(manager, workspace_path, workspace_id, agent) -> row, or None for no worktree.")
    async def create_for_agent(self, workspace_path: str | Path, workspace_id: str, agent: dict) -> dict | None:
        """Create an isolated worktree for an agent; None when not a git repo."""
        if not await self.git.is_repository(workspace_path):
            logger.info("workspace %s is not a git repository; skipping worktree", workspace_path)
            return None
        path = self.worktree_path(workspace_path, agent["name"], agent["id"])
        branch = self.branch_name(agent["name"], agent["id"])
        if path.exists():
            existing = await self.repo.get_worktree_by_path(str(path))
            if existing is not None:
                return existing
            raise WorkspaceError(f"worktree path {path} already exists but is untracked")
        path.parent.mkdir(parents=True, exist_ok=True)
        await self.git.worktree_add(workspace_path, path, branch)
        worktree_id = new_id("wt")
        await self.repo.insert_worktree(
            worktree_id=worktree_id,
            workspace_id=workspace_id,
            agent_id=agent["id"],
            path=str(path),
            branch=branch,
        )
        if self.emitter is not None:
            await self.emitter(
                WORKTREE_CREATED,
                session_id=agent["session_id"],
                agent_id=agent["id"],
                worktree_id=worktree_id,
                path=str(path),
                branch=branch,
            )
        logger.info("worktree %s created for agent %s", path, agent["id"])
        return await self.repo.get_worktree(worktree_id)

    @operation("worktree.remove", "(manager, agent_id, cleanup_git=) -> row.")
    async def remove_for_agent(self, agent_id: str, *, cleanup_git: bool = True) -> dict | None:
        worktree = await self.repo.worktree_for_agent(agent_id)
        if worktree is None:
            return None
        if cleanup_git and Path(worktree["path"]).exists():
            await self.git.worktree_remove(worktree["path"], force=True)
        await self.repo.update_worktree(worktree["id"], status="removed", removed_at=iso_now())
        if self.emitter is not None:
            await self.emitter(
                WORKTREE_REMOVED,
                agent_id=agent_id,
                worktree_id=worktree["id"],
                path=worktree["path"],
            )
        logger.info("worktree %s removed for agent %s", worktree["path"], agent_id)
        return worktree
