"""Coverage of the git adapter's failure and edge paths (``agt.workspaces.git``).

``tests/unit/test_git.py`` covers the ordinary commands against a real repo;
this file goes after what it does not: a spawn that cannot start, a git that
hangs, a porcelain line that is blank, an untracked file that vanished between
the listing and its diff, an empty untracked file (whose diff is empty), a
malformed ``--numstat`` record, and the quiet paths (worktree remove failure,
no branch given, a detached HEAD).
"""

from __future__ import annotations

import asyncio

import pytest

from agt.exceptions import GitError
from agt.workspaces.git import DiffResult, GitAdapter
from tests.fixtures.conftest import make_git_workspace


@pytest.fixture()
def repo(tmp_path):
    return make_git_workspace(tmp_path)


@pytest.fixture()
def git() -> GitAdapter:
    return GitAdapter(timeout=15.0)


# ── starting git ──────────────────────────────────────────────────────────


async def test_a_spawn_failure_is_a_named_git_error(monkeypatch):
    async def refuse(*_args, **_kwargs):
        raise OSError("cannot fork")

    monkeypatch.setattr("agt.processes.backend.spawn", refuse)
    with pytest.raises(GitError, match="cannot execute git"):
        await GitAdapter().run("status")


async def test_a_hung_git_is_killed_and_reported(monkeypatch):
    """A process that never answers is killed, not waited on forever."""

    class _Stream:
        async def read(self):
            await asyncio.sleep(10)
            return b""

    class _FakeProcess:
        returncode = None
        killed = False
        stdout = _Stream()
        stderr = _Stream()

        async def wait(self):
            while not self.killed:
                await asyncio.sleep(0.01)
            return -9

        def kill(self):
            self.killed = True

    process = _FakeProcess()

    async def fake_spawn(*_args, **_kwargs):
        return process

    monkeypatch.setattr("agt.processes.backend.spawn", fake_spawn)
    with pytest.raises(GitError, match=r"timed out after 0\.05s"):
        await GitAdapter(timeout=0.05).run("status")
    assert process.killed is True


# ── parsing ───────────────────────────────────────────────────────────────


async def test_porcelain_status_skips_blank_lines_and_marks_staged_changes(git, monkeypatch):
    async def fake_check(*_args, **_kwargs):
        return "## main...origin/main\n\n M changed.py\nA  added.py\n"

    monkeypatch.setattr(git, "check", fake_check)
    status = await git.status("/anywhere")
    assert status["branch"] == "main"
    assert [change["file"] for change in status["changes"]] == ["changed.py", "added.py"]
    assert status["changes"][0]["staged"] is False
    assert status["changes"][1]["staged"] is True
    assert status["clean"] is False


async def test_numstat_parses_binaries_renames_and_skips_garbage(git, monkeypatch):
    async def fake_owned(*_args, **_kwargs):
        return "1\t2\ta.py\0-\t-\tbin.dat\0garbage\0\0"

    monkeypatch.setattr(git, "_git_check_owned", fake_owned)
    files = await git._numstat_files("/anywhere", staged=False)
    assert [(file.path, file.binary) for file in files] == [("a.py", False), ("bin.dat", True)]


async def test_a_rename_is_listed_under_its_new_name(git, monkeypatch):
    async def fake_owned(*_args, **_kwargs):
        return "1\t2\t\0old.py\0new.py\0"

    monkeypatch.setattr(git, "_git_check_owned", fake_owned)
    files = await git._numstat_files("/anywhere", staged=False)
    assert [file.path for file in files] == ["new.py"]


async def test_a_numstat_record_with_no_name_lists_nothing(git, monkeypatch):
    async def fake_owned(*_args, **_kwargs):
        return "1\t2\t\0"

    monkeypatch.setattr(git, "_git_check_owned", fake_owned)
    assert await git._numstat_files("/anywhere", staged=False) == []


async def test_git_check_owned_names_the_failing_command(git, repo):
    with pytest.raises(GitError, match="git diff failed"):
        await git._git_check_owned("diff", "--no-such-option", cwd=repo)


async def test_log_skips_a_malformed_record(git, monkeypatch):
    async def fake_check(*_args, **_kwargs):
        return "not-a-record"

    monkeypatch.setattr(git, "check", fake_check)
    assert await git.log("/anywhere") == []


# ── untracked files and diffs ─────────────────────────────────────────────


async def test_untracked_files_without_a_repository_is_empty(git, monkeypatch):
    async def no_root(_path):
        return None

    monkeypatch.setattr(git, "repository_root", no_root)
    assert await git.untracked_files("/anywhere") == []


async def test_untracked_files_when_ls_files_fails_is_empty(git, monkeypatch):
    async def no_root(_path):
        return "/repo"

    async def failing_run(*_args, **_kwargs):
        return 1, "", "fatal"

    monkeypatch.setattr(git, "repository_root", no_root)
    monkeypatch.setattr(git, "run", failing_run)
    assert await git.untracked_files("/anywhere") == []


async def test_a_vanished_untracked_file_adds_no_block(git, repo, monkeypatch):
    async def ghosts(_path):
        return ["ghost.txt"]

    monkeypatch.setattr(git, "untracked_files", ghosts)
    result = await git.diff_files(repo)
    assert result.files == []
    assert "ghost.txt" not in result.diff


async def test_an_untracked_diff_that_produces_nothing_adds_no_block(git, repo, monkeypatch):
    """An empty answer from ``git diff --no-index`` is nothing to say, not a row."""

    async def fake_root(_path):
        return str(repo)

    async def fake_run(*args, **_kwargs):
        if "ls-files" in args:
            return 0, "empty.txt\0", ""
        if "--no-index" in args:
            return 1, "", "fatal: could not diff"
        return 0, "", ""

    (repo / "empty.txt").write_text("", encoding="utf-8")
    monkeypatch.setattr(git, "repository_root", fake_root)
    monkeypatch.setattr(git, "run", fake_run)
    result = await git.diff_files(repo)
    assert "empty.txt" not in result.diff
    assert result.files == []


async def test_a_repository_diff_reports_the_untracked_file_it_synthesised(git, repo):
    (repo / "new.txt").write_text("content\n", encoding="utf-8")
    result = await git.diff_files(repo)
    assert "new file mode" in result.diff
    assert "+content" in result.diff
    assert [(file.path, file.untracked) for file in result.files] == [("new.txt", True)]
    assert result.to_dict()["empty"] is False
    assert DiffResult().empty is True


# ── worktrees, merge, default branch ──────────────────────────────────────


async def test_worktree_list_parses_bare_and_detached_rows(git, monkeypatch):
    async def fake_check(*_args, **_kwargs):
        return (
            "worktree /w1\nHEAD abc\nbranch refs/heads/main\n\n"
            "worktree /w2\nHEAD def\ndetached\n\n"
            "worktree /w3\nbare\n"
        )

    monkeypatch.setattr(git, "check", fake_check)
    worktrees = await git.worktree_list("/repo")
    assert worktrees[0]["branch"] == "main"
    assert worktrees[1]["detached"] is True
    assert worktrees[2]["bare"] is True

    async def empty(*_args, **_kwargs):
        return ""

    monkeypatch.setattr(git, "check", empty)
    assert await git.worktree_list("/repo") == []


async def test_worktree_add_without_a_branch_does_not_pass_dash_b(git, monkeypatch):
    seen: list[tuple] = []

    async def fake_check(*args, **_kwargs):
        seen.append(args)

    monkeypatch.setattr(git, "check", fake_check)
    await git.worktree_add("/repo", "/wt", None)
    assert seen == [("worktree", "add", "/wt")]


async def test_worktree_remove_without_force_and_a_failure_is_quiet(git, monkeypatch):
    calls: list[tuple] = []

    async def fake_run(*args, **_kwargs):
        calls.append(args)
        return 1, "", "fatal: not a working tree"

    monkeypatch.setattr(git, "run", fake_run)
    await git.worktree_remove("/wt", force=False)  # must not raise
    assert calls == [("worktree", "remove", "/wt")]


async def test_merging_into_a_branch_checks_it_out_first(git, monkeypatch):
    checked: list[tuple] = []

    async def fake_check(*args, **_kwargs):
        checked.append(args)

    async def fake_run(*_args, **_kwargs):
        return 0, "", ""

    monkeypatch.setattr(git, "check", fake_check)
    monkeypatch.setattr(git, "run", fake_run)
    assert await git.merge_branch("/repo", "feature", into="main") == {"merged": True, "conflicts": []}
    assert checked == [("checkout", "main")]


async def test_default_branch_falls_back_to_main_when_head_is_detached(git, monkeypatch):
    async def detached(*_args, **_kwargs):
        return 1, "", ""

    monkeypatch.setattr(git, "run", detached)
    assert await git.default_branch("/repo") == "main"

    async def named(*_args, **_kwargs):
        return 0, "trunk\n", ""

    monkeypatch.setattr(git, "run", named)
    assert await git.default_branch("/repo") == "trunk"
