"""Searching and listing stay inside the workspace, as reading does (card #307)."""

from __future__ import annotations

import subprocess

import pytest

from agt.exceptions import PathSafetyError
from agt.plugins import PluginVeto
from agt.runtime.tools import ToolExecutor
from agt.turns.tools import ToolContext, _glob, _grep, _read
from agt.workspaces.listing import collect
from agt.workspaces.references import parse_references, render_references
from agt.workspaces.worktrees import WorktreeManager

validate = WorktreeManager.validate_within_workspace


@pytest.fixture()
def tree(tmp_path):
    """A workspace with links to its own files and to files next to it."""
    root, outside = tmp_path / "ws", tmp_path / "ws-other"
    (root / "sub").mkdir(parents=True)
    outside.mkdir()
    (outside / "secret.txt").write_text("needle outside")
    (root / "sub" / "real.txt").write_text("needle inside")
    (root / "good.txt").symlink_to(root / "sub" / "real.txt")
    (root / "good_dir").symlink_to(root / "sub")
    (root / "bad.txt").symlink_to(outside / "secret.txt")
    (root / "bad_dir").symlink_to(outside)
    (root / "relative.txt").symlink_to("../ws-other/secret.txt")
    (root / "chain.txt").symlink_to(root / "bad.txt")
    return root


@pytest.fixture(params=["runtime", "standalone"])
def ctx(request, tree):
    """The daemon's validator, and the check a context makes without one."""
    return ToolContext(
        session_id="s", agent_id="a", sandbox_root=str(tree), resolve=validate if request.param == "runtime" else None
    )


async def test_grep_reads_only_what_read_may_read(ctx):
    result = await _grep({"pattern": "needle"}, ctx)
    assert result.content.splitlines() == ["good.txt:1:needle inside", "sub/real.txt:1:needle inside"]
    for name in ("bad.txt", "relative.txt", "chain.txt", "bad_dir/secret.txt"):
        with pytest.raises(PathSafetyError):
            await _read({"file_path": name}, ctx)


async def test_glob_lists_only_what_read_may_read(ctx):
    result = await _glob({"pattern": "*.txt"}, ctx)
    assert result.content.splitlines() == ["good.txt", "sub/real.txt"]
    assert result.data["count"] == 2


async def test_search_may_start_at_a_link_that_stays_inside(ctx):
    assert (await _grep({"pattern": "needle", "path": "good_dir"}, ctx)).content == "real.txt:1:needle inside"
    assert (await _glob({"pattern": "*", "path": "good_dir"}, ctx)).content == "sub/real.txt"
    for tool in (_grep, _glob):
        with pytest.raises(PathSafetyError):
            await tool({"pattern": "needle", "path": "bad_dir"}, ctx)


async def test_a_file_a_plugin_refuses_is_left_out_of_a_search(tree):
    def refuse(root, candidate):
        if str(candidate).endswith("good.txt"):
            raise PluginVeto("private")
        return validate(root, candidate)

    ctx = ToolContext(session_id="s", agent_id="a", sandbox_root=str(tree), resolve=refuse)
    assert (await _grep({"pattern": "needle"}, ctx)).content == "sub/real.txt:1:needle inside"
    assert (await _glob({"pattern": "*.txt"}, ctx)).content == "sub/real.txt"


# A listing names a link, which is the workspace's own, and nothing behind it.
async def test_list_files_does_not_look_behind_a_link(tree):
    executor = ToolExecutor(None, None, worktree_validator=validate)
    listing = await executor._list_files({"path": "."}, str(tree))
    names = [entry["name"] for entry in listing["entries"]]
    assert "bad_dir" in names and "secret.txt" not in names
    for tool in (executor._list_files, executor._read_file):
        with pytest.raises(PathSafetyError):
            await tool({"path": "bad_dir"}, str(tree))


@pytest.mark.parametrize("git", [False, True])
def test_a_mention_does_not_reach_behind_a_link(tree, git):
    if git:
        subprocess.run(["git", "init", "-q", str(tree)], check=True)
    paths = [entry["path"] for entry in collect(tree)["entries"]]
    assert "sub/real.txt" in paths
    assert not [path for path in paths if "secret" in path]
    text = render_references(parse_references(str(tree), [".", "good.txt"]))
    assert "needle inside" in text and "secret" not in text
    for name in ("bad.txt", "bad_dir", "bad_dir/secret.txt", "chain.txt"):
        with pytest.raises(PathSafetyError):
            parse_references(str(tree), [name])


@pytest.mark.parametrize("where", ["plain", ".agt-worktrees/agent-1"])
async def test_only_what_is_hidden_below_the_search_root_is_skipped(tmp_path, where):
    """A subagent's worktree lives in a dot-directory; its files are not hidden."""
    root = tmp_path / where
    (root / "src").mkdir(parents=True)
    (root / ".github").mkdir()
    (root / "src" / "a.py").write_text("needle")
    (root / ".env").write_text("needle")
    (root / ".github" / "ci.yml").write_text("needle")
    ctx = ToolContext(session_id="s", agent_id="a", sandbox_root=str(root), resolve=validate)
    assert (await _grep({"pattern": "needle"}, ctx)).content == "src/a.py:1:needle"
    assert (await _grep({"pattern": "needle", "path": "src"}, ctx)).content == "a.py:1:needle"
    # Naming a hidden directory is asking for it.
    assert (await _grep({"pattern": "needle", "path": ".github"}, ctx)).content == "ci.yml:1:needle"
