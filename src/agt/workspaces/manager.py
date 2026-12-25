"""Workspace management: registration, worktrees, inspection and integration."""

from __future__ import annotations

import builtins
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path

from agt.events.models import WORKSPACE_UPDATED
from agt.exceptions import NotFoundError, WorkspaceError
from agt.persistence.repositories.workspaces import WorkspaceRepository
from agt.plugins import build, registry
from agt.seams import operation
from agt.utils import iso_now, new_id
from agt.workspaces.git import DiffResult, GitAdapter
from agt.workspaces.worktrees import WorktreeManager

logger = logging.getLogger(__name__)


class WorkspaceManager:
    """Registers project workspaces and manages per-agent isolated worktrees."""

    def __init__(self, repo: WorkspaceRepository, settings, emitter=None) -> None:
        self.repo = repo
        self.settings = settings
        self.git = build("workspace.git", GitAdapter, timeout=settings.git_timeout)
        self.worktrees = build("workspace.worktrees", WorktreeManager, repo, self.git, emitter)
        self.emitter = emitter

    # ------------------------------------------------------------- registry
    @operation("workspace.register", "(manager, path, name) -> row.")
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
        assert row is not None  # the repository reads the row back after insert
        return row

    async def get(self, workspace_id: str) -> dict:
        row = await self.repo.get(workspace_id)
        if row is None:
            raise NotFoundError(f"workspace {workspace_id!r} not found")
        return row

    async def list(self) -> builtins.list[dict]:
        return await self.repo.list_all()

    async def workspace_path(self, workspace_id: str) -> str:
        return (await self.get(workspace_id))["path"]

    # ------------------------------------------------------------- worktrees
    @operation("worktree.ensure", "Decide whether an agent gets a worktree: (manager, agent_row) -> row or None.")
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

    @operation("worktree.release", "(manager, agent_id, cleanup_git=).")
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

    async def list_worktrees(self, workspace_id: str) -> builtins.list[dict]:
        return await self.repo.list_worktrees(workspace_id)

    # ------------------------------------------------------------- inspection
    async def status(self, path: str | Path) -> dict:
        return await self.git.status(path)

    async def changed_files(self, path: str | Path) -> builtins.list[str]:
        return await self.git.changed_files(path)

    async def diff(self, path: str | Path, *, staged: bool = False) -> DiffResult:
        """The worktree's diff, untracked files included as synthesised additions.

        The structured answer (``DiffResult``) rather than bare text, so
        ``workspace.diff`` can tell a renderer *which* file is untracked and
        badge it (STANCE-08); ``git diff`` alone never mentions such a file.
        """
        return await self.git.diff_files(path, staged=staged)

    async def commit_history(self, path: str | Path, limit: int = 20) -> builtins.list[dict]:
        return await self.git.log(path, limit=limit)

    @operation("workspace.review", "(manager, path, mode) -> {label, diff, files, empty}.")
    async def review(self, path: str | Path, mode: str = "uncommitted") -> dict:
        """The changes ``/review`` shows: uncommitted work, a commit or a branch.

        ``pr`` has no backend: agt talks to a local git checkout and to no forge,
        so a pull request cannot be fetched by number. The caller reports that
        rather than showing an empty diff that looks like "no changes".
        """
        resolved = Path(path).expanduser().resolve()
        if not await self.git.is_repository(resolved):
            raise WorkspaceError(f"{resolved} is not a git repository")
        changes = REVIEW_MODES.get(mode)
        if changes is None:
            raise WorkspaceError(f"unknown review mode {mode!r}")
        label, diff = await changes(self, resolved)
        return {
            "mode": mode,
            "label": label,
            "path": str(resolved),
            "diff": diff,
            "files": [line[len("diff --git ") :] for line in diff.splitlines() if line.startswith("diff --git ")],
            "empty": not diff.strip(),
        }

    async def _base_branch(self, path: Path) -> str:
        """The branch a feature branch is reviewed against: ``main`` or ``master``.

        ``GitAdapter.default_branch`` reports HEAD's symbolic ref, which *is* the
        current branch, so comparing against it would always produce an empty
        diff. The base is instead the integration branch the repository actually
        has; when neither exists the caller is told rather than shown "no
        changes", which would be indistinguishable from a clean branch.
        """
        current = await self.git.current_branch(path)
        branches = await self.git.check("branch", "--format=%(refname:short)", cwd=path)
        names = {line.strip() for line in branches.splitlines() if line.strip()}
        for candidate in BASE_BRANCHES:
            if candidate in names and candidate != current:
                return candidate
        return ""

    # ------------------------------------------------------------- integration
    @operation("worktree.commit", "(manager, worktree_path, message, author).")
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

    @operation("worktree.merge", "(manager, worktree_id) -> {merged, conflicts}.")
    async def merge_worktree_branch(self, worktree_id: str) -> dict:
        """Merge an agent's branch back into the workspace default branch."""
        worktree = await self.repo.get_worktree(worktree_id)
        if worktree is None:
            raise NotFoundError(f"worktree {worktree_id!r} not found")
        workspace = await self.repo.get(worktree["workspace_id"])
        if workspace is None:
            raise NotFoundError(f"workspace {worktree['workspace_id']!r} not found")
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


async def _review_uncommitted(manager: WorkspaceManager, path: Path) -> tuple[str, str]:
    return "uncommitted changes", await manager.git.check("diff", "HEAD", "--no-color", cwd=path)


async def _review_commit(manager: WorkspaceManager, path: Path) -> tuple[str, str]:
    log = await manager.git.log(path, limit=1)
    if not log:
        return "no commits", ""
    commit = log[0]
    diff = await manager.git.check("show", "--no-color", "--format=", commit["full_hash"], cwd=path)
    return f"commit {commit['hash']} {commit['subject']}", diff


async def _review_branch(manager: WorkspaceManager, path: Path) -> tuple[str, str]:
    base = await manager._base_branch(path)
    current = await manager.git.current_branch(path) or ""
    if not base:
        raise WorkspaceError(
            f"no {' or '.join(BASE_BRANCHES)} branch in {path}; name the base branch to compare against"
        )
    diff = await manager.git.check("diff", f"{base}...{current}", "--no-color", cwd=path)
    return f"{current} against {base}", diff


ReviewMode = Callable[[WorkspaceManager, Path], Awaitable[tuple[str, str]]]

REVIEW_MODES = registry(
    "workspace.review_modes",
    {"uncommitted": _review_uncommitted, "commit": _review_commit, "branch": _review_branch},
    "What /review can show: mode -> async (manager, path) -> (label, unified diff).",
)

BASE_BRANCHES = registry(
    "workspace.base_branches",
    {"main": True, "master": True},
    "Integration branches a feature branch is reviewed against, first found wins (the values are unused).",
)

_ = iso_now  # referenced for exports
