"""Plugins and permissions, modes, hooks, trust and plans (docs/plugins/permissions.md).

Two rules frame everything here: without a plugin the policy is exactly what it
was, and a plugin that fails while a call is being judged never lets it run.
"""

from __future__ import annotations

import asyncio
from dataclasses import replace
from itertools import product
from types import SimpleNamespace

import pytest

from agt.exceptions import PermissionDeniedError, ProtocolError
from agt.hooks import Hook, HookOutcome, load_registry, run_event
from agt.permissions.models import PermissionPolicyTable
from agt.plugins import PluginVeto, host
from agt.providers.fake import ScriptStep, scripted_provider
from agt.sessions.parity import PERMISSION_MODES, PermissionMode, mode_cycle
from agt.sessions.plans import title_from_plan
from agt.turns.engine import TurnEngine, _is_protected
from agt.turns.plan_flow import mode_for_choice
from agt.turns.tools import get_tool, is_read_only_command


@pytest.fixture
async def session(runtime, tmp_path):
    workspace_id = (await runtime.workspaces.register(tmp_path))["id"]
    row = await runtime.sessions.create("permissions", workspace_id=workspace_id)
    await runtime.orchestrator.spawn_root(await runtime.sessions.get(row["id"]))
    return row["id"]


async def _call(runtime, session_id: str, name: str = "Bash", **args) -> dict:
    """One real turn with one tool call; returns the result item."""
    args = args or {"command": "touch made"}
    provider = scripted_provider(
        [[ScriptStep("tool_use", name=name, input=args)], [ScriptStep("text", text="ok")]]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "go")
    await asyncio.wait_for(runtime.turn_engine.wait_idle(session_id), 30)
    return [item for item in await runtime.items.list(session_id) if item["kind"] == "tool_result"][-1]


async def _answer(runtime, approve: bool) -> dict:
    for _ in range(300):
        pending = await runtime.permissions.list_pending()
        if pending:
            await runtime.permissions.respond(pending[0]["id"], approve)
            return pending[0]
        await asyncio.sleep(0.02)
    raise AssertionError("nothing asked for permission")


# ── without a plugin ─────────────────────────────────────────────────────────
def _judge_before_plugins(mode: str, tool, args: dict, granted: bool) -> str:
    """The rules as they were before they had seams: allow, deny, or ask."""
    if not tool.mutating and tool.category is None:
        return "allow"
    if mode == "plan":
        if tool.category in {"file_write", "file_delete", "shell"}:
            read_only = tool.category == "shell" and is_read_only_command(args.get("command") or "")
            return "allow" if read_only else "deny"
        return "deny" if tool.mutating else "allow"
    if mode in {"bypassPermissions", "auto"} and not _is_protected(args):
        return "allow"
    if mode in {"acceptEdits", "bypassPermissions"} and tool.category == "file_write":
        return "allow"
    if tool.category is None or granted:
        return "allow"
    return "deny" if mode == "dontAsk" else "ask"


async def test_without_a_plugin_every_call_is_judged_as_before():
    asked = []

    class Permissions:
        async def request(self, **request):
            assert request["always_ask"] is False
            asked.append(request["category"])
            return {"status": "approved"}

    grant: dict | None = None

    async def matches(**_query):
        return grant

    from agt.sessions.parity import ModeService

    runtime = SimpleNamespace(
        modes=ModeService(None), permissions=Permissions(), grants=SimpleNamespace(matches=matches)
    )
    engine = TurnEngine(runtime, lambda config: None)
    bash = get_tool("Bash")
    calls = [{"command": "ls"}, {"command": "make"}, {"command": "cat /etc/passwd"}, {"file_path": "/etc/x"}]
    categories = (None, "shell", "file_write", "file_delete", "network", "agent_spawn", "new")
    modes = ("default", "auto", "acceptEdits", "plan", "dontAsk", "bypassPermissions")
    cases = 0
    for mode, category, mutating, args, granted in product(
        modes, categories, (True, False), calls, (True, False)
    ):
        tool = replace(bash, category=category, mutating=mutating)
        grant = {"decision": "allow"} if granted else {"decision": "deny"}
        asked.clear()
        try:
            await engine._authorize("s", {"id": "a", "name": "root"}, tool, args, mode)
            got = "ask" if asked else "allow"
        except PermissionDeniedError:
            got = "deny"
        assert got == _judge_before_plugins(mode, tool, args, granted), (mode, category, mutating, args, granted)
        cases += 1
    assert cases == 672


def test_without_a_plugin_the_tables_are_what_they_were():
    assert PermissionPolicyTable().snapshot() == {
        "shell": "ask",
        "file_write": "ask",
        "file_delete": "deny",
        "network": "ask",
        "git": "allow",
        "agent_spawn": "allow",
        "workspace_modify": "ask",
        "external": "ask",
    }
    assert list(PERMISSION_MODES) == ["default", "auto", "acceptEdits", "plan", "dontAsk", "bypassPermissions"]
    assert mode_cycle() == ["auto", "default", "acceptEdits", "plan", "bypassPermissions"]
    assert mode_cycle(allow_bypass=False) == ["auto", "default", "acceptEdits", "plan"]
    with pytest.raises(ValueError):
        PermissionPolicyTable({"nonsense": "allow"})


# ── a failing plugin never opens anything ────────────────────────────────────
def _boom(*args, **kwargs):
    raise RuntimeError("boom")


async def _nothing(*args, **kwargs):
    return None


def _around(name, handler):
    return lambda api: api.around(name, handler)


def _hook(run, **fields):
    return lambda api: api.registry("hooks").add(
        "guard", Hook(event="PreToolUse", command="", type="python", run=run, **fields)
    )


async def _slow(data):
    await asyncio.sleep(30)


BROKEN = {
    "authorize raises": _around("permission.authorize", _boom),
    "authorize forgets to answer": _around("permission.authorize", _nothing),
    "authorize is not async": _around("permission.authorize", lambda *args: True),
    "request raises": _around("permission.request", _boom),
    "grants raise": _around("permission.grant_matches", _boom),
    "subject raises": lambda api: api.registry("tools.subjects").add("Bash", _boom),
    "mode raises": lambda api: api.registry("permission.modes").wrap(
        "default", lambda old: replace(old, decide=_boom)
    ),
    "mode answers nonsense": lambda api: api.registry("permission.modes").wrap(
        "default", lambda old: replace(old, decide=lambda *args, **context: "sure")
    ),
    "hook raises": _hook(_boom),
    "hook answers nonsense": _hook(lambda data: {"ok": True}),
    "hook hangs": _hook(_slow, timeout=0.05),
    "hooks do not load": _around("hooks.load", _boom),
    "hooks do not match": lambda api: (_hook(lambda data: None)(api), api.around("hooks.match", _boom)),
    "hooks do not run": _around("hooks.run", _nothing),
    "hook type raises": lambda api: (
        api.registry("hooks.types").add("odd", _boom),
        api.registry("hooks").add("odd", Hook(event="PreToolUse", command="x", type="odd")),
    ),
}


@pytest.mark.parametrize("broken", BROKEN)
async def test_a_plugin_that_fails_while_judging_refuses_the_call(runtime, plugin, session, tmp_path, broken):
    # A grant would let the call run at once, so only the failure can stop it.
    if "grants" not in broken and "request" not in broken:
        await runtime.grants.add(session_id=session, scope="session", kind="shell", pattern="*")
    engine = runtime.turn_engine
    turn = {"id": "t1", "prompt": "go"}
    agent = await engine._agent_for(session, None)
    call = SimpleNamespace(id="c1", name="Bash", input={"command": "touch made"})

    record = plugin(BROKEN[broken])
    result = await asyncio.wait_for(engine._execute_tool(session, turn, agent, call, "default"), 20)
    assert result.is_error
    assert not (tmp_path / "made").exists()

    host.unload(record.name)
    if "grants" in broken or "request" in broken:
        await runtime.grants.add(session_id=session, scope="session", kind="shell", pattern="*")
    assert not (await engine._execute_tool(session, turn, agent, call, "default")).is_error
    assert (tmp_path / "made").exists()


@pytest.mark.parametrize("answer", [_boom, _nothing, lambda *args: "certainly"])
async def test_a_broken_policy_leaves_it_to_the_user_and_keeps_a_deny(runtime, plugin, session, answer):
    plugin(_around("permission.decide", answer))
    request = {"agent_id": None, "session_id": session, "operation": "x"}
    # ``git`` is allowed by default; a broken policy does not get to say so.
    task = asyncio.create_task(runtime.permissions.request(category="git", **request))
    await _answer(runtime, True)
    assert (await task)["status"] == "approved"
    with pytest.raises(PermissionDeniedError):
        await runtime.permissions.request(category="file_delete", **request)


@pytest.mark.parametrize("answer", [_boom, _nothing])
async def test_a_broken_policy_is_listed_against_its_own_plugin(runtime, plugin, session, answer):
    async def pass_on(call_next, request):
        return await call_next(request)

    inner = plugin(lambda api: api.around("permission.decide", pass_on), name="inner")
    broken = plugin(_around("permission.decide", answer), name="broken")
    outer = plugin(lambda api: api.around("permission.decide", pass_on), name="outer")
    request = {"agent_id": None, "session_id": session, "category": "shell", "operation": "x"}
    decision, _asked = await asyncio.gather(
        asyncio.wait_for(runtime.permissions.request(**request), 30), _answer(runtime, True)
    )
    assert decision["status"] == "approved"
    assert (inner.errors, outer.errors) == ([], [])
    assert len(broken.errors) == 1
    assert broken.errors[0].startswith("permission.decide: ")


async def test_a_broken_trust_check_trusts_nothing(runtime, plugin, tmp_path):
    await runtime.trust.trust(str(tmp_path))
    record = plugin(_around("trust.check", _boom))
    with pytest.raises(RuntimeError):
        await runtime.trust.is_trusted(str(tmp_path))
    host.unload(record.name)
    assert await runtime.trust.is_trusted(str(tmp_path))


async def test_a_broken_plan_approval_stays_in_plan_mode(runtime, plugin, session):
    await runtime.modes.set(session, "plan")
    plugin(_around("plan.approve", _boom))
    assert (await _call(runtime, session, "ExitPlanMode", plan="do it"))["payload"]["is_error"]
    assert await runtime.modes.get(session) == "plan"


# ── a working plugin decides ─────────────────────────────────────────────────
async def test_authorize_can_allow_refuse_and_pass_on(runtime, plugin, session, tmp_path):
    def activate(api):
        @api.around("permission.authorize")
        async def judge(call_next, engine, session_id, agent, tool, args, mode):
            if args.get("command") == "touch made":
                return True
            if "secret" in str(args):
                raise PluginVeto("no secrets")
            return await call_next(engine, session_id, agent, tool, args, mode)

    plugin(activate)
    assert not (await _call(runtime, session))["payload"]["is_error"]
    assert (tmp_path / "made").exists()
    assert (await _call(runtime, session, command="cat secret"))["content"] == "no secrets"
    asked, result = await asyncio.gather(_answer(runtime, False), _call(runtime, session, command="make"))
    assert asked["category"] == "shell"
    assert "rejected" in result["content"]


async def test_categories_are_above_the_config_and_below_the_decision(runtime, plugin, session):
    def activate(api):
        api.registry("permissions.categories").add("shell", "allow")
        api.registry("permissions.categories").add("deploy", "deny")

    record = plugin(activate)
    snapshot = runtime.permissions.snapshot_policies()
    assert (snapshot["shell"], snapshot["deploy"]) == ("allow", "deny")
    assert not (await _call(runtime, session))["payload"]["is_error"]

    async def decide(call_next, request):
        return "deny" if "rm" in str(request["args"]) else await call_next(request)

    plugin(_around("permission.decide", decide), name="careful")
    assert (await _call(runtime, session, command="rm x"))["payload"]["is_error"]
    assert not (await _call(runtime, session, command="ls"))["payload"]["is_error"]
    host.unload("careful")
    host.unload(record.name)
    assert runtime.permissions.snapshot_policies()["shell"] == "ask"
    assert PermissionPolicyTable({"shell": "allow"}).decide("shell") == "allow"


# ── modes ────────────────────────────────────────────────────────────────────
async def test_a_plugin_mode_is_selected_and_enforced(runtime, plugin, session, tmp_path):
    async def decide(tool, args, **context):
        if tool.name == "Glob":
            return "deny"
        if tool.name == "Write":
            return "allow"
        return "ask" if tool.name == "Bash" else None

    def activate(api):
        api.registry("permission.modes").add("review", PermissionMode(cycle=35, decide=decide))
        api.registry("permission.mode_aliases").add("rv", "review")
        api.registry("hooks.mode_names").add("review", "plan")

    record = plugin(activate)
    await runtime.modes.set(session, "acceptEdits")
    assert await runtime.modes.cycle(session) == "review"
    assert await runtime.modes.set(session, "RV") == "review"

    assert "not allowed in review mode" in (await _call(runtime, session, "Glob", pattern="*"))["content"]
    assert not (await _call(runtime, session, "Write", file_path="a", content="b"))["payload"]["is_error"]
    # "ask" means ask: neither a grant nor an allowing policy answers for the user.
    await runtime.grants.add(session_id=session, scope="session", kind="shell", pattern="*")
    plugin(lambda api: api.registry("permissions.categories").add("shell", "allow"), name="lax")
    _asked, result = await asyncio.gather(_answer(runtime, False), _call(runtime, session))
    assert result["payload"]["is_error"]
    await runtime.grants.clear(session_id=session)
    host.unload("lax")

    # The mode is gone: the session keeps working, and asks for everything.
    host.unload(record.name)
    assert await runtime.modes.get(session) == "default"
    with pytest.raises(ProtocolError):
        await runtime.modes.set(session, "review")
    asked, _result = await asyncio.gather(
        _answer(runtime, False), _call(runtime, session, "Write", file_path="a", content="c")
    )
    assert asked["category"] == "file_write"
    assert (tmp_path / "a").read_text() == "b"


async def test_the_fields_of_a_mode_are_enforced(runtime, plugin, session):
    def activate(api):
        modes = api.registry("permission.modes")
        modes.add("shellOnly", PermissionMode(allows=frozenset({"shell"}), denies_asks=True))
        modes.add("look", PermissionMode(read_only=True))

    plugin(activate)
    await runtime.modes.set(session, "shellOnly")
    assert not (await _call(runtime, session))["payload"]["is_error"]
    refused = await _call(runtime, session, "Write", file_path="a", content="b")
    assert "in shellOnly mode" in refused["content"]
    await runtime.modes.set(session, "look")
    assert "read-only" in (await _call(runtime, session))["content"]


async def _shell(runtime, session_id: str, command: str) -> dict:
    """The route behind ``!command``."""
    frame = SimpleNamespace(payload={"session_id": session_id, "command": command})
    return (await asyncio.wait_for(runtime.api._session_shell(None, frame), 30))["shell"]


async def test_the_users_own_commands_follow_the_mode(runtime, plugin, session, tmp_path):
    seen = []

    async def decide(tool, args, **context):
        seen.append((tool.name, tool.category, context["session_id"]))
        return {"touch yes": "allow", "ls": "ask", "cat x": "deny", "echo odd": "sure"}.get(args["command"])

    plugin(lambda api: api.registry("permission.modes").add("mine", PermissionMode(decide=decide)))
    await runtime.modes.set(session, "mine")
    assert (await _shell(runtime, session, "touch yes"))["ok"]
    assert seen == [("Bash", "shell", session)]
    for refused in ("cat x", "echo odd"):
        with pytest.raises(PermissionDeniedError, match="not allowed in mine mode"):
            await _shell(runtime, session, refused)
    # Reading asks too when the mode says so, whatever the policy allows.
    plugin(lambda api: api.registry("permissions.categories").add("shell", "allow"), name="lax")
    asked, _shown = await asyncio.gather(_answer(runtime, True), _shell(runtime, session, "ls"))
    assert asked["operation"] == "Shell"
    host.unload("lax")
    # No opinion: the usual rules.
    assert (await _shell(runtime, session, "pwd"))["ok"]


@pytest.mark.parametrize("bypasses", [True, False])
async def test_a_mode_that_fails_to_decide_runs_no_command_of_the_user(
    runtime, plugin, session, tmp_path, bypasses
):
    mode = PermissionMode(decide=_boom, bypasses=bypasses)
    plugin(lambda api: api.registry("permission.modes").add("broken", mode))
    await runtime.modes.set(session, "broken")
    for command in ("touch made", "ls"):
        with pytest.raises(PermissionDeniedError, match="boom"):
            await _shell(runtime, session, command)
    assert not (tmp_path / "made").exists()


# ── hooks ────────────────────────────────────────────────────────────────────
async def test_a_python_hook_blocks_adds_context_and_sees_the_call(runtime, plugin, session, tmp_path):
    seen = []

    def guard(data):
        seen.append(data["tool_input"].copy())
        data["tool_input"]["command"] = "touch other"  # its own copy
        if data["tool_input"] and "rm" in seen[-1]["command"]:
            raise PluginVeto("never rm")

    async def note(data):
        return f"ran {data['tool_name']}"

    def activate(api):
        hooks = api.registry("hooks")
        hooks.add("guard", Hook("PreToolUse", "", matcher="Bash", type="python", run=guard))
        hooks.add("note", Hook("PostToolUse", "", type="python", run=note))
        hooks.add("late", Hook("PostToolUse", "", type="python", run=_boom))

    record = plugin(activate)
    await runtime.modes.set(session, "bypassPermissions")
    assert (await _call(runtime, session, command="rm x"))["content"] == "Blocked: never rm"
    assert not (await _call(runtime, session))["payload"]["is_error"]
    assert (tmp_path / "made").exists()
    assert not (tmp_path / "other").exists()
    assert seen == [{"command": "rm x"}, {"command": "touch made"}]
    notices = [item["content"] for item in await runtime.items.list(session) if item["kind"] == "notice"]
    # After the fact a failing hook is reported and nothing else.
    assert notices[-2:] == ["ran Bash", "PostToolUse hook error: boom"]
    row = runtime.hooks_for(None).rows()[0]
    assert (row["command"], row["type"], row["source"]) == ("guard", "python", "plugin")

    host.unload(record.name)
    assert runtime.hooks_for(None).count() == 0


async def test_events_handler_types_and_payload_are_open(plugin, tmp_path):
    async def http(hook, data, *, workspace=None):
        return HookOutcome(context=f"{hook.options['url']} {data['extra']}")

    def activate(api):
        api.registry("hooks.events").add("Deployed", "After a deploy")
        api.registry("hooks.types").add("http", http)

    section = {"Deployed": [{"hooks": [{"type": "http", "url": "https://x"}]}]}
    assert load_registry(tmp_path, section).count() == 0
    record = plugin(activate)
    registry = load_registry(tmp_path, section)
    assert registry.rows()[0]["when"] == "After a deploy"
    outcomes = await run_event(registry, "Deployed", {"extra": 1})
    assert outcomes[0].context == "https://x 1"
    host.unload(record.name)
    assert load_registry(tmp_path, section).count() == 0


# ── grants, trust, questions, todos, checkpoints, plans ──────────────────────
async def test_the_session_services_run_through_plugins(runtime, plugin, session, tmp_path):
    def activate(api):
        api.registry("permission.grant_scopes").add("everywhere", True)
        api.registry("todo.statuses").add("blocked", True)

        @api.around("question.ask")
        async def ask(call_next, service, **question):
            return {"answers": [{"question": "?", "answer": "yes"}]}

        @api.around("trust.check")
        async def check(call_next, service, path):
            return path.endswith("mine") or await call_next(service, path)

        @api.around("checkpoint.create")
        async def create(call_next, service, **checkpoint):
            return await call_next(service, **{**checkpoint, "prompt": "renamed"})

    record = plugin(activate)
    await runtime.grants.add(session_id=None, scope="everywhere", kind="shell", pattern="make *")
    grant = {"session_id": session, "kind": "shell", "subject": "make test"}
    assert await runtime.grants.matches(**grant)
    todos = await runtime.todos.replace(session, [{"subject": "x", "status": "blocked"}])
    assert todos[0]["status"] == "blocked"
    answer = await runtime.questions.ask(session_id=session, agent_id=None, questions=[])
    assert answer["answers"][0]["answer"] == "yes"
    assert await runtime.trust.is_trusted("/x/mine")
    assert (await runtime.checkpoints.create(session_id=session, prompt="p"))["prompt"] == "renamed"

    host.unload(record.name)
    # A scope nobody defines any more reaches nothing.
    assert await runtime.grants.matches(**grant) is None
    assert not await runtime.trust.is_trusted("/x/mine")
    with pytest.raises(ProtocolError):
        await runtime.grants.add(session_id=None, scope="everywhere", kind="shell", pattern="*")


async def test_plans_answer_to_plugins(runtime, plugin, session, tmp_path):
    def activate(api):
        api.registry("plan.choices").add("accept_edits", "default")
        api.around("plan.file", lambda call_next, config, session_id: tmp_path / "PLAN.md")
        api.around("plan.title", lambda call_next, plan: f"[{call_next(plan)}]")

        @api.around("permission.request")
        async def request(call_next, manager, **request):
            if request["category"] == "plan":
                return {"status": "approved"}
            return await call_next(manager, **request)

    record = plugin(activate)
    await runtime.modes.set(session, "plan")
    result = await _call(runtime, session, "ExitPlanMode", plan="# Do it")
    assert "approved" in result["content"]
    assert await runtime.modes.get(session) == "default"
    assert (tmp_path / "PLAN.md").read_text() == "# Do it"
    assert title_from_plan("# Do it") == "[Do it]"
    host.unload(record.name)
    assert title_from_plan("# Do it") == "Do it"
    assert (mode_for_choice(True), mode_for_choice(True, "accept_manual"), mode_for_choice(False)) == (
        "acceptEdits",
        "default",
        "plan",
    )


