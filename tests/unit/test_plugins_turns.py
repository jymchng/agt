"""Plugins and the turn engine (docs/plugins/turns.md): each seam, through real turns."""

from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from agt.plugins import NONE, PluginVeto, host
from agt.providers.base import ProviderError, StreamEvent, Usage
from agt.providers.fake import ScriptStep, scripted_provider
from agt.turns.items import ITEM_KINDS
from agt.turns.recap import compose_recap, recap_from_items
from agt.turns.usage import context_report, session_usage_report


def _text(text: str) -> list[ScriptStep]:
    return [ScriptStep("text", text=text)]


def _call(name: str, **args) -> ScriptStep:
    return ScriptStep("tool_use", name=name, input=args)


@pytest.fixture
async def session(runtime, tmp_path):
    workspace_id = (await runtime.workspaces.register(tmp_path))["id"]
    row = await runtime.sessions.create("turns", workspace_id=workspace_id)
    await runtime.orchestrator.spawn_root(await runtime.sessions.get(row["id"]))
    await runtime.modes.set(row["id"], "bypassPermissions")
    return row["id"]


def _boom(*args, **kwargs):
    raise RuntimeError("boom")


def _script(runtime, *turns):
    provider = scripted_provider(list(turns) or [_text("ok")])
    runtime.turn_engine.provider_factory = lambda _config: provider
    return provider


async def _run(runtime, session_id: str, prompt: str = "go") -> dict:
    row = await runtime.turn_engine.submit(session_id, prompt)
    await runtime.turn_engine.wait_idle(session_id)
    return await runtime.turn_store.get(row["id"])


async def _items(runtime, session_id: str, kind: str) -> list[dict]:
    return [item for item in await runtime.items.list(session_id) if item["kind"] == kind]


# ── the queue ────────────────────────────────────────────────────────────────
async def test_submit_steer_and_cancel_go_through_plugins(runtime, plugin, session):
    calls = []

    def activate(api):
        @api.around("turn.submit")
        async def submit(call_next, engine, session_id, prompt, **options):
            if prompt == "never":
                raise PluginVeto("no")
            return await call_next(engine, session_id, prompt.upper(), **options)

        @api.around("turn.steer")
        async def steer(call_next, engine, *args, **kwargs):
            calls.append("steer")
            return await call_next(engine, *args, **kwargs)

        @api.around("turn.cancel")
        async def cancel(call_next, engine, *args, **kwargs):
            calls.append("cancel")
            return await call_next(engine, *args, **kwargs)

    record = plugin(activate)
    provider = _script(runtime)
    await _run(runtime, session, "hello")
    assert provider.calls[0].messages[-1]["content"] == "HELLO"
    with pytest.raises(PluginVeto):
        await runtime.turn_engine.submit(session, "never")
    await runtime.turn_engine.steer(session, "x")
    await runtime.turn_engine.wait_idle(session)
    await runtime.turn_engine.cancel(session)
    assert calls == ["steer", "cancel"]

    host.unload(record.name)
    await _run(runtime, session, "hello")
    assert (await _items(runtime, session, "user"))[-1]["content"] == "hello"


async def test_a_plugin_can_hold_the_queue(runtime, plugin, session):
    record = plugin(lambda api: api.filter("turn.next", lambda row, **context: NONE))
    _script(runtime)
    row = await runtime.turn_engine.submit(session, "later", queue=True)
    assert await runtime.turn_engine.drain_queue(session) is None
    host.unload(record.name)
    assert (await runtime.turn_engine.drain_queue(session))["id"] == row["id"]
    await runtime.turn_engine.wait_idle(session)


async def test_a_created_turn_can_be_changed_whoever_submits_it(runtime, plugin, session):
    plugin(lambda api: api.filter("turn.creating", lambda record, **context: replace(record, model="other")))
    _script(runtime)
    assert (await _run(runtime, session))["model"] == "other"


@pytest.mark.parametrize("fails", [True, False])
async def test_a_turn_a_plugin_never_ran_is_not_started_forever(runtime, plugin, session, fails):
    starts = []

    async def run(call_next, engine, session_id, turn_id):
        starts.append(turn_id)
        if fails:
            raise RuntimeError("boom")

    plugin(lambda api: api.around("turn.run", run))
    turn = await _run(runtime, session)
    await asyncio.sleep(0.2)
    assert len(starts) == 1
    assert (turn["status"], turn["error"]) == (
        ("failed", "boom") if fails else ("cancelled", "skipped by a plugin")
    )


async def test_after_turn_work_can_fail_without_failing_the_turn(runtime, plugin, session):
    async def after(call_next, engine, session_id, turn_id=None):
        raise RuntimeError("boom")

    plugin(lambda api: api.around("turn.after", after))
    _script(runtime)
    assert (await _run(runtime, session))["status"] == "completed"
    assert (await _run(runtime, session))["status"] == "completed"


# ── the request ──────────────────────────────────────────────────────────────
async def test_everything_a_request_is_made_of_can_change(runtime, plugin, session):
    def activate(api):
        @api.filter("instructions.sections")
        def sections(value, **context):
            return {"base": "You are a pirate.", "extra": f"In {context['workspace']}"}

        api.filter("turn.tools", lambda tools, **context: [t for t in tools if t.name == "Read"])
        api.filter("turn.model", lambda config, **context: replace(config, max_tokens=7))

        @api.filter("turn.messages")
        async def messages(value, **context):
            return [{"role": "user", "content": "(first)"}, *value]

        api.filter("turn.request", lambda request, **context: replace(request, temperature=0.25))

    record = plugin(activate)
    provider = _script(runtime)
    await _run(runtime, session)
    request = provider.calls[0]
    assert request.system.startswith("You are a pirate.\nIn /")
    assert [tool.name for tool in request.tools] == ["Read"]
    assert (request.max_tokens, request.temperature) == (7, 0.25)
    assert request.messages[0]["content"] == "(first)"

    host.unload(record.name)
    await _run(runtime, session)
    assert "You are agt" in provider.calls[1].system
    assert len(provider.calls[1].tools) > 5


async def test_a_failing_filter_costs_only_itself(runtime, plugin, session):
    def broken(value, **context):
        raise RuntimeError("boom")

    def activate(api):
        for name in ("instructions.sections", "turn.tools", "turn.messages", "turn.request", "turn.event"):
            api.filter(name, broken)

    plugin(activate)
    provider = _script(runtime)
    assert (await _run(runtime, session))["status"] == "completed"
    assert "You are agt" in provider.calls[0].system


async def test_an_item_kind_can_reach_the_model(runtime, plugin, session):
    def activate(api):
        api.registry("item.kinds").add("weather", True)
        api.registry("turn.message_kinds").add(
            "weather", lambda item, expand: {"role": "user", "content": f"<weather>{expand(item)}</weather>"}
        )

    plugin(activate)
    assert "weather" in ITEM_KINDS
    provider = _script(runtime)
    await runtime.items.append(session, "weather", content="rain")
    await _run(runtime, session)
    assert "<weather>rain</weather>" in str(provider.calls[0].messages)


async def test_a_plugin_can_compact_before_a_request(runtime, plugin, session):
    """The recipe of docs/plugins/turns.md: agt itself never compacts on its own."""

    def activate(api):
        @api.on("turn.request.building")
        async def compact(engine, session_id, **context):
            items = await engine.runtime.items.list(session_id)
            if len(items) > 2:
                await engine.runtime.items.mark_compacted(session_id, items[-2]["seq"])

    plugin(activate)
    provider = _script(runtime)
    for number in range(3):
        await _run(runtime, session, f"prompt {number}")
    assert str(provider.calls[2].messages) == "[{'role': 'user', 'content': 'prompt 2'}]"


# ── the answer ───────────────────────────────────────────────────────────────
async def test_stream_events_can_be_changed_and_dropped(runtime, plugin, session):
    def event(value, **context):
        if value.kind == "thinking":
            return NONE
        return StreamEvent("text", text=value.text.replace("teh", "the")) if value.kind == "text" else None

    plugin(lambda api: api.filter("turn.event", event))
    _script(runtime, [ScriptStep("thinking", text="hm", thinking="hm"), ScriptStep("text", text="teh end")])
    await _run(runtime, session)
    assert (await _items(runtime, session, "assistant"))[0]["content"] == "the end"
    assert not await _items(runtime, session, "thinking")


class _Flaky:
    name = "flaky"

    def __init__(self, failures: int, *, retryable: bool) -> None:
        self.failures = failures
        self.retryable = retryable
        self.attempts = 0

    async def stream(self, request):
        self.attempts += 1
        if self.attempts <= self.failures:
            raise ProviderError("overloaded", retryable=self.retryable)
        yield StreamEvent("text", text="finally")


async def test_the_retry_policy_belongs_to_plugins(runtime, plugin, session):
    flaky = _Flaky(5, retryable=False)
    runtime.turn_engine.provider_factory = lambda _config: flaky
    assert (await _run(runtime, session))["status"] == "failed"
    assert flaky.attempts == 1

    record = plugin(lambda api: api.filter("turn.retry", lambda delay, **context: 0.0))
    assert (await _run(runtime, session))["status"] == "completed"
    assert flaky.attempts == 6
    host.unload(record.name)

    plugin(lambda api: api.filter("turn.retry", lambda delay, **context: NONE), name="impatient")
    runtime.turn_engine.provider_factory = lambda _config: _Flaky(1, retryable=True)
    assert (await _run(runtime, session))["status"] == "failed"


async def test_the_retry_count_and_the_round_limit_are_read_when_they_apply(runtime, plugin, session):
    def activate(api):
        api.registry("turn.limits").add("rounds", 2)
        api.registry("turn.limits").add("provider_retries", 5)
        api.registry("turn.limits").add("retry_delay", 0)

    record = plugin(activate)
    flaky = _Flaky(4, retryable=True)
    runtime.turn_engine.provider_factory = lambda _config: flaky
    assert (await _run(runtime, session))["status"] == "completed"

    _script(runtime, [_call("Glob", pattern="*")])  # the script repeats: a model that never stops
    assert (await _run(runtime, session))["stop_reason"] == "max_rounds"
    assert (await _items(runtime, session, "notice"))[-1]["content"] == "Stopped after 2 tool rounds."

    host.unload(record.name)
    # The constant is a supported spelling too: the plugin guide's own example.
    plugin(lambda api: api.patch("agt.turns.engine:MAX_TOOL_ROUNDS", 1), name="patched")
    assert (await _run(runtime, session))["stop_reason"] == "max_rounds"
    assert (await _items(runtime, session, "notice"))[-1]["content"] == "Stopped after 1 tool rounds."


async def test_a_plugin_can_send_the_model_back_to_work(runtime, plugin, session):
    def followup(value, answer, **context):
        return "run the tests" if answer == "done" else None

    plugin(lambda api: api.filter("turn.followup", followup))
    provider = _script(runtime, _text("done"), _text("tested"))
    assert (await _run(runtime, session))["status"] == "completed"
    assert len(provider.calls) == 2
    assert provider.calls[1].messages[-1] == {"role": "user", "content": "run the tests"}


# ── tool calls ───────────────────────────────────────────────────────────────
async def test_tool_calls_can_run_at_the_same_time(runtime, plugin, session):
    async def together(call_next, engine, calls, run):
        await asyncio.gather(*(run(call) for call in calls))

    plugin(lambda api: api.around("turn.schedule", together))
    # Each command waits for the other's file, so one after the other never ends.
    wait = "touch {0}; for i in $(seq 100); do [ -e {1} ] && echo met && exit; sleep 0.05; done; echo alone"
    _script(
        runtime,
        [
            _call("Bash", command=wait.format("a", "b")),
            _call("Bash", command=wait.format("b", "a")),
        ],
        _text("ok"),
    )
    await _run(runtime, session)
    assert [item["content"] for item in await _items(runtime, session, "tool_result")] == ["met", "met"]
    seqs = [item["seq"] for item in await runtime.items.list(session)]
    assert len(seqs) == len(set(seqs))


async def test_a_call_the_scheduler_skips_still_has_a_result(runtime, plugin, session):
    async def first_only(call_next, engine, calls, run):
        await run(calls[0])

    plugin(lambda api: api.around("turn.schedule", first_only))
    _script(runtime, [_call("Glob", pattern="*"), _call("Bash", command="touch no")], _text("ok"))
    assert (await _run(runtime, session))["status"] == "completed"
    results = await _items(runtime, session, "tool_result")
    assert [item["payload"]["is_error"] for item in results] == [False, True]


async def test_a_whole_tool_call_can_be_vetoed(runtime, plugin, session):
    def no(call_next, *args):
        raise PluginVeto("not that one")

    plugin(lambda api: api.around("turn.tool_call", no))
    _script(runtime, [_call("Glob", pattern="*")], _text("ok"))
    assert (await _run(runtime, session))["status"] == "completed"
    assert (await _items(runtime, session, "tool_result"))[0]["content"] == "not that one"


@pytest.mark.parametrize("how", ["never existed", "removed", "filtered", "unresolvable", "call fails"])
async def test_a_call_to_a_tool_that_is_not_there_does_not_end_the_turn(runtime, plugin, session, tmp_path, how):
    def activate(api):
        if how == "removed":
            api.registry("tools").remove("Bash")
        elif how == "filtered":
            api.filter("turn.tools", lambda tools, **context: [t for t in tools if t.name != "Bash"])
        elif how == "unresolvable":
            api.around("tool.resolve", _boom)
        elif how == "call fails":
            api.around("turn.tool_call", _boom)

    name = "Nonsense" if how == "never existed" else "Bash"
    provider = _script(runtime, [_call(name, command="touch made")], _text("sorry"))
    plugin(activate)
    turn = await _run(runtime, session)
    assert (turn["status"], turn["error"]) == ("completed", None)
    (result,) = await _items(runtime, session, "tool_result")
    assert result["payload"]["is_error"]
    assert not (tmp_path / "made").exists()
    if how in {"unresolvable", "call fails"}:
        assert result["content"] == "Error: boom"
    else:
        assert f"unknown tool '{name}'" in result["content"]
        assert "Read" in result["content"]
        assert "Bash" not in result["content"].partition(";")[2] or how == "never existed"
    # The next request answers the call it was made with, so it is valid.
    (use,) = await _items(runtime, session, "tool_use")
    sent = [block for message in provider.calls[1].messages for block in message["content"]
            if not isinstance(block, str)]
    assert [(block.type, block.id) for block in sent] == [
        ("tool_use", use["payload"]["tool_use_id"]),
        ("tool_result", use["payload"]["tool_use_id"]),
    ]


async def test_a_hidden_tool_can_still_be_reached_under_another_name(runtime, plugin, session):
    """``tool.resolve`` decides names the table does not have."""

    def activate(api):
        api.around("tool.resolve", lambda call_next, name: call_next({"shell": "Bash"}.get(name, name)))
        api.filter("turn.tools", lambda tools, **context: [t for t in tools if t.name != "Bash"])

    plugin(activate)
    _script(runtime, [_call("shell", command="echo hi")], _text("ok"))
    await _run(runtime, session)
    assert (await _items(runtime, session, "tool_result"))[0]["content"] == "hi"


async def test_subjects_and_protected_paths_are_tables(runtime, plugin, session, tmp_path):
    from agt.turns.engine import _is_protected
    from agt.turns.tools import subject_for

    def activate(api):
        api.registry("tools.subjects").add("Deploy", lambda args: args["to"])
        api.registry("permissions.protected").add("prod.env", True)

    record = plugin(activate)
    assert subject_for("Deploy", {"to": "staging"}) == "staging"
    assert _is_protected({"file_path": "prod.env"})
    host.unload(record.name)
    assert subject_for("Deploy", {"to": "staging"}) == ""
    assert not _is_protected({"file_path": "prod.env"})

    def broken(call_next, args):
        raise RuntimeError("boom")

    # The check only runs where nothing else asks, so a failure must not run the call.
    plugin(lambda api: api.around("permission.protected", broken), name="broken")
    _script(runtime, [_call("Bash", command="touch made")], _text("ok"))
    await _run(runtime, session)
    assert not (tmp_path / "made").exists()


# ── what is recorded ─────────────────────────────────────────────────────────
async def test_items_can_be_changed_and_watched(runtime, plugin, session):
    seen = []

    def activate(api):
        @api.filter("item.creating")
        def redact(item, **context):
            return replace(item, content=item.content.replace("hunter2", "***"))

        api.on("item.created", lambda item, **context: seen.append(item.kind))

    record = plugin(activate)
    provider = _script(runtime)
    await _run(runtime, session, "my password is hunter2")
    assert "hunter2" not in str(provider.calls[0].messages)
    assert seen == ["user", "assistant", "turn_summary"]
    host.unload(record.name)
    await _run(runtime, session, "hunter2")
    assert (await _items(runtime, session, "user"))[-1]["content"] == "hunter2"


async def test_cost_summary_and_reports_can_change(runtime, plugin, session):
    def activate(api):
        api.filter("usage.cost", lambda cost, usage, **context: usage.input_tokens * 2)
        api.filter("turn.summary", lambda payload, **context: {**payload, "mood": "good"})
        api.filter("usage.report", lambda report, **context: {**report, "cost": "€1"})
        api.filter("context.categories", lambda counts, **context: {**counts, "plugin": 1000})
        api.registry("context.unaccounted").remove("mcp tools")

    record = plugin(activate)
    _script(runtime, [ScriptStep("text", text="ok"), ScriptStep("usage", usage=Usage(input_tokens=21))])
    turn = await _run(runtime, session)
    assert turn["cost_micro_usd"] == 42
    assert (await _items(runtime, session, "turn_summary"))[0]["payload"]["mood"] == "good"
    assert (await session_usage_report(runtime, session))["cost"] == "€1"
    changed = await context_report(runtime, session)
    host.unload(record.name)
    plain = await context_report(runtime, session)
    assert changed["used"] == plain["used"] + 1000
    assert "mcp tools" not in [row["name"] for row in changed["unaccounted"]]
    assert "mcp tools" in [row["name"] for row in plain["unaccounted"]]


def test_the_recap_counts_what_a_plugin_adds(plugin):
    items = [{"kind": "user", "content": "hi"}, {"kind": "tool_use", "payload": {"tool": "Deploy"}}]

    def activate(api):
        api.registry("recap.tools").add("deploy", ("made", "deployment"))
        api.around("recap.line", lambda call_next, line: f"~ {line}")

    record = plugin(activate)
    assert compose_recap(recap_from_items(items)) == '~ 1 turn; made 1 deployment; last: "hi".'
    host.unload(record.name)
    assert compose_recap(recap_from_items(items)) == '※ recap: 1 turn; no tool calls; last: "hi".'


async def test_the_autocompact_threshold_follows_a_plugin(runtime, plugin, session):
    before = await runtime.autocompact.get(session)
    record = plugin(lambda api: api.around("autocompact.threshold", lambda call_next, service, model: 1234))
    assert (await runtime.autocompact.get(session))["tokens"] == 1234
    host.unload(record.name)
    assert await runtime.autocompact.get(session) == before
