"""Plan mode (WP1): the read-only allow-list, ExitPlanMode and the approval flow.

The engine is driven through a scripted provider so the whole
model → tool → permission path is real: only the model is fake.
"""

from __future__ import annotations

import json

import pytest

from agt.providers.fake import ScriptStep, scripted_provider
from agt.turns.tools import BUILTIN_TOOLS, is_read_only_command


async def _session_with_agent(runtime, name="plan"):
    session = await runtime.sessions.create(name)
    agent = await runtime.db.fetch_one(
        "SELECT * FROM agents WHERE session_id = ? LIMIT 1", (session["id"],)
    )
    if agent is None:
        detail = await runtime.orchestrator.spawn_root(await runtime.sessions.get(session["id"]))
        agent = detail
    return session["id"], agent["id"]


def _noop_tool_call(name: str, args: dict) -> ScriptStep:
    return ScriptStep("tool_use", name=name, input=args)


# ── the classifier ───────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    "command",
    [
        "ls",
        "ls -la",
        "cat README.md",
        "grep -rn todo src",
        "git status",
        "git diff HEAD~1",
        "git log --oneline -5",
        "find . -name '*.py'",
        "wc -l src/agt/cli.py",
        "pytest --collect-only",
    ],
)
def test_read_only_commands_are_allowed(command):
    assert is_read_only_command(command) is True


@pytest.mark.parametrize(
    "command",
    [
        "rm -rf build",
        "git commit -m 'x'",
        "git push",
        "echo hi > file.txt",
        "cat a | tee b",
        "ls && rm x",
        "ls; rm -rf /",
        "sudo apt install vim",
        "npm install",
        "pip install requests",
        "pytest -q",
        "chmod 777 file",
        "mv a b",
        "",
    ],
)
def test_mutating_commands_are_refused(command):
    assert is_read_only_command(command) is False


def test_exit_plan_mode_is_a_read_only_tool():
    entry = BUILTIN_TOOLS["ExitPlanMode"]
    assert entry.category is None
    assert entry.mutating is False


# ── engine enforcement ───────────────────────────────────────────────────────
async def test_plan_mode_allows_a_read_only_command(runtime):
    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")
    provider = scripted_provider(
        [
            [
                _noop_tool_call("Bash", {"command": "ls"}),
                ScriptStep("text", text="looked around"),
            ],
            [ScriptStep("text", text="done")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "what is here?", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    results = await runtime.db.fetch_all(
        "SELECT * FROM conversation_items WHERE session_id = ? AND kind = 'tool_result'",
        (session_id,),
    )
    assert results, "the read-only command produced no tool result"
    payload = json.loads(results[0]["payload"] or "{}")
    assert payload.get("is_error") is not True


async def test_plan_mode_refuses_a_write_and_names_exit_plan_mode(runtime):
    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")
    provider = scripted_provider(
        [
            [
                _noop_tool_call("Write", {"file_path": "new.txt", "content": "x"}),
                ScriptStep("text", text="cannot write"),
            ],
            [ScriptStep("text", text="done")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "write a file", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    results = await runtime.db.fetch_all(
        "SELECT * FROM conversation_items WHERE session_id = ? AND kind = 'tool_result'",
        (session_id,),
    )
    blob = " ".join(row["content"] or "" for row in results)
    assert "plan mode is read-only" in blob
    assert "ExitPlanMode" in blob


async def test_plan_mode_refuses_a_mutating_shell_command(runtime):
    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")
    provider = scripted_provider(
        [
            [
                _noop_tool_call("Bash", {"command": "rm -rf build"}),
                ScriptStep("text", text="cannot"),
            ],
            [ScriptStep("text", text="done")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "clean the build", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    results = await runtime.db.fetch_all(
        "SELECT * FROM conversation_items WHERE session_id = ? AND kind = 'tool_result'",
        (session_id,),
    )
    blob = " ".join(row["content"] or "" for row in results)
    assert "plan mode is read-only" in blob


async def test_approved_plan_leaves_plan_mode(runtime):
    """Approving ExitPlanMode records the plan and switches to acceptEdits."""
    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")

    async def approve(**_kwargs):
        return {"status": "approved"}

    runtime.permissions.request = approve  # type: ignore[assignment]
    provider = scripted_provider(
        [
            [
                _noop_tool_call("ExitPlanMode", {"plan": "1. read\n2. write"}),
                ScriptStep("text", text="plan ready"),
            ],
            [ScriptStep("text", text="working")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "make a plan", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert await runtime.modes.get(session_id) == "acceptEdits"
    row = await runtime.db.fetch_one(
        "SELECT plan_state FROM sessions WHERE id = ?", (session_id,)
    )
    plan = json.loads(row["plan_state"])
    assert plan["approved"] is True
    assert "read" in plan["content"]


async def test_rejected_plan_stays_in_plan_mode(runtime):
    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")

    async def reject(**_kwargs):
        return {"status": "denied"}

    runtime.permissions.request = reject  # type: ignore[assignment]
    provider = scripted_provider(
        [
            [
                _noop_tool_call("ExitPlanMode", {"plan": "do the thing"}),
                ScriptStep("text", text="plan ready"),
            ],
            [ScriptStep("text", text="revising")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "make a plan", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert await runtime.modes.get(session_id) == "plan"
    row = await runtime.db.fetch_one(
        "SELECT plan_state FROM sessions WHERE id = ?", (session_id,)
    )
    assert json.loads(row["plan_state"])["approved"] is False


async def test_exit_plan_mode_requires_plan_text(runtime):
    from agt.exceptions import ProtocolError
    from agt.turns.tools import get_tool

    entry = get_tool("ExitPlanMode")
    with pytest.raises(ProtocolError):
        await entry.handler({}, None)  # type: ignore[arg-type]
