"""Workspace package: git integration and worktree isolation."""

from agt.workspaces.git import GitAdapter
from agt.workspaces.manager import WorkspaceManager
from agt.workspaces.worktrees import WorktreeManager

__all__ = ["GitAdapter", "WorkspaceManager", "WorktreeManager"]
