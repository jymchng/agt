"""``workspace.files`` and the structured ``@`` reference over real IPC (COMP-17).

The matcher and the listing are tested as units; this file checks the *chain*,
because a feature that works in pieces can still be broken at the seam:

* the daemon answers ``workspace.files`` for a session's workspace, confined to
  that root and honouring ``.gitignore``;
* ``turn.submit`` with ``files`` validates them against the session's root and
  records them on the user item and on the turn row — so the model sees a real
  reference, not just the words ``@a.py``;
* a reference that escapes the workspace is refused, not silently read.
"""

from __future__ import annotations

import subprocess

import pytest

from agt.exceptions import AgtError
from tests.fixtures.conftest import wait_for


def _repo(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    for args in (
        ("init", "-q"),
        ("config", "user.email", "t@agt.local"),
        ("config", "user.name", "agt test"),
    ):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)
    (repo / ".gitignore").write_text("*.log\n")
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("print('a')\n")
    (repo / "README.md").write_text("demo\n")
    (repo / "noise.log").write_text("noise\n")
    subprocess.run(["git", "add", "README.md", "src", ".gitignore"], cwd=repo, check=True)
    subprocess.run(
        ["git", "commit", "-q", "-m", "init"], cwd=repo, check=True, capture_output=True
    )
    return repo


async def _session(client, repo, name="mentions"):
    await client.request("trust.set", {"workspace_path": str(repo)})
    created = await client.request(
        "session.create", {"name": name, "workspace_path": str(repo)}
    )
    return created["session"]["id"]


async def test_workspace_files_lists_the_session_tree(client, tmp_path):
    repo = _repo(tmp_path)
    session_id = await _session(client, repo)
    listing = await client.request("workspace.files", {"session_id": session_id})
    paths = {entry["path"] for entry in listing["entries"]}
    assert "src/a.py" in paths
    assert "README.md" in paths
    assert "src" in paths, "directories are offered, so Tab can descend"
    assert listing["root"] == str(repo)
    assert listing["source"] == "git"


async def test_workspace_files_honours_gitignore(client, tmp_path):
    repo = _repo(tmp_path)
    session_id = await _session(client, repo)
    listing = await client.request("workspace.files", {"session_id": session_id})
    assert "noise.log" not in {entry["path"] for entry in listing["entries"]}


async def test_workspace_files_can_list_ignored_files_when_asked(client, tmp_path):
    """The setting is the caller's: a workspace whose ignore rules hide a file
    the user wants to mention must still be able to show it."""
    repo = _repo(tmp_path)
    session_id = await _session(client, repo)
    listing = await client.request(
        "workspace.files", {"session_id": session_id, "honour_gitignore": False}
    )
    assert "noise.log" in {entry["path"] for entry in listing["entries"]}


async def test_workspace_files_is_capped(client, tmp_path):
    repo = _repo(tmp_path)
    for index in range(30):
        (repo / f"f{index:02}.txt").write_text("x")
    session_id = await _session(client, repo)
    listing = await client.request(
        "workspace.files", {"session_id": session_id, "limit": 5}
    )
    assert len(listing["entries"]) <= 5
    assert listing["truncated"] is True


async def test_a_session_without_a_workspace_says_so(client):
    created = await client.request("session.create", {"name": "no-workspace"})
    listing = await client.request(
        "workspace.files", {"session_id": created["session"]["id"]}
    )
    assert listing["entries"] == []
    assert listing["reason"], "an empty list carries its reason"


async def test_workspace_files_requires_a_session_id(client):
    with pytest.raises(AgtError):
        await client.request("workspace.files", {})


async def test_turn_submit_carries_a_structured_reference(client, tmp_path):
    """The reference reaches the turn row *and* the user item, not just text."""
    repo = _repo(tmp_path)
    session_id = await _session(client, repo)
    detail = await client.request("session.get", {"session_id": session_id})
    await wait_for(
        lambda: _ready(client, detail["agents"][0]["id"]), timeout=25
    )
    submitted = await client.request(
        "turn.submit",
        {
            "session_id": session_id,
            "prompt": "explain @src/a.py",
            "files": ["src/a.py"],
        },
    )
    assert submitted["references"] == [{"path": "src/a.py", "kind": "file"}]
    turn_id = submitted["turn"]["id"]
    turn = await client.request("turn.get", {"turn_id": turn_id})
    assert turn["turn"]["payload"]["references"][0]["path"] == "src/a.py"

    async def _user_items():
        page = await client.request(
            "items.list", {"session_id": session_id, "limit": 200}
        )
        return [item for item in page["items"] if item["kind"] == "user"]

    await wait_for(_user_items, timeout=25)
    user_items = await _user_items()
    assert user_items, "the prompt is recorded"
    references = user_items[-1]["payload"].get("references")
    assert references == [{"path": "src/a.py", "kind": "file"}]
    assert "@src/a.py" in user_items[-1]["content"], "the words survive too"


async def test_a_reference_outside_the_workspace_is_refused(client, tmp_path):
    repo = _repo(tmp_path)
    (tmp_path / "outside.txt").write_text("secret\n")
    session_id = await _session(client, repo)
    with pytest.raises(AgtError):
        await client.request(
            "turn.submit",
            {
                "session_id": session_id,
                "prompt": "read @../outside.txt",
                "files": ["../outside.txt"],
            },
        )


async def test_a_reference_to_a_missing_file_is_refused(client, tmp_path):
    repo = _repo(tmp_path)
    session_id = await _session(client, repo)
    with pytest.raises(AgtError):
        await client.request(
            "turn.submit",
            {"session_id": session_id, "prompt": "read @nope.py", "files": ["nope.py"]},
        )


async def test_the_turn_without_references_is_unchanged(client, tmp_path):
    """A prompt with no mention must not gain an empty reference list."""
    repo = _repo(tmp_path)
    session_id = await _session(client, repo)
    submitted = await client.request(
        "turn.submit", {"session_id": session_id, "prompt": "hello"}
    )
    assert submitted["references"] == []
    turn = await client.request("turn.get", {"turn_id": submitted["turn"]["id"]})
    assert "references" not in (turn["turn"].get("payload") or {})


async def _ready(client, agent_id) -> bool:
    detail = await client.request("agent.get", {"agent_id": agent_id})
    return detail["agent"]["status"] in ("idle", "running")
