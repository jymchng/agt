"""Git adapter and worktree manager tests against real repositories."""

from __future__ import annotations

from pathlib import Path

import pytest

from agt.exceptions import GitError, PathSafetyError
from agt.workspaces.git import GitAdapter
from agt.workspaces.worktrees import WorktreeManager, sanitize
from tests.fixtures.conftest import make_git_workspace


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    return make_git_workspace(tmp_path)


@pytest.fixture()
def git() -> GitAdapter:
    return GitAdapter(timeout=15.0)


async def test_is_repository_and_root(git, repo):
    assert await git.is_repository(repo) is True
    assert await git.repository_root(repo) == str(repo.resolve())
    assert await git.is_repository(repo.parent) is False


async def test_status_and_branch(git, repo):
    status = await git.status(repo)
    assert status["clean"] is True
    assert status["branch"]
    (repo / "new.txt").write_text("x")
    status = await git.status(repo)
    assert status["clean"] is False
    assert status["changes"][0]["file"] == "new.txt"
    assert await git.changed_files(repo) == ["new.txt"]


async def test_diff_and_log(git, repo):
    (repo / "new.txt").write_text("content")
    # STANCE-08: an untracked file is now synthesised as an addition diff, so its
    # content *is* in the worktree diff; the staged diff is what the index has,
    # and an untracked file is not in the index.
    assert "+content" in await git.diff(repo)
    assert "content" not in await git.diff(repo, staged=True)
    diff = await git.diff(repo, staged=True)
    assert isinstance(diff, str)
    entries = await git.log(repo, limit=5)
    assert entries[0]["subject"] == "init"


async def test_worktree_list(git, repo):
    worktrees = await git.worktree_list(repo)
    assert len(worktrees) == 1
    assert worktrees[0]["path"] == str(repo.resolve())


async def test_worktree_add_and_remove(git, repo, tmp_path):
    wt_path = tmp_path / "isolated"
    await git.worktree_add(repo, wt_path, "agt/test-branch")
    assert (wt_path / "README.md").exists()
    worktrees = await git.worktree_list(repo)
    assert len(worktrees) == 2
    branch = await git.current_branch(wt_path)
    assert branch == "agt/test-branch"
    await git.worktree_remove(wt_path)
    assert not wt_path.exists()


async def test_commit_all_and_merge(git, repo, tmp_path):
    wt_path = tmp_path / "wt2"
    await git.worktree_add(repo, wt_path, "agt/feature")
    (wt_path / "feature.txt").write_text("feature work")
    await git.commit_all(wt_path, "add feature", author="agt <a@b.c>")
    log = await git.log(wt_path, limit=1)
    assert log[0]["subject"] == "add feature"
    assert log[0]["author"].startswith("agt")
    result = await git.merge_branch(repo, "agt/feature")
    assert result["merged"] is True
    assert (repo / "feature.txt").exists()


async def test_merge_conflict_detection(git, repo, tmp_path):
    wt_path = tmp_path / "wt3"
    await git.worktree_add(repo, wt_path, "agt/conflict")
    (repo / "README.md").write_text("main version")
    await git.commit_all(repo, "main change")
    (wt_path / "README.md").write_text("agent version")
    await git.commit_all(wt_path, "agent change")
    result = await git.merge_branch(repo, "agt/conflict")
    assert result["merged"] is False
    assert result["conflicts"]


async def test_git_failure_raises(git, repo):
    with pytest.raises(GitError):
        await git.check("rev-parse", "--verify", "no-such-ref", cwd=repo)


async def test_no_git_binary_means_no_repository(git, repo, monkeypatch):
    """A host without git (WASIX) reports "not a repository", never an error.

    ``session.create`` asks ``is_repository`` only to decide whether to make a
    worktree. Raising there aborted the whole session on WASIX, where the
    measured failure was ``cannot execute git: [Errno 44] No such file or
    directory: 'git'``.
    """
    import shutil

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert await git.is_repository(repo) is False
    # A user-visible command still raises rather than pretending git answered.
    with pytest.raises(GitError, match="cannot execute git"):
        await git.check("status", cwd=repo)


async def test_worktree_skipped_when_git_is_absent(repo, tmp_path, monkeypatch):
    import shutil

    from agt.persistence.database import Database
    from agt.persistence.migrations import Migrator
    from agt.persistence.repositories.workspaces import WorkspaceRepository

    monkeypatch.setattr(shutil, "which", lambda _name: None)
    db = Database(tmp_path / "nogt.db")
    await db.connect()
    await Migrator(db).migrate()
    rows = WorkspaceRepository(db)
    await rows.insert(workspace_id="ws_nogit", path=str(repo), name="project")
    manager = WorktreeManager(rows, GitAdapter(timeout=5.0), None)
    agent = {"id": "agent_nogit", "session_id": "s1", "name": "main"}
    # None, not an exception: the session is usable without a worktree.
    assert await manager.create_for_agent(str(repo), "ws_nogit", agent) is None
    await db.close()


async def test_default_branch(git, repo):
    branch = await git.default_branch(repo)
    assert isinstance(branch, str) and branch


def test_sanitize_names():
    assert sanitize("main agent!") == "main-agent"
    assert sanitize("../../etc") == "etc"
    assert sanitize("---") == "agent"


async def test_worktree_manager_create_and_ownership(repo, tmp_path):
    from agt.persistence.database import Database
    from agt.persistence.migrations import Migrator
    from agt.persistence.repositories.workspaces import WorkspaceRepository

    db = Database(tmp_path / "wt.db")
    await db.connect()
    await Migrator(db).migrate()
    repo_repo = WorkspaceRepository(db)
    await repo_repo.insert(workspace_id="ws_1", path=str(repo), name="project")
    git = GitAdapter(timeout=15.0)
    manager = WorktreeManager(repo_repo, git, None)

    agent = {"id": "agent_wt1", "session_id": "s1", "name": "main"}
    worktree = await manager.create_for_agent(str(repo), "ws_1", agent)
    assert worktree is not None
    assert worktree["agent_id"] == "agent_wt1"
    assert "main" in worktree["branch"]
    # Idempotent for the same agent path.
    again = await manager.create_for_agent(str(repo), "ws_1", agent)
    assert again["id"] == worktree["id"]

    assert await repo_repo.worktree_for_agent("agent_wt1") is not None

    removed = await manager.remove_for_agent("agent_wt1", cleanup_git=True)
    assert removed is not None
    assert await repo_repo.worktree_for_agent("agent_wt1") is None
    await db.close()


async def test_path_validation_within_workspace(tmp_path):
    outside = tmp_path / "outside"
    outside.mkdir()
    inside = tmp_path / "inside"
    inside.mkdir()
    manager = WorktreeManager(None, None, None)
    resolved = manager.validate_within_workspace(inside, "sub/file.txt")
    assert str(inside) in str(resolved)
    with pytest.raises(PathSafetyError):
        manager.validate_within_workspace(inside, outside)
    with pytest.raises(PathSafetyError):
        manager.validate_within_workspace(inside, "../outside/file")


def test_a_sibling_that_shares_the_roots_name_is_outside(tmp_path):
    """``/ws-evil`` starts with the text ``/ws`` and is not inside it."""
    root, sibling = tmp_path / "ws", tmp_path / "ws-evil"
    root.mkdir()
    sibling.mkdir()
    (sibling / "secret").write_text("x")
    (root / "link").symlink_to(sibling)
    for candidate in (sibling, sibling / "secret", "../ws-evil/secret", "link/secret", tmp_path):
        with pytest.raises(PathSafetyError):
            WorktreeManager.validate_within_workspace(root, candidate)


def test_paths_inside_the_root_are_accepted_through_symlinks(tmp_path):
    root = tmp_path / "ws"
    (root / "sub").mkdir(parents=True)
    (root / "inner").symlink_to(root / "sub")
    (tmp_path / "alias").symlink_to(root)
    validate = WorktreeManager.validate_within_workspace
    assert validate(root, root) == validate(root, ".") == root.resolve()
    assert validate(root, "inner/new.txt") == root.resolve() / "sub" / "new.txt"
    # The root itself may be named through a symlink, on either side.
    assert validate(tmp_path / "alias", root / "sub") == root.resolve() / "sub"
    assert validate(root, tmp_path / "alias" / "sub") == root.resolve() / "sub"
    assert validate("/", "/etc") == Path("/etc").resolve()
