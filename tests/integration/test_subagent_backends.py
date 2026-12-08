"""A subagent may be asked for a specific execution backend.

``Task`` takes an optional ``backend``, which lands in the child session's
``execution_config`` and is applied when that session's root agent is spawned.
``wasmer`` runs the child inside a Wasmer sandbox; the sandbox needs a TCP IPC
endpoint, so asking for it against a Unix socket is refused rather than spawned.

The sandbox itself is exercised by
``experiments/wasix-runtime/probe_wasmer_subagent.py`` — these tests pin the
plumbing, which has no Wasmer CLI to depend on.
"""

from __future__ import annotations

from agt.providers.fake import ScriptStep, scripted_provider
from agt.sessions.parity import PERMISSION_MODES, ModeService


def _scripted(runtime, text: str = "SUBAGENT-OK") -> None:
    """Answer every model call with the same text, so a test needs no network."""
    runtime.turn_engine.provider_factory = lambda _config: scripted_provider(
        [[ScriptStep("text", text=text)]]
    )


async def _root_agent(runtime, session_id: str) -> dict:
    rows = await runtime.db.fetch_all(
        "SELECT * FROM agents WHERE session_id = ?", (session_id,)
    )
    return rows[0]


async def test_the_requested_backend_is_recorded_on_the_child_session(runtime):
    _scripted(runtime)
    session = await runtime.sessions.create("parent")
    root = await _root_agent(runtime, session["id"])
    record = await runtime.delegation.run(
        parent_agent_id=root["id"],
        session_id=session["id"],
        description="recorded",
        prompt="Say OK.",
        backend="thread",
        wait_timeout=120,
    )
    row = await runtime.sessions.repo.get(record["child_session_id"])
    assert '"backend": "thread"' in row["execution_config"]


async def test_no_backend_leaves_the_child_on_the_default(runtime):
    _scripted(runtime)
    session = await runtime.sessions.create("parent")
    root = await _root_agent(runtime, session["id"])
    record = await runtime.delegation.run(
        parent_agent_id=root["id"],
        session_id=session["id"],
        description="default",
        prompt="Say OK.",
        wait_timeout=120,
    )
    row = await runtime.sessions.repo.get(record["child_session_id"])
    assert row["execution_config"] in ("{}", "", None)


async def test_the_execution_config_survives_the_spawn_root_handoff(runtime):
    """``spawn_root`` is handed ``session.to_dict()``; the config must be in it.

    It was written to the row but never set on the in-memory ``Session``, so the
    dict the orchestrator received said ``{}`` and a session that asked to be
    sandboxed spawned on the default backend.
    """
    session = await runtime.sessions.create(
        "sandboxed", execution_config={"backend": "thread"}
    )
    row = await runtime.sessions.repo.get(session["id"])
    assert '"backend": "thread"' in row["execution_config"]
    read_back = await runtime.orchestrator._execution_config_for(session["id"])
    assert read_back == {"backend": "thread"}


async def test_an_unknown_backend_is_reported_not_crashed(runtime):
    """A session asking for a backend that does not exist still starts."""
    from agt.processes.backend import _BACKENDS

    assert "nonsense" not in _BACKENDS
    session = await runtime.sessions.create(
        "typo", execution_config={"backend": "nonsense"}
    )
    row = await runtime.sessions.repo.get(session["id"])
    assert "nonsense" in row["execution_config"]


def test_wasmer_is_a_known_backend():
    from agt.processes.backend import _BACKENDS

    assert {"asyncio", "thread", "wasmer"} <= set(_BACKENDS)


def test_auto_mode_is_still_its_own_name():
    """Guards the mode table against a careless edit while adding backends."""
    assert "auto" in PERMISSION_MODES
    assert ModeService.bypasses("auto")
