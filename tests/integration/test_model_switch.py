"""A ``/model`` switch lands on the **next** request, even mid-turn (CMD-06).

The engine resolves the model before every request of every round, so a turn
already streaming finishes on the model it started with and its next request
uses the new one. These tests drive the real turn engine with a provider that
records the :class:`~agt.providers.base.ModelConfig` of each call, which is the
only way to prove the switch reached the wire rather than a label.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from agt.providers.base import ModelConfig, Provider, Request, StreamEvent, Usage
from agt.providers.fake import ScriptStep


class RecordingProvider(Provider):
    """Plays scripted turns and remembers the config each call was built from."""

    name = "recording"

    def __init__(self, script: list[list[ScriptStep]], on_call=None) -> None:
        self.script = script
        self.calls: list[tuple[str, str, int | None]] = []
        self.on_call = on_call
        self._index = 0
        self.requests: list[Request] = []

    async def stream(self, request: Request) -> AsyncIterator[StreamEvent]:
        raise NotImplementedError  # pragma: no cover - the factory builds a subclass

    def make(self, config: ModelConfig) -> RecordingProvider._One:
        return RecordingProvider._One(self, config)

    class _One:
        """One config-bound view of the provider, so ``calls`` sees the config."""

        name = "recording"

        def __init__(self, owner: RecordingProvider, config: ModelConfig) -> None:
            self.owner = owner
            self.config = config

        async def stream(self, request: Request) -> AsyncIterator[StreamEvent]:
            owner = self.owner
            owner.calls.append((self.config.name, self.config.effort, self.config.thinking_budget))
            owner.requests.append(request)
            turn = owner.script[min(owner._index, len(owner.script) - 1)]
            owner._index += 1
            for step in turn:
                if step.kind == "text":
                    yield StreamEvent(kind="text", text=step.text)
                elif step.kind == "tool_use":
                    yield StreamEvent(
                        kind="tool_use", id=f"call_{owner._index}_{step.name}", name=step.name, input=step.input
                    )
                elif step.kind == "usage":
                    yield StreamEvent(kind="usage", usage=step.usage or Usage())
            yield StreamEvent(kind="usage", usage=Usage(input_tokens=1, output_tokens=1))
            yield StreamEvent(kind="done", stop_reason="tool_use" if turn and turn[-1].kind == "tool_use" else "end_turn")
            if owner.on_call is not None:
                await owner.on_call(owner, self.config)


async def _session_with_agent(runtime, name="model-switch"):
    session = await runtime.sessions.create(name)
    agent = await runtime.db.fetch_one(
        "SELECT * FROM agents WHERE session_id = ? LIMIT 1", (session["id"],)
    )
    if agent is None:
        agent = await runtime.orchestrator.spawn_root(await runtime.sessions.get(session["id"]))
    return session["id"], agent["id"]


async def test_the_next_request_after_a_switch_uses_the_new_model(runtime):
    """One turn, two model requests: the second one is on the new model."""
    session_id, agent_id = await _session_with_agent(runtime)
    other = "mid-turn-model"
    runtime.config.model.available = [other]
    start_model = runtime.config.model.name
    switched: list[str] = []

    async def on_call(owner, config: ModelConfig) -> None:
        # First call: the switch happens while the turn is still running (after
        # the tool_use round, before the tool executes and the loop asks again).
        if not switched:
            switched.append(config.name)
            await runtime.models.set(session_id, model=other, effort="high", scope="session")

    provider = RecordingProvider(
        [
            [ScriptStep("tool_use", name="Glob", input={"pattern": "*"})],
            [ScriptStep("text", text="done")],
        ],
        on_call=on_call,
    )
    runtime.turn_engine.provider_factory = lambda config: provider.make(config)
    await runtime.turn_engine.submit(session_id, "look around", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    assert [call[0] for call in provider.calls] == [start_model, other]
    # The effort came with it: the level is realised as the thinking budget, so
    # the wire actually differs rather than the label.
    assert provider.calls[0][1] == "auto"
    assert provider.calls[1][1] == "high"
    assert provider.calls[1][2] and provider.calls[1][2] > (provider.calls[0][2] or 0)


async def test_a_turn_keeps_the_model_it_started_with(runtime):
    """The first request of a turn is not retroactively changed."""
    session_id, agent_id = await _session_with_agent(runtime, "model-sticky")
    provider = RecordingProvider([[ScriptStep("text", text="hi")]])
    runtime.turn_engine.provider_factory = lambda config: provider.make(config)
    await runtime.turn_engine.submit(session_id, "hello", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)
    other = "after-the-fact"
    runtime.config.model.available = [other]
    await runtime.models.set(session_id, model=other, scope="session")
    assert [call[0] for call in provider.calls] == [runtime.config.model.name]


async def test_the_turn_summary_and_usage_name_the_model_that_answered(runtime):
    """A mid-turn switch must not be hidden by the record naming the old model."""
    session_id, agent_id = await _session_with_agent(runtime, "model-record")
    other = "recorded-model"
    runtime.config.model.available = [other]
    start_model = runtime.config.model.name

    async def on_call(owner, config: ModelConfig) -> None:
        await runtime.models.set(session_id, model=other, scope="session")

    provider = RecordingProvider(
        [
            [ScriptStep("tool_use", name="Glob", input={"pattern": "*"})],
            [ScriptStep("text", text="done")],
        ],
        on_call=on_call,
    )
    runtime.turn_engine.provider_factory = lambda config: provider.make(config)
    await runtime.turn_engine.submit(session_id, "go", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)

    # on_call fires after every request, so the *last* request was the new model.
    assert provider.calls[-1][0] == other
    summary = await runtime.db.fetch_one(
        "SELECT * FROM conversation_items WHERE session_id = ? AND kind = 'turn_summary'"
        " ORDER BY seq DESC LIMIT 1",
        (session_id,),
    )
    import json

    payload = json.loads(summary["payload"])
    assert payload["model"] == other
    usage = await runtime.db.fetch_all(
        "SELECT * FROM usage_records WHERE session_id = ?", (session_id,)
    )
    assert usage and usage[-1]["model"] == other
    assert start_model != other


async def test_the_effort_level_reaches_the_request(runtime):
    """``auto`` leaves the configured budget; a named level overrides it."""
    session_id, agent_id = await _session_with_agent(runtime, "model-effort")
    runtime.config.model.thinking_budget = 512
    provider = RecordingProvider([[ScriptStep("text", text="hi")]])
    runtime.turn_engine.provider_factory = lambda config: provider.make(config)

    await runtime.turn_engine.submit(session_id, "one", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)
    assert provider.calls[-1][2] == 512  # auto → the configured budget

    await runtime.models.set(session_id, effort="medium", scope="session")
    await runtime.turn_engine.submit(session_id, "two", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)
    assert provider.calls[-1][2] == 2048
    await runtime.models.set(session_id, effort="low", scope="session")
    await runtime.turn_engine.submit(session_id, "three", agent_id=agent_id)
    await runtime.turn_engine.wait_idle(session_id)
    assert provider.calls[-1][2] is None  # low disables extended thinking
