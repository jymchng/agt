"""Daemon parity services: modes, grants, todos, questions, trust, checkpoints.

Each test drives the real :class:`~agt.runtime.lifecycle.Runtime` (in-process,
real SQLite) and, where a route exists, the real IPC client — the same paths the
TUI uses.
"""

from __future__ import annotations

import pytest

from agt.exceptions import ProtocolError


# ── permission modes (WP1) ───────────────────────────────────────────────────
async def test_mode_defaults_to_default(runtime):
    session = await runtime.sessions.create("modes")
    assert await runtime.modes.get(session["id"]) == "default"


async def test_mode_set_persists_across_reload(runtime):
    session = await runtime.sessions.create("modes")
    assert await runtime.modes.set(session["id"], "acceptEdits") == "acceptEdits"
    # A fresh service reads the durable column, not an in-memory field.
    from agt.sessions.parity import ModeService

    assert await ModeService(runtime.db).get(session["id"]) == "acceptEdits"


@pytest.mark.parametrize(
    ("written", "canonical"),
    [
        ("bypass", "bypassPermissions"),
        ("dont_ask", "dontAsk"),
        ("accept-edits", "acceptEdits"),
        ("manual", "default"),
    ],
)
async def test_mode_aliases_normalize(runtime, written, canonical):
    session = await runtime.sessions.create("modes")
    assert await runtime.modes.set(session["id"], written) == canonical


async def test_unknown_mode_is_rejected(runtime):
    session = await runtime.sessions.create("modes")
    with pytest.raises(ProtocolError):
        await runtime.modes.set(session["id"], "turbo")


async def test_shift_tab_cycle_order(runtime):
    """Shift+Tab, in the order measured from Claude Code v2.1.337.

    The reference cycles ``auto → manual → accept edits → plan → auto``. agt
    keeps ``bypass`` in the cycle too (Claude Code hides it behind a flag), so
    the sequence is ``auto → default → acceptEdits → plan → bypassPermissions``
    and wraps to ``auto``.
    """
    session = await runtime.sessions.create("modes")
    # A new session starts in ``default`` (Claude Code's "manual").
    seen = [await runtime.modes.get(session["id"])]
    for _ in range(5):
        seen.append(await runtime.modes.cycle(session["id"]))
    assert seen == [
        "default",
        "acceptEdits",
        "plan",
        "bypassPermissions",
        "auto",
        "default",
    ]


async def test_cycle_can_exclude_bypass(runtime):
    session = await runtime.sessions.create("modes")
    await runtime.modes.set(session["id"], "acceptEdits")
    assert await runtime.modes.cycle(session["id"], allow_bypass=False) == "plan"
    assert await runtime.modes.cycle(session["id"], allow_bypass=False) == "auto"


async def test_auto_behaves_like_bypass(runtime):
    """``auto`` is a name for bypass, not a classifier: it must judge nothing.

    Claude Code's auto mode asks a remote classifier before running a mutating
    call. agt has no classifier, so ``auto`` bypasses exactly as
    ``bypassPermissions`` does, and ``docs/differences-from-cc.md`` says so.
    """
    from agt.sessions.parity import ModeService

    session = await runtime.sessions.create("modes")
    await runtime.modes.set(session["id"], "auto")
    assert await runtime.modes.get(session["id"]) == "auto"
    assert ModeService.bypasses("auto") is True
    assert ModeService.bypasses("bypassPermissions") is True
    # A mode that only looked like bypass would break this pair.
    assert ModeService.bypasses("acceptEdits") is False
    assert ModeService.bypasses("default") is False


async def test_mode_policy_predicates():
    from agt.sessions.parity import ModeService

    assert ModeService.allows_edits("acceptEdits")
    assert not ModeService.allows_edits("plan")
    assert ModeService.is_plan("plan")
    assert ModeService.denies_asks("dontAsk")
    assert ModeService.bypasses("bypassPermissions")


async def test_mode_routes_over_ipc(client, runtime):
    session = await runtime.sessions.create("modes")
    got = await client.request("session.mode", {"session_id": session["id"]})
    assert got["mode"] == "default"
    assert "acceptEdits" in got["modes"]
    set_result = await client.request(
        "session.mode.set", {"session_id": session["id"], "mode": "plan"}
    )
    assert set_result["mode"] == "plan"
    cycled = await client.request("session.mode.cycle", {"session_id": session["id"]})
    assert cycled["mode"] == "bypassPermissions"


# ── grants ("don't ask again") ───────────────────────────────────────────────
async def test_grant_matches_exact_and_prefix(runtime):
    session = await runtime.sessions.create("grants")
    await runtime.grants.add(
        session_id=session["id"], scope="session", kind="bash", pattern="make test *"
    )
    assert (
        await runtime.grants.matches(
            session_id=session["id"], kind="bash", subject="make test -q"
        )
        is not None
    )
    assert (
        await runtime.grants.matches(
            session_id=session["id"], kind="bash", subject="make deploy"
        )
        is None
    )


async def test_grant_kind_must_match(runtime):
    session = await runtime.sessions.create("grants")
    await runtime.grants.add(
        session_id=session["id"], scope="session", kind="bash", pattern="rm *"
    )
    assert (
        await runtime.grants.matches(
            session_id=session["id"], kind="file_write", subject="rm x"
        )
        is None
    )


async def test_project_scope_grant_applies_to_other_sessions(runtime):
    first = await runtime.sessions.create("grants-a")
    second = await runtime.sessions.create("grants-b")
    await runtime.grants.add(
        session_id=first["id"], scope="project", kind="bash", pattern="git status"
    )
    assert (
        await runtime.grants.matches(
            session_id=second["id"], kind="bash", subject="git status"
        )
        is not None
    )


async def test_grant_clear_is_scoped(runtime):
    session = await runtime.sessions.create("grants")
    await runtime.grants.add(
        session_id=session["id"], scope="session", kind="bash", pattern="ls"
    )
    assert await runtime.grants.clear(session_id=session["id"]) == 1
    assert await runtime.grants.list(session["id"]) == []


async def test_unknown_grant_scope_rejected(runtime):
    session = await runtime.sessions.create("grants")
    with pytest.raises(ProtocolError):
        await runtime.grants.add(
            session_id=session["id"], scope="galaxy", kind="bash", pattern="ls"
        )


# ── todos (Ctrl+T) ───────────────────────────────────────────────────────────
async def test_todos_replace_and_list(runtime):
    session = await runtime.sessions.create("todos")
    rows = await runtime.todos.replace(
        session["id"],
        [
            {"content": "read the code", "status": "completed"},
            {"content": "write the test", "activeForm": "writing the test", "status": "in_progress"},
        ],
    )
    assert [row["status"] for row in rows] == ["completed", "in_progress"]
    assert rows[1]["active_form"] == "writing the test"
    assert await runtime.todos.list(session["id"]) == rows


async def test_todo_unknown_status_falls_back_to_pending(runtime):
    session = await runtime.sessions.create("todos")
    rows = await runtime.todos.replace(session["id"], [{"content": "x", "status": "nonsense"}])
    assert rows[0]["status"] == "pending"


async def test_todo_update_status_by_item(runtime):
    session = await runtime.sessions.create("todos")
    rows = await runtime.todos.replace(session["id"], [{"content": "x"}])
    updated = await runtime.todos.update_status(rows[0]["id"], "completed")
    assert updated["status"] == "completed"


# ── questions (AskUserQuestion) ──────────────────────────────────────────────
async def test_question_ask_blocks_until_answered(runtime):
    import asyncio

    session = await runtime.sessions.create("questions")
    questions = [{"question": "Which database?", "options": [{"label": "sqlite"}]}]
    task = asyncio.create_task(
        runtime.questions.ask(session_id=session["id"], agent_id=None, questions=questions)
    )
    pending = []
    for _ in range(50):
        pending = await runtime.questions.pending(session["id"])
        if pending:
            break
        await asyncio.sleep(0.02)
    assert pending, "the question never became pending"
    assert pending[0]["questions"] == questions
    await runtime.questions.answer(pending[0]["id"], [{"answer": "sqlite"}])
    answer = await asyncio.wait_for(task, timeout=5)
    assert answer["answers"] == [{"answer": "sqlite"}]


async def test_answering_twice_is_rejected(runtime):
    session = await runtime.sessions.create("questions")
    record = await runtime.questions.record(
        session_id=session["id"], questions=[{"question": "q"}]  # type: ignore[arg-type]
    ) if hasattr(runtime.questions, "record") else None
    if record is None:
        pytest.skip("QuestionService has no record() helper")
    await runtime.questions.answer(record["id"], [])
    with pytest.raises(ProtocolError):
        await runtime.questions.answer(record["id"], [])


async def test_question_routes_over_ipc(client, runtime):
    session = await runtime.sessions.create("questions")
    listed = await client.request(
        "question.pending", {"session_id": session["id"]}
    )
    assert listed["questions"] == []


# ── trust ────────────────────────────────────────────────────────────────────
async def test_workspace_trust_roundtrip(runtime, tmp_path):
    workspace = str(tmp_path / "proj")
    (tmp_path / "proj").mkdir()
    assert await runtime.trust.is_trusted(workspace) is False
    await runtime.trust.trust(workspace)
    assert await runtime.trust.is_trusted(workspace) is True
    await runtime.trust.revoke(workspace)
    assert await runtime.trust.is_trusted(workspace) is False


async def test_trust_route_over_ipc(client, tmp_path):
    workspace = str(tmp_path / "proj")
    (tmp_path / "proj").mkdir()
    status = await client.request("trust.status", {"workspace_path": str(tmp_path / "x" / ".." / "proj")})
    assert status["trusted"] is False
    assert status["workspace_path"] == workspace
    trusted = await client.request("trust.set", {"workspace_path": workspace})
    assert trusted["trusted"] is True


async def test_session_create_requires_workspace_trust(client, tmp_path):
    from agt.exceptions import AgtError

    workspace = tmp_path / "untrusted"
    workspace.mkdir()
    with pytest.raises(AgtError) as caught:
        await client.request("session.create", {"name": "untrusted", "workspace_path": str(workspace)})
    assert caught.value.code == "WORKSPACE_TRUST_REQUIRED"
    assert caught.value.details == {"workspace_path": str(workspace)}

    await client.request("trust.set", {"workspace_path": str(workspace)})
    created = await client.request("session.create", {"name": "trusted", "workspace_path": str(workspace)})
    assert created["session"]["id"]


async def test_session_create_unknown_workspace_id_is_not_found(client):
    from agt.exceptions import AgtError

    with pytest.raises(AgtError) as caught:
        await client.request("session.create", {"name": "missing", "workspace_id": "ws_missing"})
    assert caught.value.code == "NOT_FOUND"


async def test_session_fork_refuses_revoked_workspace(client, tmp_path):
    from agt.exceptions import AgtError

    workspace = tmp_path / "revoked"
    workspace.mkdir()
    await client.request("trust.set", {"workspace_path": str(workspace)})
    source = (await client.request("session.create", {
        "name": "trusted source", "workspace_path": str(workspace),
    }))['session']
    await client.request("trust.set", {"workspace_path": str(workspace), "trusted": False})

    with pytest.raises(AgtError) as caught:
        await client.request("session.fork", {"session_id": source["id"]})
    assert caught.value.code == "WORKSPACE_TRUST_REQUIRED"
    assert caught.value.details == {"workspace_path": str(workspace)}


# ── checkpoints / rewind ─────────────────────────────────────────────────────
async def test_checkpoint_restores_file_content(runtime, tmp_path):
    target = tmp_path / "notes.txt"
    target.write_text("before\n")
    workspace = await runtime.workspaces.register(tmp_path)
    session = await runtime.sessions.create("rewind", workspace_id=workspace["id"])
    checkpoint = await runtime.checkpoints.create(
        session_id=session["id"], prompt="edit notes", files=[str(target)]
    )
    target.write_text("after\n")
    result = await runtime.checkpoints.restore(checkpoint["id"])
    assert result["files_restored"] == 1
    assert target.read_text() == "before\n"


async def test_checkpoint_removes_a_file_that_did_not_exist(runtime, tmp_path):
    target = tmp_path / "created.txt"
    workspace = await runtime.workspaces.register(tmp_path)
    session = await runtime.sessions.create("rewind", workspace_id=workspace["id"])
    checkpoint = await runtime.checkpoints.create(
        session_id=session["id"], prompt="create", files=[str(target)]
    )
    target.write_text("new\n")
    await runtime.checkpoints.restore(checkpoint["id"])
    assert not target.exists()


async def test_rewind_route_is_dry_run_by_default(client, runtime, tmp_path):
    target = tmp_path / "f.txt"
    target.write_text("one")
    workspace = await runtime.workspaces.register(tmp_path)
    session = await runtime.sessions.create("rewind", workspace_id=workspace["id"])
    checkpoint = await runtime.checkpoints.create(
        session_id=session["id"], prompt="p", files=[str(target)]
    )
    target.write_text("two")
    preview = await client.request(
        "session.rewind",
        {"session_id": session["id"], "checkpoint_id": checkpoint["id"]},
    )
    assert preview["dry_run"] is True
    assert target.read_text() == "two"
    applied = await client.request(
        "session.rewind",
        {"session_id": session["id"], "checkpoint_id": checkpoint["id"], "dry_run": False},
    )
    assert applied["dry_run"] is False
    assert target.read_text() == "one"


async def test_checkpoints_are_listed_per_session(runtime):
    session = await runtime.sessions.create("rewind")
    await runtime.checkpoints.create(session_id=session["id"], prompt="p")
    listed = await runtime.checkpoints.list(session["id"])
    assert len(listed) == 1
    assert listed[0]["prompt"] == "p"


async def test_trust_routes_normalize_symlink_and_expanded_paths(client, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(project, target_is_directory=True)

    saved = await client.request("trust.set", {"workspace_path": str(alias)})
    assert saved["workspace_path"] == str(project.resolve())
    status = await client.request("trust.status", {"workspace_path": str(project)})
    assert status["trusted"] is True
    revoked = await client.request(
        "trust.set", {"workspace_path": str(project), "trusted": False}
    )
    assert revoked["workspace_path"] == str(project.resolve())
    assert not (await client.request("trust.status", {"workspace_path": str(alias)}))["trusted"]


async def test_session_creation_and_trust_share_symlink_normalization(client, tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    alias = tmp_path / "alias"
    alias.symlink_to(project, target_is_directory=True)
    await client.request("trust.set", {"workspace_path": str(project)})
    created = await client.request("session.create", {"name": "linked", "workspace_path": str(alias)})
    workspace = await client.request("workspace.list", {})
    assert created["session"]["workspace_id"]
    assert any(row["path"] == str(project.resolve()) for row in workspace["workspaces"])
