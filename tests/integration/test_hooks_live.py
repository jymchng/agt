"""Lifecycle hooks in the turn engine (EXT-01): the four events a turn fires.

The engine is driven through a scripted provider, so the whole model → tool →
hook path is real and only the model is fake. Every hook is a real ``sh -c``
command run by :func:`agt.hooks.run_hook`; each is short and awaited, so there is
no child left behind on either the pass or the fail path (the runner kills a
timed-out one itself).

The reference behaviour these pin
(``claude-code-parity/docs/cc-parity/captures/claude-code/14-hook-deny-pretooluse.txt``):
a ``PreToolUse`` hook that exits 2 blocks the call with its message, and no
permission prompt is ever shown for it.
"""

from __future__ import annotations

import json
from pathlib import Path

from agt.providers.fake import ScriptStep, scripted_provider


async def _session_with_agent(runtime, name="hooks", workspace=None):
    """A session (optionally in *workspace*) with a root agent that can run tools."""
    workspace_id = None
    if workspace is not None:
        workspace_id = (await runtime.workspaces.register(workspace))["id"]
    session = await runtime.sessions.create(name, workspace_id=workspace_id)
    agent = await runtime.db.fetch_one(
        "SELECT * FROM agents WHERE session_id = ? LIMIT 1", (session["id"],)
    )
    if agent is None:
        detail = await runtime.orchestrator.spawn_root(await runtime.sessions.get(session["id"]))
        agent = detail
    # These tests are about hooks, not the permission prompt. A new session is in
    # ``default`` mode, where ``Bash`` parks a permission request and waits for a
    # human; a hook that does not block (exit 0, or any code but 2) lets the call
    # reach that gate, and nothing here answers it — ``wait_idle`` then never
    # returns. Bypass lets the call through; a hook that blocks still does, since
    # PreToolUse runs before the gate.
    await runtime.modes.set(session["id"], "bypassPermissions")
    return session["id"], agent["id"]


def _tool_call(name: str, args: dict) -> ScriptStep:
    return ScriptStep("tool_use", name=name, input=args)


def _install(runtime, project_dir: Path, hooks: dict) -> None:
    """Write the workspace hook file the daemon reads."""
    (project_dir / ".agt").mkdir(parents=True, exist_ok=True)
    (project_dir / ".agt" / "hooks.json").write_text(json.dumps(hooks), encoding="utf-8")


async def _with_workspace(runtime, path: Path, name: str = "hooks") -> tuple[str, str]:
    """A session in *path*, so ``hooks_for`` finds the project file and tools run.

    The workspace is attached at creation (`sessions.create(workspace_id=…)`):
    ``register_workspace_for_session`` does **not** link anything to a session
    (it registers the workspace and drops the id), so a session made any other
    way has no sandbox root — and then a ``Read`` fails with "tool requires a
    sandboxed workspace root" before any hook can be consulted.
    """
    return await _session_with_agent(runtime, name=name, workspace=path)


async def _notices(runtime, session_id: str) -> list[str]:
    rows = await runtime.db.fetch_all(
        "SELECT * FROM conversation_items WHERE session_id = ? AND kind = 'notice'",
        (session_id,),
    )
    return [str(row["content"] or "") for row in rows]


async def _results(runtime, session_id: str) -> list[dict]:
    rows = await runtime.db.fetch_all(
        "SELECT * FROM conversation_items WHERE session_id = ? AND kind = 'tool_result'",
        (session_id,),
    )
    return [json.loads(row["payload"] or "{}") for row in rows]


# ── PreToolUse ───────────────────────────────────────────────────────────────


async def test_a_pretooluse_hook_that_exits_two_blocks_the_call(runtime, tmp_path):
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    _install(
        runtime,
        tmp_path,
        {
            "PreToolUse": [
                {
                    "matcher": "Bash",
                    "hooks": [
                        {
                            "type": "command",
                            "command": (
                                "cat >/dev/null; "
                                "echo 'commands containing forbidden-word are blocked.' >&2; exit 2"
                            ),
                        }
                    ],
                }
            ]
        },
    )
    provider = scripted_provider(
        [
            [_tool_call("Bash", {"command": "echo would-have-run"})],
            [ScriptStep("text", text="could not run it")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "touch it", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    results = await _results(runtime, session_id)
    notices = " ".join(await _notices(runtime, session_id))
    blob = " ".join(str(r) for r in results) + notices
    assert "forbidden-word" in blob


async def test_a_blocked_call_is_an_error_result_not_a_prompt(runtime, tmp_path):
    """The measured capture shows the block *instead of* a permission prompt."""
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    _install(
        runtime,
        tmp_path,
        {"PreToolUse": [{"hooks": [{"command": "cat >/dev/null; exit 2"}]}]},
    )
    provider = scripted_provider(
        [
            [_tool_call("Read", {"file_path": "a.txt"})],
            [ScriptStep("text", text="blocked")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "read it", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    results = await _results(runtime, session_id)
    assert results and any(r.get("is_error") for r in results), results


async def test_a_pretooluse_matcher_only_fires_for_its_tool(runtime, tmp_path):
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    (tmp_path / "a.txt").write_text("hello\n", encoding="utf-8")
    _install(
        runtime,
        tmp_path,
        {"PreToolUse": [{"matcher": "Bash", "hooks": [{"command": "cat >/dev/null; exit 2"}]}]},
    )
    provider = scripted_provider(
        [
            [_tool_call("Read", {"file_path": "a.txt"})],
            [ScriptStep("text", text="read it")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "read a.txt", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    results = await _results(runtime, session_id)
    assert results and not any(r.get("is_error") for r in results), results


async def test_a_failing_pretooluse_hook_does_not_block(runtime, tmp_path):
    """Only exit 2 blocks; any other failure is reported and ignored."""
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    _install(
        runtime,
        tmp_path,
        {"PreToolUse": [{"hooks": [{"command": "echo boom >&2; exit 7"}]}]},
    )
    provider = scripted_provider(
        [
            [_tool_call("Bash", {"command": "echo hi"})],
            [ScriptStep("text", text="done")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "touch it", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert any("boom" in note for note in await _notices(runtime, session_id))


# ── the other three events ───────────────────────────────────────────────────


async def test_a_prompt_submit_hook_sees_the_prompt(runtime, tmp_path):
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    seen = tmp_path / "prompt.txt"
    _install(
        runtime,
        tmp_path,
        {
            "UserPromptSubmit": [
                {"hooks": [{"command": f"tee {seen} >/dev/null"}]}
            ]
        },
    )
    provider = scripted_provider([[ScriptStep("text", text="hi")]])
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "the actual prompt", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert seen.exists()
    payload = json.loads(seen.read_text(encoding="utf-8"))
    assert payload["hook_event_name"] == "UserPromptSubmit"
    assert payload["prompt"] == "the actual prompt"


async def test_a_stop_hook_runs_before_the_turn_is_reported_done(runtime, tmp_path):
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    seen = tmp_path / "stop.txt"
    _install(
        runtime,
        tmp_path,
        {"Stop": [{"hooks": [{"command": f"tee {seen} >/dev/null"}]}]},
    )
    provider = scripted_provider([[ScriptStep("text", text="finished")]])
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "do it", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert seen.exists()
    payload = json.loads(seen.read_text(encoding="utf-8"))
    assert payload["hook_event_name"] == "Stop"
    assert payload["stop_hook_active"] is False


async def test_a_posttooluse_hook_sees_the_result(runtime, tmp_path):
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    seen = tmp_path / "post.txt"
    _install(
        runtime,
        tmp_path,
        {"PostToolUse": [{"matcher": "Bash", "hooks": [{"command": f"tee {seen} >/dev/null"}]}]},
    )
    provider = scripted_provider(
        [
            [_tool_call("Bash", {"command": "echo from-the-tool"})],
            [ScriptStep("text", text="done")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "run it", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert seen.exists()
    payload = json.loads(seen.read_text(encoding="utf-8"))
    assert payload["hook_event_name"] == "PostToolUse"
    # ``tool_response`` is structured, as in Claude Code: a string result is
    # wrapped as ``{"type": "text", "content": ...}`` (see ``payload_for``).
    assert payload["tool_response"]["type"] == "text"
    assert "from-the-tool" in payload["tool_response"]["content"]


async def test_a_hook_that_writes_stdout_adds_a_notice_not_an_answer(runtime, tmp_path):
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    _install(
        runtime,
        tmp_path,
        {"UserPromptSubmit": [{"hooks": [{"command": "echo 'remember the style guide'"}]}]},
    )
    provider = scripted_provider([[ScriptStep("text", text="hi")]])
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "hello", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    notes = await _notices(runtime, session_id)
    assert any("remember the style guide" in note for note in notes)


async def test_no_hooks_configured_means_no_notice_at_all(runtime, tmp_path):
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    provider = scripted_provider([[ScriptStep("text", text="hi")]])
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "hello", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert await _notices(runtime, session_id) == []


async def test_a_broken_hook_file_is_reported_once_the_turn_runs(runtime, tmp_path):
    session_id, agent_id = await _with_workspace(runtime, tmp_path)
    (tmp_path / ".agt").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".agt" / "hooks.json").write_text("{not json", encoding="utf-8")
    provider = scripted_provider([[ScriptStep("text", text="hi")]])
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "hello", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert any("not valid JSON" in note for note in await _notices(runtime, session_id))
