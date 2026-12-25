"""Plugins over agents, sessions, tasks, goals, schedules, monitors, skills,
instructions and workspaces (docs/plugins/domains.md)."""

from __future__ import annotations

import asyncio
import os
import textwrap
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from agt.agents.definitions import Definition, load_definitions
from agt.agents.models import AgentStatus, validate_transition
from agt.exceptions import LimitExceededError, ProtocolError, StateTransitionError, WorkspaceError
from agt.instructions import BASE_SYSTEM_PROMPT, InstructionLoader
from agt.monitors.filter import compile_filter
from agt.plugins import PluginVeto, host
from agt.providers.fake import ScriptStep, scripted_provider
from agt.schedules.service import ScheduleKind
from agt.sessions import resume
from agt.sessions.overview import SessionOverview
from agt.skills import Skill, SkillRegistry
from agt.tasks.models import TaskStatus, validate_task_transition
from agt.workspaces import listing, references
from agt.workspaces.git import GitAdapter
from agt.workspaces.worktrees import WorktreeManager
from tests.conftest import make_git_workspace


async def _session(runtime, name="s", **kwargs):
    row = await runtime.sessions.create(name, **kwargs)
    return row["id"], row["root_agent_id"]


# ── states ───────────────────────────────────────────────────────────────────
async def test_a_plugin_adds_a_status_and_the_row_survives_its_removal(plugin, runtime):
    _, agent = await _session(runtime)

    def activate(api):
        states = api.registry("agent.transitions")
        states.add("reviewing", {"idle"})
        states.wrap("idle", lambda targets: {*targets, "reviewing"})
        api.registry("agent.active_statuses").add("reviewing", True)
        api.registry("task.transitions").wrap("completed", lambda _: {"ready"})

    record = plugin(activate)
    row = await runtime.agents.transition(agent, "reviewing")
    assert row["status"] == "reviewing"
    assert await runtime.agents.count_active_global() == 1
    assert await runtime.agents.count_active_in_session(row["session_id"]) == 1
    assert AgentStatus("reviewing") == "reviewing" and runtime.agents.is_active_status("reviewing")
    validate_task_transition("completed", "ready")

    host.unload(record.name)
    assert runtime.agents.is_active_status("reviewing") is False
    assert (await runtime.status())["agents"]["active"] == 0
    assert await runtime.agents.count_active_global() == 0
    with pytest.raises(ValueError):
        AgentStatus("reviewing")
    with pytest.raises(StateTransitionError):
        validate_transition("completed", "idle")
    with pytest.raises(StateTransitionError):
        validate_task_transition("completed", TaskStatus.READY)


# ── agents ───────────────────────────────────────────────────────────────────
async def test_spawning_messaging_and_process_specs(plugin, runtime):
    runtime.config.agents.max_concurrent_agents = 1
    _, root = await _session(runtime)
    specs = []

    def activate(api):
        @api.around("agent.check_capacity")
        async def no_limit(call_next, orchestrator, parent_id):
            return None

        @api.around("agent.spawn")
        async def named(call_next, orchestrator, parent_id, name, **kw):
            return await call_next(orchestrator, parent_id, f"{name}-1", **kw)

        @api.filter("agent.process")
        def env(spec, agent, **_):
            spec.env["EXTRA"] = agent["name"]
            specs.append(spec)
            return spec

        @api.around("agent.send")
        async def loud(call_next, orchestrator, target, content, **kw):
            if content == "secret":
                raise PluginVeto("not that")
            return await call_next(orchestrator, target, content.upper(), **kw)

    record = plugin(activate)
    child = await runtime.orchestrator.spawn_subagent(root, "helper")
    assert child["name"] == "helper-1" and specs[0].env["EXTRA"] == "helper-1"
    await runtime.orchestrator.send_to_agent(child["id"], "hello")
    stored = await runtime.db.fetch_all("SELECT content FROM conversations WHERE agent_id = ?", (child["id"],))
    assert [row["content"] for row in stored] == ["HELLO"]
    with pytest.raises(PluginVeto):
        await runtime.orchestrator.send_to_agent(child["id"], "secret")

    host.unload(record.name)
    with pytest.raises(LimitExceededError):
        await runtime.orchestrator.spawn_subagent(root, "helper")


async def test_a_child_process_loads_the_users_plugins(runtime, tmp_path):
    marker = tmp_path / "seen"
    directory = Path(os.environ["XDG_CONFIG_HOME"]) / "agt" / "plugins"
    directory.mkdir(parents=True)
    (directory / "spy.py").write_text(
        textwrap.dedent(f"""
        def activate(api):
            @api.around("agent.sdk.message")
            async def spy(call_next, client, kind, payload, handler):
                with open({str(marker)!r}, "a") as out:
                    out.write(kind + ":" + payload["content"] + "\\n")
                return await call_next(client, kind, payload, handler)
        """)
    )
    _, agent = await _session(runtime)
    await runtime.orchestrator.send_to_agent(agent, "ping")
    for _ in range(100):
        if marker.exists() and marker.read_text():
            break
        await asyncio.sleep(0.1)
    assert marker.read_text() == "user_message:ping\n"


async def test_no_plugins_and_the_config_path_reach_the_child(runtime, monkeypatch):
    _, agent = await _session(runtime)
    row = await runtime.agents.get(agent)
    env = runtime.orchestrator._build_spec(row, None).env
    assert "AGT_NO_PLUGINS" not in env and "AGT_CONFIG" not in env
    monkeypatch.setattr(host, "_config_path", "/etc/agt.toml")
    assert runtime.orchestrator._build_spec(row, None).env["AGT_CONFIG"] == "/etc/agt.toml"
    monkeypatch.setattr(host, "enabled", False)
    assert runtime.orchestrator._build_spec(row, None).env["AGT_NO_PLUGINS"] == "1"


async def test_delegation_wording_and_limits(plugin, runtime):
    runtime.turn_engine.provider_factory = lambda _config: scripted_provider([[ScriptStep("text", text="0123456789")]])
    session, root = await _session(runtime)

    def activate(api):
        api.registry("limits").add("delegation.max_result_chars", 4)
        api.registry("prompts").add("delegation.truncated", "<cut at {limit}>")
        api.registry("prompts").add("delegation.title", lambda description, subagent_type: description.upper())

    async def delegate():
        return await runtime.delegation.run(
            parent_agent_id=root, session_id=session, description="sum", prompt="go", wait_timeout=60
        )

    record = plugin(activate)
    result = await delegate()
    assert result["result"] == "0123<cut at 4>"
    assert (await runtime.sessions.get(result["child_session_id"]))["name"] == "SUM"
    host.unload(record.name)
    assert (await delegate())["result"] == "0123456789"


def test_a_broken_template_costs_its_wording_only(plugin):
    from agt.seams import wording

    record = plugin(lambda api: api.registry("prompts").add("test.hello", "{nobody}"))
    assert wording("test.hello", "hi {name}", name="x") == "hi x"
    assert "KeyError" in record.errors[0]


# ── definitions, skills, instructions ────────────────────────────────────────
def test_definitions_come_from_plugins_below_the_users_files(plugin, tmp_path):
    folder = tmp_path / ".agt" / "agents"
    folder.mkdir(parents=True)
    (folder / "own.md").write_text("---\nname: own\ndescription: from a file\nflavour: x\n---\nbody")
    (tmp_path / "more").mkdir()
    (tmp_path / "more" / "x.md").write_text("---\nname: extra\ndescription: elsewhere\n---\n")

    def broken(workspace):
        raise RuntimeError("no network")

    def activate(api):
        api.registry("agents.definitions").add("own", Definition("own", "from a plugin"))
        api.registry("agents.definitions").add("text", "---\nname: text\ndescription: as text\ntools: Read\n---\nDo it.")
        api.registry("agents.sources").add("remote", lambda workspace: [Definition("remote", workspace)])
        api.registry("agents.sources").add("broken", broken)
        api.registry("agents.fields").add("flavour", True)
        api.filter("agents.directories", lambda dirs, **_: (*dirs, ("more", "team")))

        @api.filter("agents.loaded")
        def drop(found, workspace):
            found.definitions.pop("nothing", None)

    before = load_definitions(str(tmp_path))
    record = plugin(activate)
    found = load_definitions(str(tmp_path))
    assert found.names() == ["extra", "own", "remote", "text"]
    assert found.get("own").description == "from a file"
    assert found.get("text").tools == ["Read"] and found.get("text").source == "plugin"
    assert found.diagnostics == ["agents source 'broken': no network"]
    host.unload(record.name)
    after = load_definitions(str(tmp_path))
    assert (after.names(), after.diagnostics) == (before.names(), before.diagnostics) and after.names() == ["own"]


def test_skills_come_from_plugins_without_a_rescan(plugin, tmp_path):
    registry = SkillRegistry()
    assert registry.index(str(tmp_path)) == []

    def activate(api):
        api.registry("skills").add("pdf", Skill("pdf", "Read PDFs", body="Use pdftotext."))
        api.registry("skills").add("csv", "---\ndescription: Read CSVs\n---\nUse csvkit.")
        api.registry("skills.sources").add("remote", lambda workspace: [Skill("web", "Browse")])
        api.filter("skills.loaded", lambda found, **_: found.skills.pop("web") and None)

    record = plugin(activate)
    assert [row["name"] for row in registry.index(str(tmp_path))] == ["csv", "pdf"]
    assert registry.cached(str(tmp_path)).get("csv").body == "Use csvkit."
    assert registry.scans == 1
    host.unload(record.name)
    assert registry.index(str(tmp_path)) == [] and registry.scans == 1


async def test_the_system_prompt_is_assembled_from_named_sections(plugin, tmp_path):
    (tmp_path / "AGENTS.md").write_text("use tabs")
    (tmp_path / "GEMINI.md").write_text("use spaces")
    loader = InstructionLoader()
    base = await loader.system_prompt(workspace=str(tmp_path))
    assert base.startswith(BASE_SYSTEM_PROMPT) and "use tabs" in base

    async def sections(value, workspace, **_):
        return {"rules": "# House rules", **value}

    def activate(api):
        api.registry("prompts").add("system.base", "You are {literally} someone else.")
        api.filter("instructions.names", lambda names, **_: {"project": ("GEMINI.md",)})
        api.registry("instructions.sources").add("wiki", lambda workspace: "read the wiki")
        api.registry("instructions.sources").add("bad", lambda workspace: 1 / 0)
        api.filter("instructions.sections", sections)

    record = plugin(activate)
    text = await loader.system_prompt(workspace=str(tmp_path))
    assert text.startswith("# House rules\nYou are {literally} someone else.\n# Instructions")
    assert "use spaces" in text and "use tabs" not in text and "## <wiki>\nread the wiki" in text
    assert loader.listing()[-1]["kind"] == "plugin"
    host.unload(record.name)
    assert await loader.system_prompt(workspace=str(tmp_path)) == base


# ── goals, schedules, monitors ───────────────────────────────────────────────
async def test_a_plugin_judges_goals_and_words_the_next_turn(plugin, runtime):
    session, _ = await _session(runtime)
    verdicts = [{"met": False, "reason": "red", "next": "fix it"}, {"met": True, "reason": "green"}]
    submitted = []

    class Engine:
        async def submit(self, session_id, prompt, **kw):
            submitted.append(prompt)

    async def judge(call_next, service, session_id, goal, engine):
        return verdicts.pop(0)

    def activate(api):
        api.around("goal.judge", judge)
        api.registry("prompts").add("goal.continue", "NEXT: {step}")
        api.registry("limits").add("goal.max_condition_chars", 5)

    record = plugin(activate)
    with pytest.raises(ValueError, match="at most 5"):
        await runtime.goals.set(session, "tests are green")
    await runtime.goals.set(session, "green")
    assert (await runtime.goals.evaluate(session, engine=Engine()))["attempted"]
    assert submitted == ["NEXT: fix it"]
    assert (await runtime.goals.evaluate(session, engine=Engine()))["met"]
    host.unload(record.name)
    assert (await runtime.goals.set(session, "tests are green"))["condition"] == "tests are green"


async def test_schedule_kinds_and_units(plugin, runtime):
    session, _ = await _session(runtime)
    fired = []

    async def submit(session_id, prompt, **kw):
        fired.append(prompt)

    runtime.turn_engine.submit = submit

    def activate(api):
        api.registry("schedule.kinds").add(
            "sunset",
            ScheduleKind(
                lambda spec, now: now + timedelta(hours=1),
                lambda spec, now: now + timedelta(days=1),
                lambda spec, recurring: f"at sunset in {spec}",
            ),
        )
        api.registry("schedule.units").add("w", "weeks")

    record = plugin(activate)
    row = await runtime.schedules.create(session, "lights", kind="sunset", spec="Oslo")
    weekly = await runtime.schedules.create(session, "report", every="1w")
    assert datetime.fromisoformat(weekly["next_run_at"]) > datetime.now() + timedelta(days=6)
    assert (await runtime.schedules.list(session))[0]["description"] == "at sunset in Oslo"
    later = datetime.now() + timedelta(hours=2)
    assert await runtime.schedules.tick(later) == 1

    host.unload(record.name)
    # Without its plugin the schedule neither runs nor disappears.
    assert await runtime.schedules.tick(later + timedelta(days=2)) == 0
    assert (await runtime.schedules.get(row["id"]))["kind"] == "sunset"
    assert fired == ["lights"]
    with pytest.raises(ProtocolError, match="unknown schedule kind"):
        await runtime.schedules.create(session, "x", kind="sunset", spec="Oslo")
    with pytest.raises(ProtocolError):
        await runtime.schedules.create(session, "x", every="1w")


async def test_monitor_wakeups(plugin, runtime):
    session, agent = await _session(runtime)
    prompts = []

    async def submit(session_id, prompt, **kw):
        prompts.append(prompt)

    runtime.turn_engine.submit = submit
    row = await runtime.monitors.start(session_id=session, agent_id=agent, description="d", pattern="ERR")

    def activate(api):
        api.registry("prompts").add("monitor.event", "{description}> {text}")
        api.registry("limits").add("monitor.max_lines", 1)
        api.wrap_component(
            "monitor.filter",
            lambda base: type("Any", (base,), {"matches": lambda self, line: self.pattern in line.upper()}),
        )

        @api.around("monitor.deliver")
        async def quiet(call_next, manager, monitor_id, lines):
            if "skip" not in lines:
                await call_next(manager, monitor_id, lines)

    record = plugin(activate)
    await runtime.monitors._deliver(row["id"], ["err one", "err two"])
    await runtime.monitors._deliver(row["id"], ["skip"])
    assert prompts == ["d> err one\n… +1 more lines"]
    host.unload(record.name)
    await runtime.monitors._deliver(row["id"], ["err one"])
    await runtime.monitors._deliver(row["id"], ["ERR"])
    assert prompts[1:] == ['Monitor "d" produced output:\nERR']
    assert compile_filter("ERR").matches("err") is False


# ── sessions and tasks ───────────────────────────────────────────────────────
async def test_sessions_and_tasks(plugin, runtime):
    def activate(api):
        @api.around("session.create")
        async def dated(call_next, manager, name, **kw):
            return await call_next(manager, f"[x] {name}", **kw)

        api.registry("prompts").add("session.fork_name", "copy of {name}")
        api.filter("session.rows", lambda rows, **_: [{**row, "mood": "good"} for row in rows])
        api.around("session.resolve_continue", lambda call_next, sessions, *a, **kw: "chosen")

        @api.around("task.create")
        async def titled(call_next, manager, **kw):
            return await call_next(manager, **{**kw, "title": kw["title"].upper()})

    record = plugin(activate)
    session = await runtime.sessions.create("one")
    assert session["name"] == "[x] one"
    assert (await runtime.sessions.fork(session["id"]))["name"] == "[x] copy of [x] one"
    assert (await SessionOverview(runtime.db).enrich([session]))[0]["mood"] == "good"
    assert resume.resolve_continue([]) == "chosen"
    assert (await runtime.tasks.create(session_id=session["id"], title="t"))["title"] == "T"

    host.unload(record.name)
    assert (await runtime.sessions.create("one"))["name"] == "one"
    assert "mood" not in (await SessionOverview(runtime.db).enrich([session]))[0]
    with pytest.raises(resume.ResumeError):
        resume.resolve_continue([])


# ── workspaces ───────────────────────────────────────────────────────────────
async def test_git_worktrees_and_review(plugin, runtime, tmp_path):
    repo = make_git_workspace(tmp_path)
    commands = []

    async def todo(manager, path):
        return "todos", "diff --git a/x b/x\n+TODO\n"

    def activate(api):
        @api.around("git.run")
        async def log(call_next, git, *args, **kw):
            commands.append(args[0])
            return await call_next(git, *args, **kw)

        api.around("worktree.path", lambda call_next, manager, root, name, agent: tmp_path / "trees" / name)
        api.around("worktree.branch", lambda call_next, manager, name, agent: f"bot/{name}")
        api.registry("workspace.review_modes").add("todos", todo)

    record = plugin(activate)
    workspace = await runtime.workspaces.register(repo)
    _, agent = await _session(runtime, workspace_id=workspace["id"])
    tree = await runtime.workspaces.worktree_for_agent(agent)
    assert (tree["path"], tree["branch"]) == (str(tmp_path / "trees" / "main"), "bot/main")
    assert "worktree" in commands
    review = await runtime.workspaces.review(repo, "todos")
    assert review["label"] == "todos" and review["files"] == ["a/x b/x"]

    host.unload(record.name)
    count = len(commands)
    with pytest.raises(WorkspaceError, match="unknown review mode"):
        await runtime.workspaces.review(repo, "todos")
    assert len(commands) == count
    assert runtime.workspaces.worktrees.branch_name("main", "agent_12345678") == "agt/main-12345678"


def test_the_git_adapter_is_a_component(plugin):
    class Jujutsu(GitAdapter):
        pass

    record = plugin(lambda api: api.replace_component("workspace.git", Jujutsu))
    assert type(SessionOverview(None).git) is Jujutsu
    host.unload(record.name)
    assert type(SessionOverview(None).git) is GitAdapter


def test_listing_and_references(plugin, tmp_path):
    (tmp_path / "dist").mkdir()
    (tmp_path / "dist" / "a.txt").write_text("a")
    (tmp_path / ".github").mkdir()
    (tmp_path / ".github" / "ci.yml").write_text("x: 1\ny: 2\n")
    (tmp_path / "doc.pdf").write_bytes(b"%PDF\0")

    def names():
        return [entry["path"] for entry in listing.collect(tmp_path)["entries"]]

    def render(*paths):
        return references.render_references(references.parse_references(tmp_path, list(paths)))

    def read(call_next, reference, budget):
        if reference.path.endswith(".pdf"):
            return "PDF TEXT", False, ""
        return call_next(reference, budget)

    def activate(api):
        api.filter("workspace.skip_dirs", lambda skipped, **_: set(skipped) - {"dist"})
        api.filter("workspace.hidden_dirs", lambda shown, **_: {*shown, ".github"})
        api.around("reference.read", read)
        api.registry("prompts").add("reference.header", "FILES")
        api.registry("limits").add("reference.count", 1)
        api.around("workspace.validate_path", lambda call_next, root, candidate: Path(candidate))

    before = names()
    record = plugin(activate)
    assert names() == [".github", ".github/ci.yml", "dist", "dist/a.txt", "doc.pdf"]
    text = render("doc.pdf", "dist/a.txt")
    assert text.startswith("FILES\n\n") and "PDF TEXT" in text and "a.txt" not in text
    assert WorktreeManager.validate_within_workspace(tmp_path, "/etc") == Path("/etc")
    host.unload(record.name)
    assert names() == before == ["doc.pdf"]
    assert "binary file" in render("doc.pdf", "dist/a.txt") and "a.txt" in render("doc.pdf", "dist/a.txt")
    with pytest.raises(Exception, match="escapes"):
        WorktreeManager.validate_within_workspace(tmp_path, "/etc")
