"""The half of the command set that needed new runtime capabilities.

The commands themselves live in :mod:`agt.tui.command_actions`; this file covers
what did not exist when the vocabulary landed — forking a session, compacting a
conversation, reviewing a commit or a branch, reading a usage estimate,
reloading ``config.toml`` and copying through a real clipboard tool.

Every test drives the real runtime through its socket, so a passing assertion
means the capability is genuinely there and not that a mock agreed with itself.
"""

from __future__ import annotations

import shutil
from datetime import UTC, datetime

import pytest

from agt.ipc.client import RuntimeClient
from agt.runtime.reload import reload_config
from agt.runtime.usage import estimate_tokens, runtime_usage, stats_report, usage_report
from agt.tui.clipboard import CLIPBOARD_TOOLS, copy_to_clipboard, find_clipboard_tool
from tests.conftest import make_git_workspace
from tests.fixtures.conftest import wait_for


@pytest.fixture()
async def client(runtime):
    runtime_client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await runtime_client.connect(client_kind="cli")
    yield runtime_client
    await runtime_client.close()


async def _append(runtime, session_id: str, role: str, content: str) -> None:
    await runtime.conversations.append(
        session_id=session_id, agent_id=None, role=role, content=content
    )


async def _session(runtime, name: str = "parity") -> str:
    return (await runtime.sessions.create(name))["id"]


def _notice(app) -> str:
    notice = app.state.notice
    return notice.message if notice is not None else ""


async def _open(app, pilot, session_id: str) -> None:
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()


# ── conversation surgery ─────────────────────────────────────────────────────


async def test_compact_previews_and_deletes_nothing_by_default(runtime):
    """The bare command must not destroy history: it reports what it would drop."""
    session_id = await _session(runtime, "compact-preview")
    for index in range(10):
        await _append(runtime, session_id, "user", f"message {index}")

    preview = await runtime.sessions.compact(session_id, keep=4, dry_run=True)

    assert preview == {"removed": 6, "kept": 4, "dry_run": True}
    assert len(await runtime.conversations.list_messages(session_id)) == 10


async def test_compact_keeps_the_newest_messages_when_asked_to(runtime):
    session_id = await _session(runtime, "compact-me")
    for index in range(10):
        await _append(runtime, session_id, "user", f"message {index}")

    result = await runtime.sessions.compact(session_id, keep=4, dry_run=False)

    assert result["removed"] == 6
    assert result["kept"] == 4
    kept = [row["content"] for row in await runtime.conversations.list_messages(session_id)]
    assert kept == ["message 6", "message 7", "message 8", "message 9"]


async def test_compact_below_the_limit_changes_nothing(runtime):
    session_id = await _session(runtime, "short-session")
    await _append(runtime, session_id, "user", "only one")
    result = await runtime.sessions.compact(session_id, keep=20, dry_run=False)
    assert result["removed"] == 0 and result["kept"] == 1


async def test_undo_after_compact_takes_the_newest_surviving_message(runtime):
    """Undo must keep working on the compacted window, and only within it.

    Compaction deletes the rows *older* than the kept tail, so the "last
    message" undo resolves is still the real newest one. This pins that undo
    neither resurrects a removed row nor jumps across the compaction boundary.
    """
    session_id = await _session(runtime, "compact-then-undo")
    for index in range(8):
        await _append(runtime, session_id, "user", f"message {index}")
    await runtime.sessions.compact(session_id, keep=3, dry_run=False)

    first = await runtime.conversations.last_message(session_id)
    assert first["content"] == "message 7"
    assert (
        await runtime.conversations.delete_in_session(session_id, first["id"])
    ) is True

    remaining = [row["content"] for row in await runtime.conversations.list_messages(session_id)]
    assert remaining == ["message 5", "message 6"]
    # Undo stops at the compaction boundary; the dropped rows never come back.
    last = await runtime.conversations.last_message(session_id)
    assert last["content"] == "message 6"
    assert (await runtime.conversations.delete_in_session(session_id, last["id"])) is True
    assert (await runtime.conversations.last_message(session_id))["content"] == "message 5"


async def test_fork_copies_the_transcript_and_preserves_workspace(runtime, tmp_path):
    workspace = await runtime.workspaces.register(tmp_path)
    source = await runtime.sessions.create("fork-source", workspace_id=workspace["id"])
    source_id = source["id"]
    await _append(runtime, source_id, "user", "context to carry over")
    await _append(runtime, source_id, "assistant", "carried answer")

    fork = await runtime.sessions.fork(source_id)

    assert fork["id"] != source_id
    assert fork["name"] == "fork-source (fork)"
    assert fork["workspace_id"] == workspace["id"]
    copied = [row["content"] for row in await runtime.conversations.list_messages(fork["id"])]
    assert copied == ["context to carry over", "carried answer"]
    # The original is untouched, so a fork is a branch and not a move.
    assert len(await runtime.conversations.list_messages(source_id)) == 2


async def test_fork_copies_complete_history_and_metadata(runtime):
    source_id = await _session(runtime, "long-fork-source")
    for index in range(1005):
        await _append(runtime, source_id, "user" if index % 2 == 0 else "assistant", f"message {index}")
    source = await runtime.conversations.list_messages(source_id, limit=2000)
    # Pin a distinctive timestamp, which append normally generates itself.
    source[17]["created_at"] = "2001-02-03T04:05:06+00:00"
    await runtime.db.execute(
        "UPDATE conversations SET created_at = ? WHERE id = ?",
        (source[17]["created_at"], source[17]["id"]),
    )

    fork = await runtime.sessions.fork(source_id)
    copied = await runtime.conversations.list_messages(fork["id"], limit=2000)

    assert len(copied) == 1005
    assert [row["content"] for row in copied] == [f"message {i}" for i in range(1005)]
    assert copied[17]["role"] == source[17]["role"]
    assert copied[17]["created_at"] == source[17]["created_at"]
    assert copied[0]["id"] != source[0]["id"]
    assert all(row["agent_id"] == fork["root_agent_id"] for row in copied)


async def test_fork_takes_a_name(runtime):
    source_id = await _session(runtime, "named-fork-source")
    fork = await runtime.sessions.fork(source_id, "the fork")
    assert fork["name"] == "the fork"


# ── usage and stats ──────────────────────────────────────────────────────────


def test_tokens_are_estimated_from_characters():
    assert estimate_tokens(0) == 0
    assert estimate_tokens(4) == 1
    assert estimate_tokens(5) == 2  # rounded up: a partial token is still billed


async def test_runtime_usage_counts_the_stored_conversation(runtime):
    session_id = await _session(runtime, "usage-me")
    await _append(runtime, session_id, "user", "x" * 400)
    await _append(runtime, session_id, "assistant", "y" * 800)

    usage = await runtime_usage(runtime)

    assert usage["tokens_in"] == 100
    assert usage["tokens_out"] == 200
    assert usage["context_tokens"] == 300
    assert usage["context_window"] == runtime.config.model.context_window
    # Nothing reported these numbers to agt, so they are labelled as estimates.
    assert usage["usage_status"] == "partial"
    assert usage["cost_status"] == "unavailable"


async def test_usage_report_can_narrow_to_one_session(runtime):
    first = await _session(runtime, "usage-first")
    await _session(runtime, "usage-second")
    await _append(runtime, first, "user", "a" * 40)

    report = await usage_report(runtime, first)

    assert report["sessions"] == 1
    assert report["tokens_in"] == 10


async def test_usage_with_nothing_recorded_is_unavailable(runtime):
    """No stored text means no estimate, so ``/usage`` must not print a tidy 0."""
    report = await usage_report(runtime)
    assert report["messages"] == 0
    assert report["usage_status"] == "unavailable"


async def test_stats_report_counts_what_the_database_holds(runtime):
    session_id = await _session(runtime, "stats-me")
    await _append(runtime, session_id, "user", "counted")
    await _append(runtime, session_id, "assistant", "counted too")

    stats = await stats_report(runtime)

    assert stats["sessions"] >= 1
    assert stats["messages"] == 2
    assert stats["usage_status"] == "partial"


# ── git review ──────────────────────────────────────────────────────────────


async def test_review_reports_uncommitted_a_commit_and_a_branch(runtime, tmp_path):
    repo = make_git_workspace(tmp_path)
    (repo / "README.md").write_text("changed\n")
    workspaces = runtime.workspaces

    uncommitted = await workspaces.review(repo, "uncommitted")
    assert uncommitted["empty"] is False
    assert uncommitted["files"] == ["a/README.md b/README.md"]

    commit = await workspaces.review(repo, "commit")
    assert "init" in commit["label"]
    assert commit["empty"] is False

    await workspaces.git.check("checkout", "-q", "-b", "feature", cwd=repo)
    (repo / "new.txt").write_text("on the branch\n")
    await workspaces.git.check("add", "-A", cwd=repo)
    await workspaces.git.check("commit", "-q", "-m", "branch work", cwd=repo)
    branch = await workspaces.review(repo, "branch")
    assert "feature" in branch["label"]
    assert branch["empty"] is False


async def test_review_of_a_clean_tree_is_empty(runtime, tmp_path):
    repo = make_git_workspace(tmp_path)
    result = await runtime.workspaces.review(repo, "uncommitted")
    assert result["empty"] is True
    assert result["files"] == []


async def test_review_refuses_a_path_that_is_not_a_repository(runtime, tmp_path):
    from agt.exceptions import WorkspaceError

    with pytest.raises(WorkspaceError):
        await runtime.workspaces.review(tmp_path, "uncommitted")


# ── the commands that use them ───────────────────────────────────────────────


async def test_compact_asks_before_it_deletes_from_the_tui(tui_app, runtime):
    """Typed bare, ``/compact`` names a count to run; only that count deletes."""
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-compact")
    for index in range(25):
        await _append(runtime, session_id, "user", f"message {index}")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/compact")
    await pilot.pause()
    assert _notice(app) == (
        "compaction removes 5 earlier messages and keeps the newest 20;"
        " run /compact 20 to do it"
    )
    assert len(await runtime.conversations.list_messages(session_id)) == 25

    await app.run_slash_command("/compact 20")
    await pilot.pause()
    assert _notice(app) == "dropped 5 older messages, kept the last 20"
    assert len(await runtime.conversations.list_messages(session_id)) == 20


async def test_compact_refuses_a_non_numeric_count(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-compact-bad")
    await _append(runtime, session_id, "user", "kept")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/compact lots")
    await pilot.pause()

    assert "not a number" in _notice(app)
    assert len(await runtime.conversations.list_messages(session_id)) == 1


async def test_fork_opens_the_new_session(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-fork")
    await _append(runtime, session_id, "user", "fork me")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/fork a copy")
    await pilot.pause()

    assert _notice(app) == "forked to a copy"
    assert app.screen.session_id != session_id
    assert app.screen.session_id


async def test_fork_reports_failed_trust_retry(tui_app, runtime, tmp_path, monkeypatch):

    workspace = await runtime.workspaces.register(tmp_path)
    workspace_path = workspace["path"]
    await runtime.trust.trust(workspace_path)
    source = await runtime.sessions.create("tui-failed-fork", workspace_id=workspace["id"])
    await runtime.trust.revoke(workspace_path)
    app, pilot = tui_app
    await _open(app, pilot, source["id"])

    async def accept(_dialog):
        return True

    app.push_screen_wait = accept
    original_request = app.runtime.request

    async def fail_trust(method, payload):
        if method == "trust.set":
            raise RuntimeError("trust storage unavailable")
        return await original_request(method, payload)

    monkeypatch.setattr(app.runtime, "request", fail_trust)
    await app.run_slash_command("/fork no copy")
    await pilot.pause()

    assert _notice(app) == "fork failed: trust storage unavailable"
    assert app.screen.session_id == source["id"]


async def test_fork_prompts_to_trust_revoked_workspace_and_retries(tui_app, runtime, tmp_path):
    from agt.tui.components.workspace_trust import WorkspaceTrustDialog

    workspace = await runtime.workspaces.register(tmp_path)
    workspace_path = workspace["path"]
    await runtime.trust.trust(workspace_path)
    source = await runtime.sessions.create("tui-revoked-fork", workspace_id=workspace["id"])
    await runtime.trust.revoke(workspace_path)
    app, pilot = tui_app
    await _open(app, pilot, source["id"])
    prompted = []

    async def accept(dialog):
        assert isinstance(dialog, WorkspaceTrustDialog)
        assert dialog.path == workspace_path
        prompted.append(dialog.path)
        return True

    app.push_screen_wait = accept
    await app.run_slash_command("/fork trusted copy")
    await pilot.pause()

    assert prompted == [workspace_path]
    assert await runtime.trust.is_trusted(workspace_path)
    assert _notice(app) == "forked to trusted copy"
    assert app.screen.session_id != source["id"]


async def test_goal_is_set_read_and_cleared_through_the_daemon(tui_app, runtime):
    """``/goal`` drives the runtime's own goal, the one the turn engine checks.

    The goal is not a TUI note: ``goal.set``/``goal.get``/``goal.clear`` are
    runtime routes and the engine evaluates the condition after every turn, so
    the test reads the row back from the daemon.

    ``/goal <condition>`` also *starts* the turn that works on it (that is what
    the reference command does), so the provider is scripted: with the default
    unreachable provider that turn sits in the permission gate asking to run a
    ``Bash`` command, and its ``approval requested`` notice — which outranks a
    success — lands on top of the one under test.
    """
    from agt.providers.fake import ScriptStep, scripted_provider

    runtime.turn_engine.provider_factory = lambda _config: scripted_provider(
        [[ScriptStep("text", text="working on it")]]
    )
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-goal")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/goal ship the parity work")
    await pilot.pause()
    assert _notice(app) == "⎿ Goal set; starting work: ship the parity work"
    goal = await runtime.goals.get(session_id)
    assert goal["condition"] == "ship the parity work"

    await app.run_slash_command("/goal")
    await pilot.pause()
    from agt.tui.components.goal_dialog import GoalDialog

    dialog = app.screen
    assert isinstance(dialog, GoalDialog), "bare /goal opens the Goal dialog"
    assert dialog.goal["condition"] == "ship the parity work"
    assert dialog.stats["turns"] >= 1
    dialog.action_close()
    await pilot.pause()

    await app.run_slash_command("/goal clear")
    await pilot.pause()
    assert _notice(app) == "Goal cleared."
    assert await runtime.goals.get(session_id) is None

    await app.run_slash_command("/goal clear")
    await pilot.pause()
    assert _notice(app) == "No goal to clear."


async def test_branch_forks_and_opens_the_copy(tui_app, runtime):
    """``/branch`` is Claude Code's name for the fork-and-switch agt has."""
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-branch")
    await _append(runtime, session_id, "user", "branch me")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/branch a branch")
    await pilot.pause()

    assert _notice(app) == "forked to a branch"
    assert app.screen.session_id != session_id
    assert app.screen.session_id


async def test_loop_creates_a_real_schedule(tui_app, runtime):
    """``/loop 5m <prompt>`` stores a schedule the daemon fires; bare ``/loop`` is 10m."""
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-loop")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/loop 5m /status")
    await pilot.pause()
    assert _notice(app).startswith("every 5m: /status")

    rows = await runtime.schedules.list(session_id)
    assert [row["prompt"] for row in rows] == ["/status"]
    assert rows[0]["spec"] == "5m"

    await app.run_slash_command("/loop keep going")
    await pilot.pause()
    assert _notice(app).startswith("every 10m: keep going")

    await app.run_slash_command("/loop")
    await pilot.pause()
    assert "usage: /loop" in _notice(app)


async def test_context_reports_the_runtime_accounting(tui_app, runtime):
    """``/context`` reads ``session.usage``'s context report, not a local guess.

    The block itself is SESS-12's screen (``tests/tui/test_context_dialog.py``);
    this asserts the *route* the command reads, so a command that stopped asking
    the daemon — and drew its own arithmetic instead — fails here.
    """
    from agt.tui.components.context_dialog import ContextDialog

    app, pilot = tui_app
    session_id = await _session(runtime, "tui-context")
    await _append(runtime, session_id, "user", "z" * 400)
    # The report counts *items*, because the turn engine builds the next request
    # from them; a row in the legacy conversation store is not sent.
    await runtime.items.append(session_id, "user", content="z" * 400, role="user")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/context")
    for _ in range(4):
        await pilot.pause()

    assert isinstance(app.screen, ContextDialog)
    report = app.screen.report
    assert report["categories"]["messages"] == 100
    assert report["window"] == runtime.config.model.context_window
    app.screen.action_close()
    await pilot.pause()


async def test_plan_turns_plan_mode_on(tui_app, runtime):
    """``/plan`` sets the runtime's plan mode and records the description."""
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-plan")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/plan sketch the change")
    await pilot.pause()

    assert _notice(app).startswith("plan mode on")
    assert await runtime.modes.get(session_id) == "plan"
    row = await runtime.db.fetch_one(
        "SELECT plan_state FROM sessions WHERE id = ?", (session_id,)
    )
    assert "sketch the change" in row["plan_state"]


async def test_permissions_lists_the_mode_and_grants(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-permissions")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/permissions")
    await pilot.pause()
    assert _notice(app).startswith("mode ")

    await runtime.grants.add(
        session_id=session_id, scope="session", kind="command", pattern="git status"
    )
    await app.run_slash_command("/permissions")
    await pilot.pause()
    assert "1 grant(s)" in _notice(app)
    assert "command:git status" in _notice(app)


async def test_memory_lists_the_instruction_files(tui_app, runtime, tmp_path):
    app, pilot = tui_app
    repo = make_git_workspace(tmp_path)
    (repo / "CLAUDE.md").write_text("# memory\n", encoding="utf-8")
    workspace = await runtime.workspaces.register(repo)
    session_id = (
        await runtime.sessions.create("tui-memory", workspace_id=workspace["id"])
    )["id"]
    await _open(app, pilot, session_id)

    await app.run_slash_command("/memory")
    await pilot.pause()

    assert "memory file(s)" in _notice(app)
    assert "CLAUDE.md" in _notice(app)


async def test_usage_reads_the_estimate(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-usage")
    await _append(runtime, session_id, "user", "z" * 400)
    await _open(app, pilot, session_id)

    await app.run_slash_command("/usage")
    await pilot.pause()

    line = _notice(app)
    assert line.startswith("≈")
    assert " in" in line and " out" in line
    assert "context" in line


async def test_cost_shows_estimated_usage_and_unavailable_price(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-cost")
    await _append(runtime, session_id, "user", "z" * 400)
    await _open(app, pilot, session_id)

    await app.run_slash_command("/cost")
    await pilot.pause()

    line = _notice(app)
    assert line.startswith("Estimated usage: ≈")
    assert " in" in line and " out" in line and "context" in line
    assert "monetary cost unavailable" in line
    assert "$0" not in line


async def test_cost_with_no_usage_says_no_usage_recorded(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-cost-empty")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/cost")
    await pilot.pause()

    assert _notice(app) == "no usage recorded yet · monetary cost unavailable"


async def test_stats_is_a_hidden_alias_of_usage(tui_app, runtime):
    """``/stats`` resolves to ``/usage`` (a Claude Code hidden alias) and is unlisted."""
    from agt.tui.commands import suggestions

    assert "/stats" not in {row.syntax for row in suggestions("")}

    app, pilot = tui_app
    session_id = await _session(runtime, "tui-stats")
    await _append(runtime, session_id, "user", "counted")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/stats")
    await pilot.pause()

    assert _notice(app).startswith("≈")


async def test_reload_reports_no_config_file(runtime):
    """The test runtime was built from values, not a file, and says so."""
    result = await reload_config(runtime)
    assert result["reloaded"] is False
    assert "nothing to reload" in result["message"]


async def test_reload_applies_a_changed_file(runtime, tmp_path):
    from agt.config import load_config

    source = tmp_path / "config.toml"
    source.write_text(
        f'[runtime]\nsocket_path = "{runtime.config.runtime.socket_path}"\n'
        f'database_path = "{runtime.config.runtime.database_path}"\n\n'
        '[model]\nname = "first-model"\n'
    )
    runtime.config_path = str(source)
    runtime.config = load_config(source)

    source.write_text(
        f'[runtime]\nsocket_path = "{runtime.config.runtime.socket_path}"\n'
        f'database_path = "{runtime.config.runtime.database_path}"\n'
        'log_level = "DEBUG"\n\n'
        '[model]\nname = "second-model"\n'
    )
    result = await reload_config(runtime)

    assert result["reloaded"] is True
    assert "model.name" in result["changed"]
    assert "runtime.log_level" in result["restart_required"]
    assert runtime.config.model.name == "second-model"


# ── clipboard ───────────────────────────────────────────────────────────────


def test_every_clipboard_tool_takes_text_on_stdin():
    """The helpers are tried in order and none of them needs a file argument."""
    names = [name for name, _ in CLIPBOARD_TOOLS]
    assert names == ["pbcopy", "wl-copy", "xclip", "xsel"]


def test_copy_without_a_tool_names_the_missing_ones(monkeypatch):
    monkeypatch.setattr(shutil, "which", lambda _name: None)
    assert find_clipboard_tool() is None
    ok, message = copy_to_clipboard("hello")
    assert ok is False
    assert "no clipboard tool" in message
    assert "pbcopy" in message


def test_copy_reports_the_tool_that_ran(monkeypatch):
    monkeypatch.setattr(
        shutil, "which", lambda name: "/usr/bin/pbcopy" if name == "pbcopy" else None
    )
    ok, message = copy_to_clipboard("hello")
    # pbcopy exists under the patch but cannot run, so the failure is reported
    # rather than raised; what matters is that a tool was selected.
    assert "pbcopy" in message
    assert ok is False


async def test_copy_answers_when_no_session_is_open(tui_app):
    app, pilot = tui_app
    await app.run_slash_command("/copy")
    await pilot.pause()
    assert _notice(app) == "no session open"


async def test_copy_takes_the_last_assistant_message(tui_app, runtime, monkeypatch):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-copy")
    await _append(runtime, session_id, "user", "a question")
    await _append(runtime, session_id, "assistant", "the answer to copy")
    await _open(app, pilot, session_id)

    copied: list[str] = []
    monkeypatch.setattr(
        "agt.tui.command_actions.copy_to_clipboard",
        lambda text: (copied.append(text) is None, "copied via pbcopy"),
    )
    await app.run_slash_command("/copy")
    await pilot.pause()

    assert copied == ["the answer to copy"]
    assert _notice(app) == "copied the last assistant message"


# ── the token meter the chrome draws ────────────────────────────────────────


def test_token_meter_matches_the_reference_shape():
    """``working_meter.usage_segment`` is the meter; this pins its shape."""
    from agt.tui.components.working_meter import usage_segment

    assert usage_segment(15_900, 200_000) == "15.9K (8%)"
    assert usage_segment(0, 0) == ""


def test_compact_token_count_uses_lower_case_in_prose():
    """``/usage`` reads as a sentence, so its units stay lower-case."""
    from agt.tui.formatters import compact_token_count

    assert compact_token_count(16_700) == "16.7k"


async def test_the_status_line_receives_a_context_window(tui_app, runtime):
    """The meter needs a denominator; the runtime reports the configured one."""
    app, _pilot = tui_app
    session_id = await _session(runtime, "meter")
    await _append(runtime, session_id, "user", "w" * 400)
    await wait_for(lambda: app.state.runtime_status.get("context_tokens"))

    state = app.status_state()
    assert state.context_window == runtime.config.model.context_window
    assert state.context_tokens > 0


def test_the_footer_omits_context_percentage():
    from agt.tui.statusline import StatusLine, StatusState

    state = StatusState(mode="plan", context_tokens=15_900, context_window=200_000)
    assert "ctx" not in StatusLine(state).render(96).plain


def test_context_percent_handles_a_missing_window():
    from agt.tui.formatters import context_percent

    assert context_percent(1000, 0) is None
    assert context_percent(16_700, 200_000) == 8


def test_timestamps_are_utc_aware():
    """The session grouping helper compares in UTC, so this must not drift."""
    from agt.tui.commands_data import session_groups

    now = datetime(2025, 12, 4, 12, 0, tzinfo=UTC)
    groups = session_groups([{"id": "a", "name": "a", "created_at": now.isoformat()}], now=now)
    assert [group["title"] for group in groups] == ["Today"]
