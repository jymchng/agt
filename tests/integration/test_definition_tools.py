"""An agent has the tools that its definition gives it, inside what its parent has.

End to end: a definition file on disk, an agent started from it by each way
there is, a scripted model that calls a tool it was not given, and the agent's
own process asking for ``tool.execute``.
"""

from __future__ import annotations

import asyncio
import json
import os

import pytest

from agt.agents.definitions import Definition, load_definitions, parse_definition
from agt.agents.tool_limits import child_limits, for_recorded, layer_of, may_use, problems_of
from agt.exceptions import AgtError
from agt.providers.fake import ScriptStep, scripted_provider
from agt.turns.tools import BUILTIN_TOOLS
from tests.conftest import wait_for
from tests.integration.test_agent_authorization import _connect_as

ALL = set(BUILTIN_TOOLS)


def _define(workspace, name: str, *lines: str) -> None:
    folder = workspace / ".agt" / "agents"
    folder.mkdir(parents=True, exist_ok=True)
    text = "\n".join(("---", f"name: {name}", "description: d", *lines, "---", f"You are {name}."))
    (folder / f"{name}.md").write_text(text)


@pytest.fixture
async def session(runtime, tmp_path) -> dict:
    """A session in a workspace, where nothing asks for permission."""
    workspace = tmp_path / "ws"
    workspace.mkdir()
    row = await runtime.workspaces.register(workspace)
    created = await runtime.sessions.create("s", workspace_id=row["id"])
    await runtime.modes.set(created["id"], "bypassPermissions")
    return {**created, "path": workspace}


async def _calls(runtime, session_id: str, agent_id: str | None, *calls: tuple[str, dict]):
    """A turn of the agent in which the model makes *calls*: (offered tools, system prompt, results)."""
    provider = scripted_provider(
        [
            [ScriptStep("tool_use", name=name, input=args) for name, args in calls],
            [ScriptStep("text", text="done")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    turn = await runtime.turn_engine.submit(session_id, "go", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)
    items = await runtime.items.list(session_id)
    results = [row["content"] for row in items if row["kind"] == "tool_result" and row["turn_id"] == turn["id"]]
    request = provider.calls[0]
    return {tool.name for tool in request.tools}, request.system, results


# ── by each way an agent starts ──────────────────────────────────────────────
async def test_a_spawned_agent_does_not_get_a_tool_it_was_not_given(runtime, session):
    _define(session["path"], "reader", "tools: Read, Grep")
    agent = await runtime.orchestrator.spawn_subagent(session["root_agent_id"], "r", definition="reader")
    call = ("Bash", {"command": f"touch {session['path'] / 'ran'}"})
    offered, _system, results = await _calls(runtime, session["id"], agent["id"], call)
    assert offered == {"Read", "Grep"}
    assert "you do not have the tool 'Bash'" in results[0] and "Read, Grep" in results[0]
    assert not (session["path"] / "ran").exists()


async def test_its_own_process_does_not_get_it_either(runtime, client, session):
    _define(session["path"], "reader", "tools: Read, Glob")
    (session["path"] / "note").write_text("text")
    agent = await runtime.orchestrator.spawn_subagent(session["root_agent_id"], "r", definition="reader")
    process = await _connect_as(runtime, agent["id"], pid=os.getpid())
    try:
        for tool, args in (
            ("exec", {"argv": ["touch", "ran"]}),
            ("write_file", {"path": "ran", "content": "x"}),
            ("delete_file", {"path": "note"}),
        ):
            with pytest.raises(AgtError, match="does not have the tool") as refused:
                await process.request("tool.execute", {"tool": tool, "args": args})
            assert refused.value.code == "PERMISSION_DENIED"
        assert not (await client.request("permission.pending"))["requests"]
        read = await process.request("tool.execute", {"tool": "read_file", "args": {"path": "note"}})
        assert read["content"] == "text"
        assert (await process.request("tool.execute", {"tool": "list_files", "args": {}}))["entries"]
    finally:
        await process.close()
    assert not (session["path"] / "ran").exists() and (session["path"] / "note").exists()


async def test_the_task_tool_starts_what_its_type_names(runtime, session):
    _define(session["path"], "reader", "tools: Read")
    task = {"description": "d", "prompt": "p", "subagent_type": "reader"}
    provider = scripted_provider(
        [
            [ScriptStep("tool_use", name="Task", input=task)],
            [ScriptStep("tool_use", name="Bash", input={"command": "true"})],  # the child's model
            [ScriptStep("text", text="child done")],
            [ScriptStep("text", text="done")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session["id"], "go")
    await runtime.turn_engine.wait_idle(session["id"])
    [child] = await runtime.delegation.children(session["id"])
    request = provider.calls[1]
    assert {tool.name for tool in request.tools} == {"Read"} and "You are reader." in request.system
    [result] = [row for row in await runtime.items.list(child["id"]) if row["kind"] == "tool_result"]
    assert "you do not have the tool 'Bash'" in result["content"]


async def test_the_task_tool_refuses_a_type_nobody_defined(runtime, session):
    _define(session["path"], "reader", "tools: Read")
    _offered, _system, results = await _calls(
        runtime, session["id"], None, ("Task", {"subagent_type": "raeder", "description": "d", "prompt": "p"})
    )
    assert "no subagent type 'raeder'" in results[0] and "reader" in results[0]
    assert await runtime.delegation.children(session["id"]) == []


async def test_a_child_has_at_most_what_its_parent_has(runtime, session):
    _define(session["path"], "reader", "tools: Read, Grep, Task")
    _define(session["path"], "writer", "tools: Read, Write, Bash")
    spawn = runtime.orchestrator.spawn_subagent
    parent = await spawn(session["root_agent_id"], "r", definition="reader")
    blank = await spawn(parent["id"], "blank")
    writer = await spawn(parent["id"], "w", definition="writer")
    assert {tool for tool in ALL if may_use(blank, tool)} == {"Read", "Grep", "Task"}
    assert {tool for tool in ALL if may_use(writer, tool)} == {"Read"}
    record = await runtime.delegation.run(
        parent_agent_id=parent["id"], session_id=session["id"], prompt="x", background=True
    )
    [root] = await runtime.agents.list(record["child_session_id"])
    assert {tool for tool in ALL if may_use(root, tool)} == {"Read", "Grep", "Task"}


async def test_a_role_that_is_a_definition_has_its_limits(runtime, session):
    _define(session["path"], "reader", "tools: Read")
    agent = await runtime.orchestrator.spawn_subagent(session["root_agent_id"], "r", role="reader")
    assert not may_use(agent, "Bash")


async def test_a_fork_and_a_resumed_session_keep_the_limits(runtime, session):
    _define(session["path"], "reader", "tools: Read")
    record = await runtime.delegation.run(
        parent_agent_id=session["root_agent_id"], session_id=session["id"], subagent_type="reader", prompt="x",
        background=True,
    )
    child = record["child_session_id"]
    fork = await runtime.sessions.fork(child)
    [root] = await runtime.agents.list(fork["id"])
    assert root["definition"] == "reader" and not may_use(root, "Bash") and may_use(root, "Read")
    [first] = await runtime.agents.list(child)
    await runtime.orchestrator.terminate_agent(first["id"])
    await runtime.orchestrator.resume_session(child)
    again = (await runtime.agents.list(child))[-1]
    assert again["id"] != first["id"] and not may_use(again, "Bash") and may_use(again, "Read")


# ── read once ────────────────────────────────────────────────────────────────
async def test_an_agent_does_not_widen_itself_through_its_file(runtime, session):
    _define(session["path"], "editor", "tools: Read, Write")
    agent = await runtime.orchestrator.spawn_subagent(session["root_agent_id"], "e", definition="editor")
    file = session["path"] / ".agt" / "agents" / "editor.md"
    wider = file.read_text().replace("Read, Write", "Read, Write, Bash")
    await _calls(runtime, session["id"], agent["id"], ("Write", {"file_path": str(file), "content": wider}))
    assert "Bash" in file.read_text()
    offered, _system, results = await _calls(runtime, session["id"], agent["id"], ("Bash", {"command": "true"}))
    assert offered == {"Read", "Write"} and "you do not have" in results[0]
    file.unlink()
    assert (await _calls(runtime, session["id"], agent["id"], ("Read", {"file_path": "x"})))[0] == {"Read", "Write"}


async def test_agents_from_before_get_their_limits_when_the_daemon_starts(runtime, session):
    _define(session["path"], "reader", "tools: Read")
    spawn = runtime.orchestrator.spawn_subagent
    kept = await spawn(session["root_agent_id"], "a", definition="reader")
    child = await spawn(kept["id"], "b")
    _define(session["path"], "lost", "tools: Read, Bash")
    lost = await spawn(session["root_agent_id"], "c", definition="lost")
    (session["path"] / ".agt" / "agents" / "lost.md").unlink()
    await runtime.db.execute("UPDATE agents SET tools = NULL")
    assert not may_use(await runtime.agents.get(kept["id"]), "Read")  # nothing, until it is known
    await runtime.agents.record_tool_limits()
    for agent, has in ((kept, {"Read"}), (child, {"Read"}), (lost, set())):
        row = await runtime.agents.get(agent["id"])
        assert {tool for tool in ALL if may_use(row, tool)} == has
    root = await runtime.agents.get(session["root_agent_id"])
    assert root["tools"] is None and may_use(root, "Bash")
    offered, _system, results = await _calls(runtime, session["id"], lost["id"], ("Bash", {"command": "true"}))
    assert offered == set() and "definition 'lost' is gone" in results[0]


# ── a plugin may widen ───────────────────────────────────────────────────────
async def test_a_plugin_may_give_more(runtime, session, plugin):
    _define(session["path"], "reader", "tools: Read")
    agent = await runtime.orchestrator.spawn_subagent(session["root_agent_id"], "r", definition="reader")

    def more(allowed, *, agent, tool):
        return allowed or tool == "Bash"

    plugin(lambda api: api.filter("agent.tool_allowed", more))
    offered, _system, results = await _calls(runtime, session["id"], agent["id"], ("Bash", {"command": "echo hi"}))
    assert offered == {"Read", "Bash"} and "hi" in results[0]


async def test_the_tools_filter_still_adds_one(runtime, session, plugin):
    _define(session["path"], "reader", "tools: Read")
    agent = await runtime.orchestrator.spawn_subagent(session["root_agent_id"], "r", definition="reader")
    plugin(lambda api: api.filter("turn.tools", lambda specs, **_: [*specs, BUILTIN_TOOLS["Bash"]]))
    offered, _system, results = await _calls(runtime, session["id"], agent["id"], ("Bash", {"command": "echo hi"}))
    assert offered == {"Read", "Bash"} and "hi" in results[0]


# ── what a definition may say ────────────────────────────────────────────────
def _parsed(*lines: str) -> Definition:
    text = "\n".join(("---", "name: x", "description: d", *lines, "---", "body"))
    definition, _problem = parse_definition(text, path="x.md")
    assert definition is not None
    return definition


@pytest.mark.parametrize(
    ("lines", "has", "says"),
    [
        ((), ALL, None),
        (("tools: Read, Grep",), {"Read", "Grep"}, None),
        (("tools: [Read, 'Grep']",), {"Read", "Grep"}, None),
        (("tools:", "  - Read", "  - Grep"), {"Read", "Grep"}, None),
        (('tools: "*"',), ALL, None),
        (("tools: Read, Agent",), {"Read", "Task"}, None),
        (("tools:",), set(), "empty"),
        (("tools: []",), set(), "empty"),
        (("tools: Bash(git *), Read",), {"Read"}, "whole tools only"),
        (("tools: Agent(worker, researcher), Read",), {"Read"}, "whole tools only"),
        (("tools: Read Grep",), set(), "whole tools only"),
        (("tools: Read, WebSearch",), {"Read"}, "does not have"),
        (("tools: mcp__github__*, Read",), {"Read"}, "does not have"),
        (("disallowedTools: Write, Edit",), ALL - {"Write", "Edit"}, None),
        (("disallowedTools: Bash",), ALL - {"Bash", "Monitor"}, None),
        (("disallowedTools: Bash(rm *)",), ALL - {"Bash", "Monitor"}, None),
        (("disallowedTools: Bash(rm, Write",), ALL - {"Bash", "Monitor", "Write"}, None),
        (("disallowedTools: bash",), ALL - {"Bash", "Monitor"}, None),
        (("disallowedTools: '*'",), set(), None),
        (("disallowedTools: Bsah",), ALL, "does not have"),
        (("tools: Read, Bash", "disallowedTools: Bash"), {"Read"}, None),
    ],
)
def test_the_forms_of_the_two_lists(lines, has, says):
    definition = _parsed(*lines)
    agent = {"tools": child_limits(None, definition)}
    assert {tool for tool in ALL if may_use(agent, tool)} == has
    problems = " ".join(problems_of(definition))
    assert (says in problems) if says else not problems


def test_mcp_names_stand_for_a_server(plugin):
    from agt.turns.tools import ToolSpecEntry

    async def run(args, ctx):
        raise AssertionError

    for name in ("mcp__github__search", "mcp__githubber__x"):
        entry = ToolSpecEntry(name=name, description="", input_schema={}, category=None, handler=run)
        plugin(lambda api, name=name, entry=entry: api.registry("tools").add(name, entry), name=name)
    for written in ("mcp__github", "mcp__github__*"):
        agent = {"tools": child_limits(None, _parsed(f"tools: {written}"))}
        assert may_use(agent, "mcp__github__search")
        assert not may_use(agent, "mcp__githubber__x") and not may_use(agent, "Bash")
        agent = {"tools": child_limits(None, _parsed(f"disallowedTools: {written}"))}
        assert not may_use(agent, "mcp__github__search") and may_use(agent, "Bash")


def test_the_diagnostics_name_what_is_not_enforced(tmp_path):
    _define(tmp_path, "git", "tools: Bash(git *)")
    found = load_definitions(str(tmp_path))
    assert any("git.md" in text and "Bash(git *)" in text for text in found.diagnostics)


@pytest.mark.parametrize("stored", ["{", "[1]", "3", '{"layers": 1}', '{"layers": [{"allow": "Bash"}]}', '{"x": 1}'])
def test_limits_that_cannot_be_read_are_no_tools(stored):
    assert not any(may_use({"tools": stored}, tool) for tool in ALL)
    assert not any(may_use({"tools": child_limits({"tools": stored}, None)}, tool) for tool in ALL)


def test_a_definition_from_a_plugin_without_lists_limits_nothing():
    assert layer_of(Definition(name="x")) is None
    assert layer_of(Definition(name="x", tools=None, disallowed_tools=None)) is None  # ty: ignore
    assert json.loads(child_limits(None, Definition(name="x")) or "") == {"layers": []}
    assert child_limits(None, None) is None
    assert for_recorded([{"id": "a", "definition": None, "tools": None}], load_definitions) == {}


# ── an agent that has gone ───────────────────────────────────────────────────
async def test_the_question_of_an_agent_that_has_gone_is_taken_back(runtime, client, session):
    process = await _connect_as(runtime, session["root_agent_id"], pid=os.getpid())
    call = asyncio.create_task(process.request("tool.execute", {"tool": "exec", "args": {"argv": ["true"]}}))

    async def pending() -> list:
        return (await client.request("permission.pending"))["requests"]

    await wait_for(pending, interval=0.02)
    [asked] = await pending()
    await process.close()
    with pytest.raises(ConnectionError):
        await call

    async def none_left() -> bool:
        return not await pending()

    await wait_for(none_left, interval=0.02)
    with pytest.raises(AgtError, match="already"):
        await client.request("permission.respond", {"request_id": asked["id"], "approve": True})


async def test_an_agent_that_reported_failure_does_not_stay(runtime, session, plugin):
    plugin(lambda api: api.registry("limits").add("agent.reap_grace", 0.05))
    agent_id = session["root_agent_id"]
    await runtime.orchestrator.handle_agent_failed(agent_id, "x")
    await wait_for(lambda: runtime.supervisor.get_by_agent(agent_id).status.value == "stopped", interval=0.05)
    assert (await runtime.agents.get(agent_id))["status"] == "failed"
