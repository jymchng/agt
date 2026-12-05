"""``model.get`` / ``model.list`` / ``model.set`` / ``effort.set`` over IPC (CMD-06).

The routes are what the picker and ``/model`` actually speak, so they are driven
through the real client against the real daemon — a route that only works
in-process would leave the TUI unable to switch at all.
"""

from __future__ import annotations

import pytest

from agt.exceptions import AgtError


async def _session(runtime, client, name="model-routes") -> str:
    session = await runtime.sessions.create(name)
    return session["id"]


async def test_model_get_reports_the_catalogue_and_the_current_choice(runtime, client):
    session_id = await _session(runtime, client)
    state = await client.request("model.get", {"session_id": session_id})
    assert state["current"]["model"] == runtime.config.model.name
    assert state["current"]["effort"] == "auto"
    assert state["models"][0]["name"] == runtime.config.model.name
    assert "low" in state["levels"] and state["auto"] == "auto"
    assert state["conversation"]["items"] == 0
    assert state["default"] == {"model": None, "effort": None}


async def test_model_list_is_the_catalogue_alone(runtime, client):
    listed = await client.request("model.list", {})
    assert next(entry["name"] for entry in listed["models"]) == runtime.config.model.name


async def test_model_set_session_scope_changes_this_session_only(runtime, client):
    first = await _session(runtime, client, "model-ipc-a")
    second = await _session(runtime, client, "model-ipc-b")
    other = "ipc-model"
    runtime.config.model.available = [other]
    answer = await client.request(
        "model.set", {"session_id": first, "model": other, "scope": "session"}
    )
    assert answer["current"]["model"] == other
    assert answer["scope"] == "session"
    assert answer["changed"]["model"] is True
    # The neighbour is untouched, and the saved default did not move.
    neighbour = await client.request("model.get", {"session_id": second})
    assert neighbour["current"]["model"] == runtime.config.model.name
    assert neighbour["default"]["model"] is None


async def test_model_set_user_scope_is_the_default_for_new_sessions(runtime, client):
    session_id = await _session(runtime, client, "model-ipc-user")
    answer = await client.request(
        "model.set",
        {
            "session_id": session_id,
            "model": runtime.config.model.name,
            "effort": "max",
            "scope": "user",
        },
    )
    assert answer["scope"] == "user"
    assert answer["current"]["effort"] == "max"
    state = await client.request("model.get", {})
    assert state["default"]["effort"] == "max"


async def test_effort_set_changes_the_level_at_session_scope(runtime, client):
    session_id = await _session(runtime, client, "effort-ipc")
    answer = await client.request(
        "effort.set", {"session_id": session_id, "effort": "xhigh", "scope": "session"}
    )
    assert answer["current"]["effort"] == "xhigh"
    assert answer["current"]["source"]["effort"] == "session"
    state = await client.request("model.get", {"session_id": session_id})
    assert state["current"]["effort"] == "xhigh"


async def test_unknown_model_is_refused_over_ipc(runtime, client):
    session_id = await _session(runtime, client, "model-ipc-unknown")
    with pytest.raises(AgtError) as caught:
        await client.request(
            "model.set", {"session_id": session_id, "model": "nope", "scope": "session"}
        )
    assert "unknown model" in str(caught.value)


async def test_unknown_effort_is_refused_over_ipc(runtime, client):
    session_id = await _session(runtime, client, "effort-ipc-unknown")
    with pytest.raises(AgtError) as caught:
        await client.request("effort.set", {"session_id": session_id, "effort": "turbo"})
    assert "unknown effort level" in str(caught.value)


async def test_model_set_needs_something_to_set(runtime, client):
    session_id = await _session(runtime, client, "model-ipc-empty")
    with pytest.raises(AgtError):
        await client.request("model.set", {"session_id": session_id, "scope": "session"})


async def test_the_capability_list_advertises_the_model_routes(client):
    """A stale daemon is diagnosable: the TUI asks ``runtime.capabilities``."""
    capabilities = await client.request("runtime.capabilities", {})
    for route in ("model.get", "model.list", "model.set", "effort.set"):
        assert route in capabilities["methods"]
