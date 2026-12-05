"""The per-session model/effort service (CMD-06) — the daemon's own behaviour.

Driven against the real runtime (in-process, real SQLite), because the two
things that matter are durability and scope: a session's choice must survive a
restart, ``user`` scope must be the default for *new* sessions, and both must be
readable by the turn engine before every request.
"""

from __future__ import annotations

import pytest

from agt.exceptions import NotFoundError, ProtocolError
from agt.sessions.model_service import (
    EFFORT_AUTO,
    EFFORT_LEVELS,
    ModelService,
    effort_display,
    effort_thinking_budget,
    normalize_effort,
)


# ── the level vocabulary ─────────────────────────────────────────────────────
@pytest.mark.parametrize("level", [*EFFORT_LEVELS, EFFORT_AUTO])
def test_known_levels_normalize_to_themselves(level):
    assert normalize_effort(level) == level


@pytest.mark.parametrize(
    ("written", "canonical"),
    [("", EFFORT_AUTO), ("default", EFFORT_AUTO), ("MED", "medium"), ("x-high", "xhigh")],
)
def test_level_aliases(written, canonical):
    assert normalize_effort(written) == canonical


def test_unknown_level_is_rejected_with_the_levels():
    with pytest.raises(ProtocolError) as caught:
        normalize_effort("turbo")
    assert "turbo" in str(caught.value)
    assert caught.value.details["code"] == "unknown_effort"


def test_display_capitalisation_matches_the_picker():
    assert effort_display("xhigh") == "xHigh"
    assert effort_display("low") == "Low"
    assert effort_display(EFFORT_AUTO) == "Auto"


def test_each_level_maps_to_a_thinking_budget():
    """The level has to reach the wire, and a thinking budget is the one knob."""
    budgets = {level: effort_thinking_budget(level) for level in EFFORT_LEVELS}
    assert budgets["low"] is None  # thinking off
    assert budgets["high"] and budgets["high"] > (budgets["medium"] or 0)
    assert budgets["max"] == max(value or 0 for value in budgets.values())


def test_auto_uses_the_configured_budget():
    assert effort_thinking_budget(EFFORT_AUTO, configured=0) is None
    assert effort_thinking_budget(EFFORT_AUTO, configured=4096) == 4096


# ── resolution and scope ─────────────────────────────────────────────────────
async def test_a_session_with_no_choice_reports_the_configured_model(runtime):
    session = await runtime.sessions.create("model-default")
    current = await runtime.models.resolve(session["id"])
    assert current["model"] == runtime.config.model.name
    assert current["source"]["model"] == "config"
    assert current["effort"] == EFFORT_AUTO


async def test_session_scope_changes_only_that_session(runtime):
    first = await runtime.sessions.create("model-a")
    second = await runtime.sessions.create("model-b")
    await runtime.models.set(first["id"], model=runtime.config.model.name, scope="session")
    other = "second-model"
    await _declare_available(runtime, other)
    answer = await runtime.models.set(first["id"], model=other, effort="high", scope="session")
    assert answer["current"]["model"] == other
    assert answer["current"]["effort"] == "high"
    assert answer["changed"] == {"model": True, "effort": True}
    # The other session is untouched: the user default did not move.
    assert (await runtime.models.resolve(second["id"]))["model"] == runtime.config.model.name
    assert (await runtime.models.user_default())["model"] is None


async def test_session_choice_survives_a_new_service_instance(runtime):
    """Durability: the choice is a column, not an in-memory field."""
    session = await runtime.sessions.create("model-durable")
    other = "durable-model"
    await _declare_available(runtime, other)
    await runtime.models.set(session["id"], model=other, scope="session")
    fresh = ModelService(runtime.db, config_model=lambda: runtime.config.model)
    assert (await fresh.resolve(session["id"]))["model"] == other


async def test_user_scope_sets_the_default_for_new_sessions(runtime):
    session = await runtime.sessions.create("model-user")
    other = "user-default-model"
    await _declare_available(runtime, other)
    answer = await runtime.models.set(session["id"], model=other, scope="user")
    assert answer["scope"] == "user"
    default = await runtime.models.user_default()
    assert default["model"] == other
    # This session had no choice of its own, so it follows the new default...
    assert (await runtime.models.resolve(session["id"]))["model"] == other
    # ...and the next session starts on it with no extra call.
    later = await runtime.sessions.create("model-later")
    assert (await runtime.models.resolve(later["id"]))["model"] == other


async def test_a_session_choice_beats_the_user_default(runtime):
    session = await runtime.sessions.create("model-precedence")
    pinned = "pinned-model"
    preferred = "preferred-model"
    await _declare_available(runtime, pinned)
    await _declare_available(runtime, preferred)
    await runtime.models.set(session["id"], model=pinned, scope="session")
    await runtime.models.set(None, model=preferred, scope="user")
    current = await runtime.models.resolve(session["id"])
    assert current["model"] == pinned
    assert current["source"]["model"] == "session"


async def test_saving_the_default_also_applies_it_to_the_named_session(runtime):
    """Enter after ``s`` must not read as a no-op (found in the live TUI).

    The picker's Enter saves the default *and* uses it here; a session that had
    pinned an older model with ``s`` would otherwise keep it while the screen
    reported the save.
    """
    session = await runtime.sessions.create("model-enter-after-s")
    pinned = "pinned-first"
    saved = "saved-second"
    await _declare_available(runtime, pinned)
    await _declare_available(runtime, saved)
    await runtime.models.set(session["id"], model=pinned, scope="session")
    answer = await runtime.models.set(session["id"], model=saved, scope="user")
    assert answer["changed"]["model"] is True
    assert answer["current"]["model"] == saved
    assert (await runtime.models.user_default())["model"] == saved
    # The session's own column now holds the new model as well, not the stale pin.
    assert (await runtime.models.session_choice(session["id"]))["model"] == saved


async def test_saving_the_default_without_a_session_only_writes_the_default(runtime):
    """No session named: nothing to apply to, so only ``settings_values`` moves."""
    saved = "default-only"
    await _declare_available(runtime, saved)
    answer = await runtime.models.set(None, model=saved, scope="user")
    assert answer["current"]["model"] == saved
    assert (await runtime.models.user_default())["model"] == saved


async def test_effort_alone_can_be_set_at_either_scope(runtime):
    session = await runtime.sessions.create("effort-scope")
    await runtime.models.set(session["id"], effort="max", scope="session")
    assert (await runtime.models.resolve(session["id"]))["effort"] == "max"
    assert (await runtime.models.user_default())["effort"] is None
    await runtime.models.set(None, effort="low", scope="user")
    assert (await runtime.models.user_default())["effort"] == "low"


async def test_unknown_model_is_a_structured_error_naming_the_known_ones(runtime):
    session = await runtime.sessions.create("model-unknown")
    with pytest.raises(ProtocolError) as caught:
        await runtime.models.set(session["id"], model="not-a-model", scope="session")
    assert caught.value.details["code"] == "unknown_model"
    assert runtime.config.model.name in caught.value.details["known"]
    # Nothing was written: the session still resolves to the configured model.
    assert (await runtime.models.resolve(session["id"]))["model"] == runtime.config.model.name


async def test_session_scope_needs_a_session(runtime):
    with pytest.raises(ProtocolError):
        await runtime.models.set(None, model=runtime.config.model.name, scope="session")


async def test_unknown_scope_is_rejected(runtime):
    session = await runtime.sessions.create("model-scope")
    with pytest.raises(ProtocolError):
        await runtime.models.set(session["id"], model=runtime.config.model.name, scope="galaxy")


async def test_unknown_session_is_a_not_found(runtime):
    with pytest.raises(NotFoundError):
        await runtime.models.resolve("ses_nope")


async def test_a_change_emits_a_session_model_changed_event(runtime):
    events: list[dict] = []

    async def record(name, **payload):
        events.append({"name": name, **payload})

    session = await runtime.sessions.create("model-event")
    runtime.models.emitter = record
    await runtime.models.set(session["id"], effort="medium", scope="session")
    assert events and events[-1]["name"] == "session.model_changed"
    assert events[-1]["effort"] == "medium"
    assert events[-1]["session_id"] == session["id"]


# ── the catalogue ────────────────────────────────────────────────────────────
async def test_the_catalogue_names_the_configured_model_first_with_its_facts(runtime):
    runtime.config.model.context_window = 123_456
    runtime.config.model.input_price = 3.0
    runtime.config.model.output_price = 15.0
    entries = await runtime.models.catalogue()
    first = entries[0]
    assert first["name"] == runtime.config.model.name
    assert first["provider"] == "localhost:4000"
    assert first["context_window"] == 123_456
    assert first["input_price"] == 3.0 and first["output_price"] == 15.0


async def test_other_models_omit_facts_the_daemon_does_not_know(runtime):
    """Never invent a price: only the configured model has ``[model]`` facts."""
    runtime.config.model.available = ["other-model"]
    runtime.config.model.input_price = 1.0
    runtime.config.model.output_price = 2.0
    entries = {entry["name"]: entry for entry in await runtime.models.catalogue()}
    other = entries["other-model"]
    assert other["provider"]  # the endpoint is the same for every model
    assert "context_window" not in other
    assert "input_price" not in other and "output_price" not in other


async def test_a_model_an_agent_uses_is_listed(runtime):
    session = await runtime.sessions.create("model-in-use")
    agent = await runtime.db.fetch_one(
        "SELECT * FROM agents WHERE session_id = ? LIMIT 1", (session["id"],)
    )
    await runtime.db.execute(
        "UPDATE agents SET model = ? WHERE id = ?", ("agent-chosen", agent["id"])
    )
    names = [entry["name"] for entry in await runtime.models.catalogue()]
    assert "agent-chosen" in names


async def test_describe_carries_the_conversation_size_for_the_warning(runtime):
    session = await runtime.sessions.create("model-conversation")
    state = await runtime.models.describe(session["id"])
    assert state["conversation"]["items"] == 0
    assert state["levels"] == list(EFFORT_LEVELS)
    assert state["auto"] == EFFORT_AUTO
    assert state["models"]


async def _declare_available(runtime, *names: str) -> None:
    runtime.config.model.available = [*runtime.config.model.available, *names]
