"""Agent definitions end to end: ``agents.definitions`` and ``agent.spawn``.

An agent definition is the difference between spawning a blank child called
whatever you typed and spawning *an agent that knows what it is*: the file at
``.agt/agents/<name>.md`` carries the metadata (name, description, default
model) and the body that becomes the subagent's system prompt. These tests
drive the real in-process runtime through the real IPC server, because every
promise the loader makes has to survive the trip through a route:

* the list route reports the definitions of the *session's* workspace, so the
  ``@`` popup and ``/agents`` see the files the user wrote;
* a workspace with no ``.agt/agents`` is an empty list, not an error;
* a definition that fails validation is named in ``diagnostics`` rather than
  vanishing from the list (a typo must not silently delete an agent type);
* ``agent.spawn`` records which definition the child came from, and only uses
  the definition's ``model``/``name`` as *defaults*;
* an unknown definition is refused instead of quietly spawning a blank agent;
* the definition body reaches the system prompt, and ``omitClaudeMd: true``
  keeps it while dropping the workspace instruction files.

The workspaces are built under ``tmp_path`` so nothing here depends on the
repository's own ``.agt/agents`` directory.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agt.ipc.client import RuntimeClient
from tests.fixtures.conftest import make_git_workspace, wait_for

REVIEWER_BODY = "You review code for correctness. Be specific and terse."
REVIEWER = """\
---
name: reviewer
description: Reviews a diff for correctness and style
model: sonnet
color: blue
---

You review code for correctness. Be specific and terse.
"""

HERMIT = """\
---
name: hermit
description: Works from the definition alone
omitClaudeMd: true
---

Only this body, no workspace instructions.
"""

# Missing `description`, which the reference makes required: the loader has to
# report it, not drop the file on the floor.
BROKEN = """\
---
name: broken
---

This definition has no description.
"""

WORKSPACE_INSTRUCTIONS = "WORKSPACE-INSTRUCTION-MARKER: always run the linter first.\n"


def _write_definition(workspace: Path, filename: str, text: str) -> Path:
    directory = workspace / ".agt" / "agents"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    path.write_text(text, encoding="utf-8")
    return path


def _write_workspace_instructions(workspace: Path) -> None:
    (workspace / "AGENTS.md").write_text(WORKSPACE_INSTRUCTIONS, encoding="utf-8")


async def _session_in(workspace: Path, client: RuntimeClient, name: str = "definitions") -> dict:
    """A session whose workspace is *workspace*, with its root agent launched."""
    await client.request("trust.set", {"workspace_path": str(workspace)})
    created = await client.request(
        "session.create", {"name": name, "workspace_path": str(workspace)}
    )
    session = created["session"]
    detail = await client.request("session.get", {"session_id": session["id"]})
    root = detail["agents"][0]

    async def ready() -> bool:
        row = await client.request("agent.get", {"agent_id": root["id"]})
        return row["agent"]["status"] in ("idle", "running")

    await wait_for(ready, timeout=20)
    return session


async def _agent_names(client: RuntimeClient, session_id: str) -> list[str]:
    listed = await client.request("agent.list", {"session_id": session_id})
    return [row["name"] for row in listed["agents"]]


# ── the list route ──────────────────────────────────────────────────────────
async def test_definitions_route_lists_a_sessions_project_definitions(client, tmp_path):
    """``agents.definitions`` is what ``/agents`` and the ``@`` popup read.

    The route takes a ``session_id`` and resolves the workspace from it: the
    user asked about *this session's* agent types, not about a path they would
    have to know. Getting the resolved value wrong here makes the whole
    feature invisible in the session that owns the files.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)
    session = await _session_in(workspace, client)

    found = await client.request("agents.definitions", {"session_id": session["id"]})

    assert [row["name"] for row in found["definitions"]] == ["reviewer"]
    row = found["definitions"][0]
    assert row["description"] == "Reviews a diff for correctness and style"
    assert row["model"] == "sonnet"
    assert row["source"] == "project"
    assert row["path"] == str(workspace / ".agt" / "agents" / "reviewer.md")
    assert found["diagnostics"] == []
    assert found["workspace"] == str(workspace)


async def test_definitions_route_accepts_an_explicit_workspace(client, tmp_path):
    """A definition belongs to a workspace, so the route can be asked directly.

    ``/agents`` on the landing page has a working directory but no session yet;
    passing ``workspace`` has to give the same answer as passing the session.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)

    found = await client.request("agents.definitions", {"workspace": str(workspace)})

    assert [row["name"] for row in found["definitions"]] == ["reviewer"]
    assert found["workspace"] == str(workspace)


async def test_definitions_route_is_empty_and_quiet_without_a_definition_dir(client, tmp_path):
    """No ``.agt/agents`` is the normal case, not a failure.

    Every project starts here. Raising, or reporting a diagnostic for the
    missing directory, would put an error in front of every new user.
    """
    workspace = make_git_workspace(tmp_path)
    session = await _session_in(workspace, client)

    found = await client.request("agents.definitions", {"session_id": session["id"]})

    assert found["definitions"] == []
    assert found["diagnostics"] == []


async def test_definitions_route_reports_a_broken_definition_in_diagnostics(client, tmp_path):
    """A definition missing ``description`` is named, not silently dropped.

    "My agent type disappeared" has to have an answer in the UI, and that
    answer is the diagnostics list — it is the only signal the user gets.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)
    broken_path = _write_definition(workspace, "broken.md", BROKEN)

    found = await client.request("agents.definitions", {"workspace": str(workspace)})

    # The good file still loads: one typo must not take the others down.
    assert [row["name"] for row in found["definitions"]] == ["reviewer"]
    assert len(found["diagnostics"]) == 1
    diagnostic = found["diagnostics"][0]
    assert str(broken_path) in diagnostic
    assert "description" in diagnostic


# ── spawning from a definition ──────────────────────────────────────────────
async def test_spawn_from_a_definition_records_it_and_takes_its_name_as_role(
    client, tmp_path
):
    """The child row remembers its definition, so its prompt can be rebuilt.

    ``definition`` (the file's name) survives a workspace move and is what the
    instruction loader looks up later; ``role`` is only the human-readable
    label, and the definition's name is the right default for it.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)
    session = await _session_in(workspace, client)
    detail = await client.request("session.get", {"session_id": session["id"]})
    root = detail["agents"][0]

    spawned = await client.request(
        "agent.spawn", {"parent_id": root["id"], "name": "review-1", "definition": "reviewer"}
    )
    row = (await client.request("agent.get", {"agent_id": spawned["agent"]["id"]}))["agent"]

    assert row["definition"] == "reviewer"
    assert row["role"] == "reviewer"
    assert row["name"] == "review-1"
    assert row["parent_id"] == root["id"]
    assert row["workspace_path"] == str(workspace)


async def test_a_definitions_model_is_only_a_default(client, tmp_path):
    """The definition's ``model`` fills a gap; the caller's choice wins.

    A definition is a template, and a template that overrode an explicit
    per-spawn model would make "run this agent on a bigger model once"
    impossible.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)
    session = await _session_in(workspace, client)
    detail = await client.request("session.get", {"session_id": session["id"]})
    root = detail["agents"][0]

    default_model = await client.request(
        "agent.spawn", {"parent_id": root["id"], "name": "defaulted", "definition": "reviewer"}
    )
    chosen_model = await client.request(
        "agent.spawn",
        {
            "parent_id": root["id"],
            "name": "explicit",
            "definition": "reviewer",
            "model": "opus",
        },
    )

    defaulted = (await client.request("agent.get", {"agent_id": default_model["agent"]["id"]}))["agent"]
    explicit = (await client.request("agent.get", {"agent_id": chosen_model["agent"]["id"]}))["agent"]
    assert defaulted["model"] == "sonnet"  # from the definition
    assert explicit["model"] == "opus"  # the caller overrode it
    assert explicit["definition"] == "reviewer"


async def test_an_unknown_definition_is_refused_and_spawns_nothing(client, tmp_path):
    """A typo'd ``--definition`` fails loudly and leaves no agent behind.

    Silently spawning a blank agent under a name nobody defined is the failure
    mode that costs a user an hour: the child exists, answers, and is not the
    agent they configured.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)
    session = await _session_in(workspace, client)
    detail = await client.request("session.get", {"session_id": session["id"]})
    root = detail["agents"][0]
    before = await _agent_names(client, session["id"])

    with pytest.raises(Exception) as excinfo:
        await client.request(
            "agent.spawn", {"parent_id": root["id"], "name": "ghost", "definition": "no-such-agent"}
        )

    error = excinfo.value
    assert ".agt/agents" in str(error)
    assert getattr(error, "code", "") == "NOT_FOUND"
    assert await _agent_names(client, session["id"]) == before


async def test_the_session_scoped_prompt_reaches_the_workspace(client, runtime, tmp_path):
    """The turn engine passes a ``session_id``, never a path — that must work.

    ``TurnEngine._build_request`` calls ``system_prompt(session_id=..., agent=...)``
    with no ``workspace``, because the session already names one. If resolving
    that session to a directory is wrong, a definition-spawned subagent runs
    with the base prompt only: it looks configured in ``/agents`` and behaves
    like a blank agent at runtime, which is the worst kind of silent failure.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)
    _write_workspace_instructions(workspace)
    session = await _session_in(workspace, client)
    detail = await client.request("session.get", {"session_id": session["id"]})
    root = detail["agents"][0]
    spawned = await client.request(
        "agent.spawn", {"parent_id": root["id"], "name": "review-1", "definition": "reviewer"}
    )
    row = (await client.request("agent.get", {"agent_id": spawned["agent"]["id"]}))["agent"]

    prompt = await runtime.instructions.system_prompt(session_id=session["id"], agent=row)

    assert REVIEWER_BODY in prompt
    assert WORKSPACE_INSTRUCTIONS.strip() in prompt


# ── the system prompt ───────────────────────────────────────────────────────
async def test_the_system_prompt_carries_the_definition_body(client, runtime, tmp_path):
    """The body is the whole point: it is what makes the child that agent.

    ``instructions.list`` builds the prompt without an agent (it describes the
    *session*), so the agent-scoped assembly is asserted on the loader itself,
    which is the same call the turn engine makes before every model request.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)
    _write_workspace_instructions(workspace)
    session = await _session_in(workspace, client)
    detail = await client.request("session.get", {"session_id": session["id"]})
    root = detail["agents"][0]
    spawned = await client.request(
        "agent.spawn", {"parent_id": root["id"], "name": "review-1", "definition": "reviewer"}
    )
    row = (await client.request("agent.get", {"agent_id": spawned["agent"]["id"]}))["agent"]

    prompt = await runtime.instructions.system_prompt(
        session_id=session["id"], agent=row, workspace=str(workspace)
    )

    assert "# Agent: reviewer" in prompt
    assert REVIEWER_BODY in prompt
    assert "Reviews a diff for correctness and style" in prompt
    # The workspace instructions still follow the definition, because the
    # definition did not ask to omit them.
    assert WORKSPACE_INSTRUCTIONS.strip() in prompt


async def test_omit_claude_md_drops_workspace_instructions_but_keeps_the_body(
    client, runtime, tmp_path
):
    """``omitClaudeMd: true`` is a real instruction, not decoration.

    A definition that exists to enforce its own rules ("you are this prompt and
    nothing else") is defeated by a workspace ``AGENTS.md`` riding along, so the
    flag has to remove those files *and* leave the definition body in place —
    removing both would be the same bug in the other direction.
    """
    workspace = make_git_workspace(tmp_path)
    _write_definition(workspace, "reviewer.md", REVIEWER)
    _write_definition(workspace, "hermit.md", HERMIT)
    _write_workspace_instructions(workspace)
    session = await _session_in(workspace, client)
    detail = await client.request("session.get", {"session_id": session["id"]})
    root = detail["agents"][0]
    spawned = await client.request(
        "agent.spawn", {"parent_id": root["id"], "name": "hermit", "definition": "hermit"}
    )
    row = (await client.request("agent.get", {"agent_id": spawned["agent"]["id"]}))["agent"]

    prompt = await runtime.instructions.system_prompt(
        session_id=session["id"], agent=row, workspace=str(workspace)
    )

    assert "Only this body, no workspace instructions." in prompt
    assert "# Agent: hermit" in prompt
    assert WORKSPACE_INSTRUCTIONS.strip() not in prompt
    # The listing follows the prompt: reporting instructions the model never
    # saw would make /context lie about the token budget.
    assert runtime.instructions.loaded == []
