"""A rewind puts back the files of the project, and nothing a link leads to instead."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest

from agt.exceptions import PathSafetyError
from agt.plugins import host


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / "src").mkdir(parents=True)
    for name in ("a.txt", "b.txt", "src/c.txt"):
        (root / name).write_text("BEFORE")
    return root


@pytest.fixture
def outside(tmp_path):
    directory = tmp_path / "outside"
    directory.mkdir()
    for name in ("a.txt", "c.txt"):
        (directory / name).write_text("THE USER'S")
    return directory


@pytest.fixture
async def session(runtime, project):
    workspace = await runtime.workspaces.register(project)
    return (await runtime.sessions.create("one", workspace_id=workspace["id"]))["id"]


async def _checkpoint(runtime, session, *paths) -> str:
    row = await runtime.checkpoints.create(session_id=session, prompt="p", files=[str(path) for path in paths])
    return row["id"]


async def _made_before_the_change(runtime, checkpoint: str, paths: dict[str, str]) -> None:
    """Paths as they were recorded once: as the model wrote them."""
    for resolved, written in paths.items():
        await runtime.db.execute(
            "UPDATE file_snapshots SET path = ?, resolved = 0 WHERE checkpoint_id = ? AND path = ?",
            (written, checkpoint, resolved),
        )


async def _rewind(client, session, checkpoint) -> dict:
    """The preview and the rewind, which must agree. Returns the rewind's answer."""
    where = {"session_id": session, "checkpoint_id": checkpoint}
    preview = await client.request("session.rewind", where)
    done = await client.request("session.rewind", {**where, "dry_run": False})
    assert preview["dry_run"] and not done["dry_run"]
    assert (len(preview["files"]), preview["skipped"]) == (done["files_restored"], done["skipped"])
    return done


@pytest.mark.parametrize("existed", [True, False])
@pytest.mark.parametrize("old", [True, False])
@pytest.mark.parametrize("where", ["the file", "a folder above", "dangling"])
async def test_a_link_out_of_the_project_is_skipped(client, runtime, session, project, outside, existed, old, where):
    path = project / ("src/c.txt" if where == "a folder above" else "a.txt")
    if not existed:
        path.unlink()
    checkpoint = await _checkpoint(runtime, session, path, project / "b.txt")
    if old:
        await _made_before_the_change(runtime, checkpoint, {str(path): str(path)})
    path.unlink(missing_ok=True)
    if where == "a folder above":
        path.parent.rmdir()
        path.parent.symlink_to(outside)
    else:
        path.symlink_to(outside / ("a.txt" if where == "the file" else "new.txt"))
    (project / "b.txt").write_text("AFTER")
    done = await _rewind(client, session, checkpoint)
    assert done["files_restored"] == 1 and (project / "b.txt").read_text() == "BEFORE"
    assert done["skipped"] == [{"path": str(path), "reason": "leads outside the project"}]
    assert {item.name: item.read_text() for item in outside.iterdir()} == dict.fromkeys(("a.txt", "c.txt"), "THE USER'S")


@pytest.mark.parametrize("existed", [True, False])
async def test_a_link_to_another_file_of_the_project_is_skipped(client, runtime, session, project, existed):
    path = project / "a.txt"
    if not existed:
        path.unlink()
    checkpoint = await _checkpoint(runtime, session, path)
    path.unlink(missing_ok=True)
    path.symlink_to(project / "b.txt")
    (project / "b.txt").write_text("AFTER")
    done = await _rewind(client, session, checkpoint)
    assert done["skipped"] == [{"path": str(path), "reason": "a link has taken its place"}]
    assert path.is_symlink() and (project / "b.txt").read_text() == "AFTER"


async def test_a_file_recorded_outside_the_project_is_skipped(client, runtime, session, outside):
    """Older checkpoints hold files that a tool was then refused."""
    checkpoint = await _checkpoint(runtime, session, outside / "a.txt", outside / "later.txt")
    for name in ("a.txt", "later.txt"):
        (outside / name).write_text("NEWER")
    done = await _rewind(client, session, checkpoint)
    assert done["files_restored"] == 0 and len(done["skipped"]) == 2
    assert (outside / "a.txt").read_text() == (outside / "later.txt").read_text() == "NEWER"


async def test_older_checkpoints_still_restore(client, runtime, project, tmp_path):
    """Their paths may go through links that were there all along."""
    (tmp_path / "home").symlink_to(tmp_path)
    linked = tmp_path / "home" / "project"
    workspace = await runtime.workspaces.register(linked)
    session = (await runtime.sessions.create("one", workspace_id=workspace["id"]))["id"]
    (project / "current").symlink_to("src")
    new = project / "new.txt"
    checkpoint = await _checkpoint(runtime, session, project / "a.txt", project / "src/c.txt", new)
    await _made_before_the_change(runtime, checkpoint, {
        str(project / "a.txt"): str(linked / "a.txt"),
        str(project / "src/c.txt"): str(linked / "current" / ".." / "current" / "c.txt"),
        str(new): str(linked / "new.txt"),
    })
    for path in (project / "a.txt", project / "src/c.txt", new):
        path.write_text("AFTER")
    done = await _rewind(client, session, checkpoint)
    assert (done["files_restored"], done["skipped"]) == (3, [])
    assert (project / "a.txt").read_text() == (project / "src/c.txt").read_text() == "BEFORE"
    assert not new.exists()


async def test_a_file_edited_through_a_link_is_restored_where_it_is(client, runtime, session, project):
    (project / "current").symlink_to("src")
    tool = SimpleNamespace(edits_files=True)
    await runtime.turn_engine._snapshot_files(session, {"id": "t", "prompt": "p"}, tool, {"path": "current/c.txt"})
    (checkpoint,) = await runtime.checkpoints.list(session)
    (project / "src/c.txt").write_text("AFTER")
    assert (await _rewind(client, session, checkpoint["id"]))["skipped"] == []
    assert (project / "src/c.txt").read_text() == "BEFORE"


async def test_a_deleted_folder_comes_back_and_a_folder_in_the_way_does_not_end_the_rewind(
    client, runtime, session, project
):
    checkpoint = await _checkpoint(runtime, session, project / "a.txt", project / "src/c.txt", project / "b.txt")
    (project / "src/c.txt").unlink()
    (project / "src").rmdir()
    (project / "a.txt").unlink()
    (project / "a.txt").mkdir()
    (project / "b.txt").write_text("AFTER")
    done = await _rewind(client, session, checkpoint)
    assert done["skipped"] == [{"path": str(project / "a.txt"), "reason": "is not a file any more"}]
    assert (project / "src/c.txt").read_text() == (project / "b.txt").read_text() == "BEFORE"


async def test_a_session_without_a_workspace_restores_nothing(client, runtime, project):
    session = (await runtime.sessions.create("nowhere"))["id"]
    checkpoint = await _checkpoint(runtime, session, project / "a.txt")
    (project / "a.txt").write_text("AFTER")
    done = await _rewind(client, session, checkpoint)
    assert done["skipped"][0]["reason"] == "the session has no workspace"
    assert (project / "a.txt").read_text() == "AFTER"


async def test_a_plugin_decides_where_a_file_goes_back(client, runtime, plugin, session, project, outside):
    checkpoint = await _checkpoint(runtime, session, project / "a.txt", outside / "a.txt")

    def place(call_next, workspace, path, **about):
        if Path(path).name == "a.txt" and str(outside) in str(path):
            return Path(path)
        raise RuntimeError("boom")

    record = plugin(lambda api: api.around("checkpoint.place", place))
    (outside / "a.txt").write_text("AFTER")
    done = await _rewind(client, session, checkpoint)
    assert (outside / "a.txt").read_text() == "THE USER'S"
    assert done["skipped"] == [{"path": str(project / "a.txt"), "reason": "boom"}]
    assert any("checkpoint.place" in line for line in record.errors)
    host.unload(record.name)
    assert len((await _rewind(client, session, checkpoint))["skipped"]) == 1


async def test_the_answer_is_shown(tui_app, runtime, session, project, outside):
    from agt.tui.command_actions import CommandActions

    app, pilot = tui_app
    await app.navigator.navigate("session", session_id=session)
    await pilot.pause()
    checkpoint = await _checkpoint(runtime, session, project / "a.txt", project / "b.txt")
    (project / "a.txt").unlink()
    (project / "a.txt").symlink_to(outside / "a.txt")
    said = []
    actions = CommandActions(app)
    actions._say = lambda text, *level: said.append((text, *level))
    await actions._do_rewind(checkpoint)
    await actions._do_rewind(f"{checkpoint} confirm")
    skipped = f"1 skipped: {project / 'a.txt'} (leads outside the project)"
    assert "would restore 1 file(s)" in said[0][0] and skipped in said[0][0]
    assert said[1] == (f"restored 1 file(s) · {skipped}", "warning")


def test_the_place_of_a_file(project, outside):
    from agt.sessions.parity import place_snapshot

    path = str(project / "a.txt")
    assert place_snapshot(str(project), path, resolved=True, existed=True) == Path(path)
    with pytest.raises(PathSafetyError):
        place_snapshot(str(project), str(outside / "a.txt"), resolved=True, existed=True)
