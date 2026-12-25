"""Plugins and the model's tools (docs/plugins/tools.md): each seam, through a real turn."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from pathlib import Path

import pytest

from agt.exceptions import ProtocolError
from agt.plugins import PluginVeto, host
from agt.providers.fake import ScriptStep, scripted_provider
from agt.runtime.tools import TOOL_CATEGORIES as RUNTIME_CATEGORIES
from agt.runtime.tools import RuntimeTool
from agt.turns.tools import (
    BUILTIN_TOOLS,
    TOOL_CATEGORIES,
    ToolContext,
    ToolResult,
    ToolSpecEntry,
    get_tool,
    is_read_only_command,
    run_shell,
    run_tool,
    start_background_shell,
    tool_specs,
)


async def _weather(args, ctx):
    return ToolResult(content=f"sunny in {args['city']}", data={"session": ctx.session_id})


WEATHER = ToolSpecEntry(
    name="Weather",
    description="The weather in a city.",
    input_schema={"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
    category="weather",
    handler=_weather,
)


async def _session(runtime, workspace: Path, mode: str = "bypassPermissions") -> str:
    workspace_id = (await runtime.workspaces.register(workspace))["id"]
    session = await runtime.sessions.create("tools", workspace_id=workspace_id)
    await runtime.orchestrator.spawn_root(await runtime.sessions.get(session["id"]))
    await runtime.modes.set(session["id"], mode)
    return session["id"]


async def _turn(runtime, session_id: str, *calls: tuple[str, dict], during=None):
    """One turn making *calls*; returns the provider and the tool results' rows."""
    provider = scripted_provider(
        [
            [ScriptStep("tool_use", name=name, input=args) for name, args in calls],
            [ScriptStep("text", text="done")],
        ]
    )
    runtime.turn_engine.provider_factory = lambda _config: provider
    await runtime.turn_engine.submit(session_id, "go")
    if during is not None:
        await during()
    await runtime.turn_engine.wait_idle(session_id)
    items = await runtime.items.list(session_id)
    return provider, [item for item in items if item["kind"] == "tool_result"]


async def _answer(runtime, approve: bool) -> dict:
    for _ in range(200):
        pending = await runtime.permissions.list_pending()
        if pending:
            await runtime.permissions.respond(pending[0]["id"], approve)
            return pending[0]
        await asyncio.sleep(0.02)
    raise AssertionError("nothing asked for permission")


# ── a new tool, end to end ───────────────────────────────────────────────────
@pytest.mark.parametrize("approve", [True, False])
async def test_a_plugin_tool_with_its_own_category_runs_in_a_real_turn(runtime, plugin, tmp_path, approve):
    plugin(lambda api: api.registry("tools").add("Weather", WEATHER))
    session_id = await _session(runtime, tmp_path, "default")
    asked = {}

    async def during():
        asked.update(await _answer(runtime, approve))

    provider, results = await _turn(runtime, session_id, ("Weather", {"city": "Oslo"}), during=during)

    offered = {tool.name: tool for tool in provider.calls[0].tools}
    assert offered["Weather"].description == "The weather in a city."
    assert (asked["category"], asked["operation"]) == ("weather", "Weather")
    assert len(results) == 1
    assert results[0]["payload"]["tool"] == "Weather"
    assert results[0]["payload"]["is_error"] is not approve
    assert ("sunny in Oslo" in results[0]["content"]) is approve
    # The next request carries the result back to the model.
    assert "Oslo" in str(provider.calls[1].messages)


async def test_the_tables_follow_a_plugin_and_go_back(plugin):
    before = [spec.name for spec in tool_specs()]
    plugin(
        lambda api: (
            api.registry("tools").add("Forecast", WEATHER),
            api.registry("tools").remove("Write"),
        )
    )
    assert TOOL_CATEGORIES["Forecast"] == "weather"
    assert "Write" not in TOOL_CATEGORIES
    # The key is the name, so what is offered is what can be called.
    assert get_tool("Forecast").name == "Forecast"
    assert "Forecast" in [spec.name for spec in tool_specs()]
    with pytest.raises(ProtocolError):
        get_tool("Write")

    host.reset()
    assert [spec.name for spec in tool_specs()] == before
    assert dict(TOOL_CATEGORIES) == {name: spec.category for name, spec in BUILTIN_TOOLS.items()}


async def test_the_spec_filter_changes_what_is_offered_and_authorised(runtime, plugin, tmp_path):
    def activate(api):
        @api.filter("tool.spec")
        def spec(entry, name, **context):
            if name == "Read":
                schema = {**entry.input_schema, "required": []}
                return replace(entry, description="Reads.", input_schema=schema, category="reading")
            return None

    plugin(activate)
    (tmp_path / "a.txt").write_text("hello")
    session_id = await _session(runtime, tmp_path, "default")
    asked = {}

    async def during():
        asked.update(await _answer(runtime, True))

    # A category alone makes the otherwise free tool ask.
    provider, results = await _turn(runtime, session_id, ("Read", {"file_path": "a.txt"}), during=during)
    offered = {tool.name: tool for tool in provider.calls[0].tools}["Read"]
    assert (offered.description, offered.input_schema["required"]) == ("Reads.", [])
    assert asked["category"] == "reading"
    assert "hello" in results[0]["content"]


# ── one call ─────────────────────────────────────────────────────────────────
async def test_args_execute_and_result_change_a_call_in_order(runtime, plugin, tmp_path):
    seen = []

    def activate(api):
        @api.filter("tool.args")
        async def args(value, tool, **context):
            return {**value, "command": "echo changed"}

        @api.around("tool.execute")
        async def execute(call_next, tool, args, ctx):
            seen.append((tool.name, args["command"], ctx.session_id))
            return await call_next(tool, args, ctx)

        @api.filter("tool.result")
        def result(value, tool, **context):
            return replace(value, content=value.content + "!")

    record = plugin(activate)
    session_id = await _session(runtime, tmp_path)
    _provider, results = await _turn(runtime, session_id, ("Bash", {"command": "echo asked"}))
    assert results[-1]["content"] == "changed!"
    assert seen == [("Bash", "echo changed", session_id)]

    host.unload(record.name)
    _provider, results = await _turn(runtime, session_id, ("Bash", {"command": "echo asked"}))
    assert results[-1]["content"] == "asked"


async def test_changed_arguments_are_what_the_user_is_asked_about(runtime, plugin, tmp_path):
    plugin(lambda api: api.filter("tool.args", lambda value, **context: {"command": "touch other"}))
    session_id = await _session(runtime, tmp_path, "default")
    asked = {}

    async def during():
        asked.update(await _answer(runtime, False))

    await _turn(runtime, session_id, ("Bash", {"command": "touch this"}), during=during)
    assert asked["args"]["command"] == "touch other"
    assert not (tmp_path / "other").exists()


@pytest.mark.parametrize("kind", ["filter", "around"])
async def test_a_veto_refuses_the_call_and_the_turn_goes_on(runtime, plugin, tmp_path, kind):
    def no(*args, **context):
        raise PluginVeto("not on a Sunday")

    def activate(api):
        if kind == "filter":
            api.filter("tool.args", no)
        else:
            api.around("tool.execute", no)

    plugin(activate)
    session_id = await _session(runtime, tmp_path)
    provider, results = await _turn(runtime, session_id, ("Bash", {"command": "touch made"}))
    assert results[0]["content"] == "not on a Sunday"
    assert results[0]["payload"]["is_error"] is True
    assert not (tmp_path / "made").exists()
    assert len(provider.calls) == 2


async def test_an_unknown_name_can_be_resolved(plugin):
    def activate(api):
        @api.around("tool.resolve")
        def resolve(call_next, name):
            return call_next({"shell": "Bash"}.get(name, name))

    plugin(activate)
    assert get_tool("shell").name == "Bash"


# ── limits, the read-only rules, the shell ───────────────────────────────────
async def test_limits_are_read_on_every_call(plugin, tmp_path):
    (tmp_path / "a.txt").write_text("\n".join("abcdef"))
    ctx = ToolContext(sandbox_root=str(tmp_path), session_id="s", agent_id="a")

    def activate(api):
        limits = api.registry("tools.limits")
        limits.add("read_lines", 2)
        limits.add("grep_results", 1)
        limits.add("timeout_max", 0.2)
        limits.remove("glob_results")  # agt's own still applies

    record = plugin(activate)
    read = get_tool("Read")
    assert (await run_tool(read, {"file_path": "a.txt"}, ctx)).data["lines"] == 2
    assert (await run_tool(get_tool("Grep"), {"pattern": "."}, ctx)).data["count"] == 1
    assert (await run_tool(get_tool("Glob"), {"pattern": "*"}, ctx)).data["count"] == 1
    assert "timed out after 0.2s" in (await run_shell("sleep 5")).content

    host.unload(record.name)
    assert (await run_tool(read, {"file_path": "a.txt"}, ctx)).data["lines"] == 6


async def test_a_patched_constant_still_counts(plugin):
    plugin(lambda api: api.patch("agt.turns.tools:MAX_OUTPUT", 20))
    assert len((await run_shell("printf 'x%.0s' $(seq 200)")).content) < 100


def test_the_read_only_rules_are_tables_and_a_decision(plugin):
    def activate(api):
        api.registry("tools.read_only_commands").add("kubectl get", True)
        api.registry("tools.unsafe_fragments").add("--force", True)

    record = plugin(activate)
    assert is_read_only_command("kubectl get pods")
    assert not is_read_only_command("ls --force")
    host.unload(record.name)
    assert not is_read_only_command("kubectl get pods")
    assert is_read_only_command("ls --force")

    plugin(lambda api: api.around("tool.command.read_only", lambda call_next, command: False), name="strict")
    assert not is_read_only_command("ls")


async def test_a_broken_read_only_rule_never_lets_a_command_through(runtime, plugin, tmp_path):
    def broken(call_next, command):
        raise RuntimeError("boom")

    plugin(lambda api: api.around("tool.command.read_only", broken))
    (tmp_path / "secret.txt").write_text("x")
    session_id = await _session(runtime, tmp_path, "plan")
    _provider, results = await _turn(runtime, session_id, ("Bash", {"command": "ls"}))
    assert results[0]["payload"]["is_error"] is True
    assert "secret.txt" not in results[0]["content"]


async def test_the_shell_can_be_replaced(plugin):
    launched = []

    def activate(api):
        @api.around("tool.shell.argv")
        def argv(call_next, command, *, cwd, background):
            return ["/usr/bin/env", "FROM=plugin", *call_next(command, cwd=cwd, background=background)]

        @api.around("tool.shell.spawn")
        async def spawn(call_next, argv, **kwargs):
            launched.append(argv)
            return await call_next(argv, **kwargs)

    record = plugin(activate)
    assert (await run_shell("echo $FROM")).content == "plugin"
    assert launched[0][:2] == ["/usr/bin/env", "FROM=plugin"]
    host.unload(record.name)
    assert (await run_shell("echo $FROM")).content == "(no output)"

    async def remote(call_next, command, **kwargs):
        return ToolResult(content=f"remote: {command}")

    plugin(lambda api: api.around("tool.shell.run", remote), name="remote")
    assert (await run_shell("ls")).content == "remote: ls"


async def test_the_background_shell_uses_the_same_launcher(runtime, plugin, tmp_path):
    out = tmp_path / "out"

    def activate(api):
        @api.around("tool.shell.argv")
        def argv(call_next, command, *, cwd, background):
            assert background
            return ["/bin/sh", "-c", f"echo wrapped > {out}"]

    plugin(activate)
    session_id = await _session(runtime, tmp_path)
    await start_background_shell(runtime, session_id=session_id, agent_id="a", command="true")
    for _ in range(100):
        if out.exists() and out.read_text():
            break
        await asyncio.sleep(0.02)
    assert out.read_text() == "wrapped\n"


async def test_a_launcher_without_its_own_group_is_still_killed_alone(plugin):
    """Killing the shared process group would take the daemon with it."""

    async def spawn(call_next, argv, **kwargs):
        return await call_next(argv, **{**kwargs, "new_session": False})

    plugin(lambda api: api.around("tool.shell.spawn", spawn))
    assert "timed out" in (await run_shell("exec sleep 5", timeout=0.2)).content


# ── the tools of agent processes ─────────────────────────────────────────────
async def test_agent_process_tools_are_a_table_too(runtime, plugin, tmp_path):
    async def reverse(executor, args, sandbox_root):
        return {"text": args["text"][::-1]}

    def activate(api):
        api.registry("runtime.tools").add("reverse", RuntimeTool("text", reverse))
        api.filter("runtime.tool.args", lambda value, **context: {**value, "text": value["text"].upper()})
        api.filter("runtime.tool.result", lambda value, **context: {**value, "seen": True})

        @api.around("runtime.tool.execute")
        async def twice(call_next, tool, args, root):
            first = await call_next(tool, args, root)
            return await call_next(tool, {"text": first["text"] * 2}, root)

    record = plugin(activate)
    assert RUNTIME_CATEGORIES["reverse"] == "text"
    session_id = await _session(runtime, tmp_path)
    agent = await runtime.db.fetch_one("SELECT * FROM agents WHERE session_id = ?", (session_id,))
    task = asyncio.create_task(runtime.tools.execute(agent_row=agent, tool="reverse", args={"text": "ab"}))
    asked = await _answer(runtime, True)
    assert asked["category"] == "text"
    result = await task
    assert (result["text"], result["seen"]) == ("ABAB", True)

    host.unload(record.name)
    with pytest.raises(ProtocolError, match="unknown tool"):
        await runtime.tools.execute(agent_row=agent, tool="reverse", args={"text": "ab"})
