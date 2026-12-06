"""Untracked files in a diff (STANCE-08).

The reference synthesises an addition diff for a file git has never seen and
badges it ``untracked``; `git diff` alone lists nothing for such a file, so
``/diff`` used to show an agent's brand-new file as if no change had happened.

These tests pin the daemon half against real repositories: the synthesised
block is a real addition (``new file mode``, ``@@ -0,0 +1,N @@``, ``+`` lines),
the per-file flag says which file it is, a binary is named rather than dumped,
and everything that already worked — staged, delete, rename, a workspace that
is a subdirectory of its repository — is unchanged.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agt.workspaces.git import MAX_DIFF_BYTES, GitAdapter, _mentions_file
from tests.fixtures.conftest import make_git_workspace


@pytest.fixture()
def repo(tmp_path: Path) -> Path:
    return make_git_workspace(tmp_path)


@pytest.fixture()
def git() -> GitAdapter:
    return GitAdapter(timeout=15.0)


def _commit(repo: Path, message: str) -> None:
    subprocess.run(["git", "add", "-A"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-q", "-m", message], cwd=repo, check=True, capture_output=True)


def _files(result) -> dict[str, dict]:
    return {file.path: file.to_dict() for file in result.files}


async def test_an_untracked_file_is_synthesised_as_an_addition(git, repo):
    """The content is in the diff as ``+`` lines, under a ``new file mode`` header."""
    (repo / "notes.txt").write_text("first line\nsecond line\n")
    result = await git.diff_files(repo)
    lines = result.diff.splitlines()

    assert "diff --git a/notes.txt b/notes.txt" in lines
    assert "new file mode 100644" in lines
    assert "--- /dev/null" in lines
    assert "+++ b/notes.txt" in lines
    assert "@@ -0,0 +1,2 @@" in lines
    # Every content line is an addition, in order, and nothing else is invented.
    assert [line for line in lines if line.startswith("+") and not line.startswith("+++")] == [
        "+first line",
        "+second line",
    ]
    assert {file.path: file.untracked for file in result.files} == {"notes.txt": True}
    assert result.truncated is False
    assert result.untracked_omitted == 0


async def test_a_modified_tracked_file_is_not_flagged_untracked(git, repo):
    """Only files git has never seen are marked, so a badge means something."""
    (repo / "README.md").write_text("demo\nadded line\n")
    (repo / "fresh.py").write_text("print('new')\n")
    result = await git.diff_files(repo)
    files = _files(result)

    assert files["README.md"]["untracked"] is False
    assert files["fresh.py"]["untracked"] is True
    assert files["fresh.py"]["binary"] is False
    assert "+added line" in result.diff.splitlines()


async def test_a_binary_untracked_file_is_named_and_not_dumped(git, repo):
    """A binary gets git's own ``Binary files … differ`` line, never its bytes."""
    (repo / "blob.png").write_bytes(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
    result = await git.diff_files(repo)

    assert "Binary files /dev/null and b/blob.png differ" in result.diff.splitlines()
    assert "\x00" not in result.diff
    assert "IHDR" not in result.diff
    assert _files(result)["blob.png"] == {"path": "blob.png", "untracked": True, "binary": True}


async def test_a_staged_diff_is_the_index_untouched(git, repo):
    """``staged=True`` is ``git diff --cached``: untracked files are not in it."""
    (repo / "staged.py").write_text("x = 1\n")
    subprocess.run(["git", "add", "staged.py"], cwd=repo, check=True, capture_output=True)
    (repo / "loose.py").write_text("y = 2\n")

    staged = await git.diff_files(repo, staged=True)
    assert "+x = 1" in staged.diff
    assert "loose.py" not in staged.diff
    assert _files(staged) == {"staged.py": {"path": "staged.py", "untracked": False, "binary": False}}

    worktree = await git.diff_files(repo)
    assert "+y = 2" in worktree.diff
    assert _files(worktree)["loose.py"]["untracked"] is True


async def test_a_deleted_file_keeps_its_deletion_diff(git, repo):
    """Deleting is a tracked change: it must render exactly as before."""
    (repo / "README.md").unlink()
    result = await git.diff_files(repo)
    lines = result.diff.splitlines()

    assert "diff --git a/README.md b/README.md" in lines
    assert "deleted file mode 100644" in lines
    assert "-demo" in lines
    assert _files(result)["README.md"]["untracked"] is False


async def test_a_rename_keeps_its_rename_diff(git, repo):
    """``git mv`` stages the rename, so its rename diff is the staged diff."""
    subprocess.run(["git", "mv", "README.md", "GUIDE.md"], cwd=repo, check=True, capture_output=True)
    result = await git.diff_files(repo, staged=True)

    assert "rename from README.md" in result.diff
    assert "rename to GUIDE.md" in result.diff
    assert result.files and all(not file.untracked for file in result.files)


async def test_an_executable_new_file_keeps_its_real_mode(git, repo):
    """The mode comes from git, not from an assumption of ``100644``."""
    script = repo / "run.sh"
    script.write_text("#!/bin/sh\necho hi\n")
    script.chmod(0o755)
    result = await git.diff_files(repo)

    assert "new file mode 100755" in result.diff.splitlines()


async def test_a_file_without_a_trailing_newline_says_so(git, repo):
    """git's own ``\\ No newline at end of file`` marker survives the synthesis."""
    (repo / "nonl.txt").write_text("no trailing newline")
    result = await git.diff_files(repo)

    assert "+no trailing newline" in result.diff.splitlines()
    assert "\\ No newline at end of file" in result.diff


async def test_a_workspace_inside_a_subdirectory_uses_repository_paths(git, repo):
    """``git diff`` reports the whole repository from any cwd, so agt must too."""
    sub = repo / "sub"
    sub.mkdir()
    (sub / "inner.py").write_text("inner = 1\n")
    (repo / "beside.txt").write_text("beside\n")
    result = await git.diff_files(sub)

    paths = set(_files(result))
    assert "sub/inner.py" in paths
    # ``git diff`` run in the subdirectory still sees the whole repository, so
    # the untracked half must list from the same base or it would hide this one.
    assert "beside.txt" in paths
    assert "diff --git a/sub/inner.py b/sub/inner.py" in result.diff.splitlines()
    assert all(not path.startswith("sub/sub/") for path in paths)


async def test_an_untracked_directory_is_expanded_into_its_files(git, repo):
    """``ls-files`` collapses a directory; a directory has no diff to draw."""
    (repo / "pkg").mkdir()
    (repo / "pkg" / "a.py").write_text("a = 1\n")
    (repo / "pkg" / "b.py").write_text("b = 2\n")
    result = await git.diff_files(repo)

    paths = set(_files(result))
    assert paths == {"pkg/a.py", "pkg/b.py"}


async def test_the_untracked_cap_is_counted_not_silent(git, repo):
    for index in range(4):
        (repo / f"f{index}.txt").write_text(f"{index}\n")
    result = await git.diff_files(repo, max_untracked=2)

    assert len([file for file in result.files if file.untracked]) == 2
    assert result.untracked_omitted == 2


async def test_a_huge_untracked_file_is_cut_and_says_so(git, repo):
    """The byte cap applies to the synthesis, and truncation is reported."""
    (repo / "big.txt").write_text("x" * 5000 + "\n")
    result = await git.diff_files(repo, max_bytes=1000)

    assert len(result.diff.encode()) <= 1000
    assert result.truncated is True
    # The text was cut mid-file, so the file is still in the text: it is the
    # block that survived, only shorter than the file.
    assert _mentions_file(result.diff, "big.txt") is True
    assert MAX_DIFF_BYTES > 1000


async def test_a_clean_worktree_has_an_empty_diff(git, repo):
    result = await git.diff_files(repo)
    assert result.empty is True
    assert result.files == []
    assert result.truncated is False


def test_diff_result_serialises_its_files():
    """The route returns JSON, so the flags have to survive ``to_dict``."""
    import json

    from agt.workspaces.git import DiffFile, DiffResult

    payload = DiffResult(
        diff="diff --git a/x b/x\n",
        files=[DiffFile(path="x", untracked=True), DiffFile(path="y")],
        truncated=True,
        untracked_omitted=3,
    ).to_dict()
    assert json.loads(json.dumps(payload))["files"] == [
        {"path": "x", "untracked": True, "binary": False},
        {"path": "y", "untracked": False, "binary": False},
    ]
    assert payload["truncated"] is True and payload["untracked_omitted"] == 3
