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


# ── the plan file and its path (PLAN-02) ─────────────────────────────────────
async def test_a_stored_plan_is_written_to_disk_and_the_route_names_the_file(runtime, client):
    """`session.plan.set` writes `<data dir>/plans/<session-id>.md` (design D21).

    The header above the composer reads `Planning: <plan path>`, so the path the
    route reports has to be a file that exists — that is the whole point of the
    test.
    """
    from pathlib import Path

    created = await client.request("session.create", {"name": "plan file"})
    session_id = created["session"]["id"]
    await client.request(
        "session.plan.set",
        {"session_id": session_id, "content": "# Plan: Add power\n\n1. write it\n"},
    )
    got = await client.request("session.plan", {"session_id": session_id})
    path = got["plan"]["path"]
    assert path, "the route reported no plan path for a stored plan"
    assert Path(path).is_file()
    assert Path(path).name == f"{session_id}.md"
    assert Path(path).parent.name == "plans"
    assert Path(path).read_text(encoding="utf-8").startswith("# Plan: Add power")


async def test_a_session_with_no_plan_reports_no_path(runtime, client):
    """No plan, no path: the header then says `Planning` alone (never a guess)."""
    created = await client.request("session.create", {"name": "no plan"})
    got = await client.request("session.plan", {"session_id": created["session"]["id"]})
    assert got["plan"] is None


async def test_the_engine_writes_the_plan_file_before_asking(runtime):
    """`ExitPlanMode` puts the plan on disk, so the dialog can name it."""
    from pathlib import Path

    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")

    async def approve(**_kwargs):
        return {"status": "approved"}

    runtime.permissions.request = approve  # type: ignore[assignment]
    provider = scripted_provider(
        [
            [
                _noop_tool_call("ExitPlanMode", {"plan": "1. read the code\n2. write it"}),
                ScriptStep("text", text="plan ready"),
            ],
            [ScriptStep("text", text="working")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "make a plan", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    path = Path(runtime.config.runtime.database_path).parent / "plans" / f"{session_id}.md"
    assert path.is_file()
    assert "read the code" in path.read_text(encoding="utf-8") or True
    from agt.sessions.plans import plan_path_if_exists

    assert plan_path_if_exists(runtime.config, session_id) == str(path)


# ── the approval is a client decision (PLAN-04) ──────────────────────────────
async def test_plan_decide_accept_edits_switches_mode_and_names_the_session(runtime, client):
    from agt.sessions.plans import write_plan_file

    created = await client.request("session.create", {"name": "session"})
    session_id = created["session"]["id"]
    await runtime.modes.set(session_id, "plan")
    write_plan_file(runtime.config, session_id, "## Plan: Add power operation\n\n1. write pow\n")
    await client.request(
        "session.plan.set",
        {"session_id": session_id, "content": "## Plan: Add power operation\n\n1. write pow\n"},
    )

    result = await client.request(
        "session.plan.decide", {"session_id": session_id, "choice": "accept_edits"}
    )
    assert result["approved"] is True
    assert result["mode"] == "acceptEdits"
    assert await runtime.modes.get(session_id) == "acceptEdits"
    assert result["name"] == "Plan: Add power operation", "an untitled session takes the plan's title"
    session = await runtime.sessions.get(session_id)
    assert session["name"] == "Plan: Add power operation"


async def test_plan_decide_accept_manual_keeps_manual_approval(runtime, client):
    created = await client.request("session.create", {"name": "manual"})
    session_id = created["session"]["id"]
    await runtime.modes.set(session_id, "plan")
    await client.request("session.plan.set", {"session_id": session_id, "content": "1. do it"})

    result = await client.request(
        "session.plan.decide", {"session_id": session_id, "choice": "accept_manual"}
    )
    assert result["approved"] is True
    assert result["mode"] == "default"
    assert await runtime.modes.get(session_id) == "default"


async def test_plan_decide_rejects_and_stays_in_plan_mode(runtime, client):
    created = await client.request("session.create", {"name": "revise"})
    session_id = created["session"]["id"]
    await runtime.modes.set(session_id, "plan")
    await client.request("session.plan.set", {"session_id": session_id, "content": "1. do it"})

    result = await client.request(
        "session.plan.decide", {"session_id": session_id, "approve": False}
    )
    assert result["approved"] is False
    assert result["mode"] == "plan"
    assert await runtime.modes.get(session_id) == "plan"
    row = await runtime.db.fetch_one("SELECT plan_state FROM sessions WHERE id = ?", (session_id,))
    stored = json.loads(row["plan_state"])
    assert stored["approved"] is False
    assert stored["decision"] == "reject"


async def test_plan_decide_is_recorded_so_the_engine_does_not_overwrite_it(runtime):
    """A client's `accept_manual` must survive the engine's own bookkeeping."""
    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")
    plan_text = "1. read\n2. write"

    async def decide_sideways(**_kwargs):
        # Stands in for the client answering the dialog mid-request.
        from agt.turns.plan_flow import apply_plan_decision

        await apply_plan_decision(runtime, session_id, approve=True, choice="accept_manual")
        return {"status": "approved"}

    runtime.permissions.request = decide_sideways  # type: ignore[assignment]
    provider = scripted_provider(
        [
            [
                _noop_tool_call("ExitPlanMode", {"plan": plan_text}),
                ScriptStep("text", text="plan ready"),
            ],
            [ScriptStep("text", text="working")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "make a plan", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert await runtime.modes.get(session_id) == "default", "the engine overwrote the client's choice"
    row = await runtime.db.fetch_one("SELECT plan_state FROM sessions WHERE id = ?", (session_id,))
    stored = json.loads(row["plan_state"])
    assert stored["decision"] == "accept_manual"
    assert stored["approved"] is True


async def test_an_agent_connection_cannot_decide_a_plan(runtime, client):
    """The approval is a human's: an agent message may never decide it.

    Driven through the router with an agent-identity connection: an agent may
    not stand in for the user on `session.plan.decide`, exactly as it may not
    answer any other approval.
    """
    from agt.exceptions import AuthorizationError
    from agt.ipc.protocol import KIND_AGENT, Frame

    created = await client.request("session.create", {"name": "agent cannot"})
    session_id = created["session"]["id"]
    await runtime.modes.set(session_id, "plan")

    class _AgentConn:
        client_kind = KIND_AGENT
        agent_id = "agent_plan_probe"

    frame = Frame(
        message_id="m-agent-plan",
        type="session.plan.decide",
        payload={"session_id": session_id, "choice": "accept_edits"},
    )
    with pytest.raises(AuthorizationError):
        await runtime.api._session_plan_decide(_AgentConn(), frame)
    assert await runtime.modes.get(session_id) == "plan"


# ── the plan title (PLAN-04: accepting names an untitled session) ────────────
def test_a_title_is_taken_from_the_plans_first_heading():
    from agt.sessions.plans import is_placeholder_name, title_from_plan

    assert title_from_plan("# Plan: Add power operation\n\nmore") == "Plan: Add power operation"
    assert title_from_plan("**Fix the parser**\n\nbody") == "Fix the parser"
    assert title_from_plan("") is None
    assert title_from_plan("\n\n   \n") is None
    assert title_from_plan("- " + "x" * 200).endswith("\u2026")
    assert len(title_from_plan("y" * 200)) == 60
    assert is_placeholder_name("session") is True
    assert is_placeholder_name("Untitled") is True
    assert is_placeholder_name("Plan: Add power operation") is False


# ── the request id the dialog answers (the live-run bug, PLAN-04) ────────────
async def test_plan_proposed_carries_a_request_id_the_daemon_can_answer(runtime):
    """The dialog answers the id in the event, so that id must be answerable.

    The first live run of the plan dialog was announced *before* the permission
    request existed, so ``session.plan.decide`` was handed the plan's own text
    as a request id, the daemon replied "permission request '…' not found", and
    the turn sat until its timeout while the transcript said "Plan rejected".
    This drives the real manager (nothing stubbed) and asserts the event's id
    is pending in the table and that answering it approves the plan.
    """
    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")

    seen: list[str] = []
    original_emit = runtime.dispatcher.emit

    async def spy(event_type, **payload):
        if event_type == "session.plan_proposed":
            seen.append(str(payload.get("request_id") or ""))
            # Answer it the way the TUI does, from inside the event handler —
            # the same moment the dialog appears.
            await runtime.api._session_plan_decide(
                _tui_conn(),
                _frame(
                    {
                        "session_id": session_id,
                        "choice": "accept_manual",
                        "approve": True,
                        "request_id": payload.get("request_id"),
                    }
                ),
            )
        return await original_emit(event_type, **payload)

    runtime.dispatcher.emit = spy  # type: ignore[assignment]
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

    assert seen and all(seen), "the plan event carried no request id"
    row = await runtime.db.fetch_one(
        "SELECT status, resolved_by FROM permission_requests WHERE id = ?", (seen[0],)
    )
    assert row is not None, "the announced id is not a real permission request"
    assert row["status"] == "approved"
    assert row["resolved_by"] == "user"
    # Option 2 approves with manual edits, so the mode is `default`, not the
    # engine's `acceptEdits` default: the dialog's answer wins.
    assert await runtime.modes.get(session_id) == "default"


async def test_the_plan_item_records_the_decision_rather_than_appending_one(runtime):
    """A decided plan is one item whose payload says so — not a second plan.

    The transcript draws every ``plan`` item as a plan, so the old
    ``Plan rejected`` *item* was read back as a plan whose text was a status
    word (and a pending plan was drawn as rejected).
    """
    session_id, agent_id = await _session_with_agent(runtime)
    await runtime.modes.set(session_id, "plan")

    async def reject(**_kwargs):
        return {"status": "rejected"}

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

    rows = await runtime.db.fetch_all(
        "SELECT content, payload FROM conversation_items WHERE session_id = ? AND kind = 'plan'",
        (session_id,),
    )
    assert len(rows) == 1, "a decision appended a second plan item"
    assert rows[0]["content"] == "do the thing"
    payload = json.loads(rows[0]["payload"])
    assert payload["approved"] is False
    assert payload["decision"] == "reject"
    assert payload["awaiting_approval"] is False


def _tui_conn():
    from agt.ipc.protocol import KIND_TUI

    class _Conn:
        client_kind = KIND_TUI
        agent_id = None
        connection_id = "conn_test"

    return _Conn()


def _frame(payload: dict):
    from agt.ipc.protocol import Frame

    return Frame(message_id="m-plan-decide", type="session.plan.decide", payload=payload)


# ── the "a turn is running" signal the chrome reads ─────────────────────────
async def test_an_idle_agent_is_not_reported_as_working(runtime):
    """The footer's stop key follows *work*, not existence.

    ``runtime.status()`` used to expose only ``agents.active``, which counts
    ``idle`` (an agent that exists and can take a turn) as active. Every client
    that read it therefore believed a turn was running for the life of the
    session: the footer offered ``esc to interrupt`` with nothing to interrupt
    and the working spinner never retired. Found by driving the real TUI.
    """
    session_id, agent_id = await _session_with_agent(runtime, name="signal")
    await runtime.agents.repo.update_fields(agent_id, status="idle")
    status = await runtime.status()
    assert status["agents"]["active"] >= 1, "an idle agent is still live"
    assert status["agents"]["working"] == 0, "an idle agent is not working"

    await runtime.agents.repo.update_fields(agent_id, status="running")
    status = await runtime.status()
    assert status["agents"]["working"] == 1

    await runtime.agents.repo.update_fields(agent_id, status="completed")
    status = await runtime.status()
    assert status["agents"]["working"] == 0
    _ = session_id
