"""Instruction files outside the project load only once the user has agreed.

A repository can commit ``@~/.ssh/config`` or a link in its rules directory, so
what those lead to is read after the user's answer, never before it.
"""

from __future__ import annotations

import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agt.exceptions import AuthorizationError, PathSafetyError
from agt.instructions import InstructionLoader
from agt.instructions.external import NetworkPathError, _host, follow
from agt.plugins import PluginVeto, host
from agt.runtime.authorization import authorize
from agt.workspaces.worktrees import WorktreeManager


@pytest.fixture
def project(tmp_path):
    root = tmp_path / "project"
    (root / ".claude" / "rules").mkdir(parents=True)
    return root


@pytest.fixture
def shared(tmp_path):
    directory = tmp_path / "shared"
    directory.mkdir()
    (directory / "style.md").write_text("SHARED STYLE")
    return directory


def _text(loader: InstructionLoader, project: Path, *, external: bool = False) -> str:
    return "\n".join(item.content for item in loader.discover(str(project), external=external))


# ── what is external ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("name", ["CLAUDE.md", "CLAUDE.local.md", ".claude/rules/own.md"])
@pytest.mark.parametrize("how", ["absolute", "relative", "home", "inner link"])
def test_an_import_that_leads_outside_waits_for_the_user(project, shared, name, how):
    target = shared / "style.md"
    if how == "home":
        target = Path.home() / "style.md"
        target.parent.mkdir(exist_ok=True)
        target.write_text("SHARED STYLE")
    (project / "inner.md").symlink_to(target)
    importer = project / name
    written = {
        "absolute": f"@{target}",
        "relative": f"@{os.path.relpath(target, importer.parent)}",
        "home": "@~/style.md",
        "inner link": f"@{os.path.relpath(project / 'inner.md', importer.parent)}",
    }[how]
    importer.write_text(f"before\n{written}\nafter")

    loader = InstructionLoader()
    assert _text(loader, project) == "before\nafter"
    (found,) = loader.external
    assert (found.written, found.target, found.source) == (written, str(target), str(importer))
    assert len(loader.diagnostics) == 1 and str(target) in loader.diagnostics[0]

    assert _text(loader, project, external=True) == "before\nSHARED STYLE\nafter"
    assert loader.diagnostics == [] and len(loader.external) == 1


def test_an_import_inside_the_project_needs_no_answer(project):
    (project / "docs").mkdir()
    (project / "docs" / "a.md").write_text("A\n@b.md")
    (project / "docs" / "b.md").write_text("B")
    (project / "CLAUDE.md").write_text("@docs/a.md")
    loader = InstructionLoader()
    assert _text(loader, project) == "A\nB"
    assert loader.external == [] and loader.diagnostics == []


def test_what_an_approved_file_imports_follows_the_same_rule(project, shared):
    (shared / "style.md").write_text("STYLE\n@more.md\n@gone.md")
    (shared / "more.md").write_text("MORE")
    (project / "own.md").write_text(f"@{shared}/style.md")
    (project / "CLAUDE.md").write_text("@own.md")
    loader = InstructionLoader()
    assert _text(loader, project) == ""
    assert [item.target for item in loader.external] == [str(shared / "style.md")]
    assert _text(loader, project, external=True) == "STYLE\nMORE"
    assert [Path(item.target).name for item in loader.external] == ["style.md", "more.md"]


def test_imports_nest_four_deep_and_a_cycle_ends(project):
    for depth in range(6):
        (project / f"{depth}.md").write_text(f"level {depth}\n@{depth + 1}.md")
    (project / "CLAUDE.md").write_text("@1.md")
    assert _text(InstructionLoader(), project) == "level 1\nlevel 2\nlevel 3\nlevel 4\n@5.md"
    (project / "2.md").write_text("back\n@1.md")
    assert _text(InstructionLoader(), project) == "level 1\nback"


def test_linked_rules_wait_for_the_user(project, shared):
    rules = project / ".claude" / "rules"
    (rules / "own.md").write_text("OWN")
    (rules / "nested").mkdir()
    (rules / "nested" / "deep.md").write_text("DEEP")
    (rules / "style.md").symlink_to(shared / "style.md")
    (shared / "all" / "sub").mkdir(parents=True)
    (shared / "all" / "sub" / "x.md").write_text("LINKED DIRECTORY")
    (rules / "all").symlink_to(shared / "all")
    (rules / "alias.md").symlink_to(rules / "own.md")  # inside: not external
    loader = InstructionLoader()
    assert sorted(_text(loader, project).split()) == ["DEEP", "OWN"]
    assert {(item.written, item.target) for item in loader.external} == {
        (".claude/rules/style.md", str(shared / "style.md")),
        (".claude/rules/all", str(shared / "all")),
    }
    text = _text(loader, project, external=True)
    assert "SHARED STYLE" in text and "LINKED DIRECTORY" in text


def test_a_rules_directory_that_is_itself_a_link_waits_too(project, shared):
    (project / ".agt").mkdir()
    (project / ".agt" / "rules").symlink_to(shared)
    loader = InstructionLoader()
    assert _text(loader, project) == ""
    assert [item.target for item in loader.external] == [str(shared)]
    assert _text(loader, project, external=True) == "SHARED STYLE"


def test_a_rules_directory_that_links_to_itself_ends(project):
    rules = project / ".claude" / "rules"
    (rules / "own.md").write_text("OWN")
    (rules / "loop").symlink_to(rules)
    assert _text(InstructionLoader(), project) == "OWN"


def test_a_parent_directorys_own_files_load_and_its_links_wait(project, shared, tmp_path):
    (tmp_path / "CLAUDE.md").write_text("PARENT")
    rules = tmp_path / ".claude" / "rules"
    rules.mkdir(parents=True)
    (rules / "plain.md").write_text("PLAIN")
    (rules / "linked.md").symlink_to(shared / "style.md")
    loader = InstructionLoader()
    assert _text(loader, project).split() == ["PARENT", "PLAIN"]
    assert len(loader.external) == 1


def test_the_users_own_files_are_not_asked_about(shared, tmp_path):
    home = Path.home()
    project = home / "work" / "project"
    project.mkdir(parents=True)
    for directory in (home / ".config" / "agt" / "rules", home / ".claude" / "rules"):
        directory.mkdir(parents=True)
        (directory / "linked.md").symlink_to(shared / f"{directory.parent.name}.md")
        (shared / f"{directory.parent.name}.md").write_text(f"VIA {directory.parent.name}\n@{shared}/style.md")
    (home / ".config" / "agt" / "AGENTS.md").write_text(f"USER\n@{shared}/style.md")
    loader = InstructionLoader()
    text = _text(loader, project)
    assert "VIA .claude" in text and "VIA agt" in text and "USER" in text and "SHARED STYLE" in text
    assert loader.external == [] and loader.diagnostics == []


def test_a_file_refused_to_the_project_still_loads_for_the_user(project, shared):
    config = Path.home() / ".config" / "agt"
    config.mkdir(parents=True)
    (config / "AGENTS.md").write_text(f"@{shared}/style.md")
    (project / "CLAUDE.md").write_text(f"@{shared}/style.md")
    assert _text(InstructionLoader(), project).strip() == "SHARED STYLE"


def test_a_top_level_file_may_be_a_link(project, shared):
    """Claude Code does not check where a discovered file itself leads."""
    (project / "CLAUDE.md").symlink_to(shared / "style.md")
    loader = InstructionLoader()
    assert _text(loader, project) == "SHARED STYLE"
    assert loader.external == []


def test_an_external_file_is_not_read_before_the_answer(project, shared, monkeypatch):
    (project / "CLAUDE.md").write_text(f"@{shared}/style.md")
    (project / ".claude" / "rules" / "all").symlink_to(shared)
    touched = []
    for name in ("read_text", "iterdir"):
        real = getattr(Path, name)
        monkeypatch.setattr(
            Path, name, lambda self, *a, _real=real, **k: touched.append(str(self)) or _real(self, *a, **k)
        )
    InstructionLoader().discover(str(project))
    assert touched and not [path for path in touched if path.startswith(str(shared))]


# ── network paths ────────────────────────────────────────────────────────────
@pytest.mark.parametrize("target", ["/net/host/a.md", "/Network/x/a.md", "//server/share/a.md", "/tmp/../net/host/a.md"])
@pytest.mark.parametrize("how", ["import", "top-level link", "rule link", "link to a link", "user file", "memory"])
def test_a_network_path_is_never_looked_up(project, target, how, monkeypatch):
    if how == "import":
        (project / "CLAUDE.md").write_text(f"@{target}")
    elif how == "top-level link":
        (project / "CLAUDE.md").symlink_to(target)
    elif how == "rule link":
        (project / ".claude" / "rules" / "a.md").symlink_to(target)
    elif how == "link to a link":
        (project / "hop").symlink_to(target)
        (project / "CLAUDE.md").write_text("@hop")
    elif how == "memory":
        (project / ".agt" / "memory").mkdir(parents=True)
        (project / ".agt" / "memory" / "a.md").symlink_to(target)
    else:
        (Path.home() / ".config" / "agt").mkdir(parents=True)
        (Path.home() / ".config" / "agt" / "AGENTS.md").write_text(f"@{target}")

    def guard(name):
        real = getattr(os, name)

        def run(path, *args, **kwargs):
            text = str(path)
            assert not text.startswith(("/net", "/Network", "//")), f"{name}({text})"
            return real(path, *args, **kwargs)

        monkeypatch.setattr(os, name, run)

    for name in ("stat", "lstat", "readlink", "open", "scandir"):
        guard(name)
    loader = InstructionLoader()
    assert _text(loader, project, external=True).strip() == ""
    assert loader.memory_files(str(project)) == []
    assert any("network" in line for line in loader.diagnostics)
    assert loader.external == [], "there is nothing to approve"


def test_a_project_on_a_network_mount_sees_its_own_host_only(monkeypatch):
    seen = []
    monkeypatch.setattr(os, "lstat", lambda path: seen.append(str(path)) or SimpleNamespace(st_mode=0o100644))
    assert follow(Path("/net/one/repo/a.md"), ["/net/one/repo"]) == Path("/net/one/repo/a.md")
    for other in ("/net/on/a.md", "/net/two/a.md"):
        with pytest.raises(NetworkPathError):
            follow(Path(other), ["/net/one/repo"])
    assert not [path for path in seen if path.startswith(("/net/two", "/net/on/"))]


# ── project memory ───────────────────────────────────────────────────────────
MEMORY_LINKS = {
    "the project's .agt": (".agt", "", ".agt/memory"),
    "the folder": (".agt/memory", "memory", ".agt/memory"),
    "MEMORY.md": (".agt/memory/MEMORY.md", "memory/MEMORY.md", ".agt/memory/MEMORY.md"),
    "another note": (".agt/memory/other.md", "memory/other.md", ".agt/memory/other.md"),
}


@pytest.fixture(params=MEMORY_LINKS)
def memory_link(request, project, shared):
    """A project memory that leads outside: (as written, where to)."""
    link, target, written = MEMORY_LINKS[request.param]
    (shared / "memory").mkdir()
    for name in ("MEMORY.md", "other.md"):
        (shared / "memory" / name).write_text("OUTSIDE NOTE")
    (project / link).parent.mkdir(parents=True, exist_ok=True)
    (project / link).symlink_to(shared / target)
    return written, str(shared / "memory" / Path(target).name if "." in target else shared / "memory")


async def test_a_memory_link_waits_for_the_same_answer(runtime, client, project, memory_link):
    written, target = memory_link
    where = {"workspace_path": str(project)}
    report = await client.request("instructions.external", where)
    assert report["decision"] == "pending"
    assert [(item["written"], item["target"]) for item in report["files"]] == [memory_link]
    workspace = await runtime.workspaces.register(project)
    session = (await runtime.sessions.create("one", workspace_id=workspace["id"]))["id"]

    async def everywhere() -> list[bool]:
        listing = await client.request("instructions.list", {"session_id": session})
        context = (await client.request("session.usage", {"session_id": session}))["context"]
        return [
            "OUTSIDE NOTE" in await _prompt(runtime, project),
            "OUTSIDE NOTE" in listing["system_prompt"],
            any(row["kind"] == "memory:project" for row in listing["instructions"]),
            any(row["kind"] == "memory:project" for row in context["memory_files"]),
        ]

    assert await everywhere() == [False] * 4
    listing = await client.request("instructions.list", {"session_id": session})
    assert any(written in line and target in line for line in listing["diagnostics"])
    await client.request("instructions.external.decide", {**where, "approve": True})
    assert await everywhere() == [True] * 4
    assert (await client.request("instructions.external", where))["files"] == report["files"]
    await client.request("instructions.external.decide", {**where, "approve": False})
    assert await everywhere() == [False] * 4


def test_memory_that_stays_inside_or_is_the_users_needs_no_answer(project, shared):
    memory = project / ".agt" / "memory"
    memory.mkdir(parents=True)
    (project / "notes.md").write_text("INSIDE")
    (memory / "MEMORY.md").symlink_to(project / "notes.md")
    user = Path.home() / ".config" / "agt" / "memory"
    user.mkdir(parents=True)
    (user / "MEMORY.md").symlink_to(shared / "style.md")
    loader = InstructionLoader()
    assert [item.content for item in loader.memory_files(str(project))] == ["SHARED STYLE", "INSIDE"]
    assert loader.external == [] and loader.diagnostics == []


async def test_a_note_is_never_written_through_a_link_out_of_the_project(runtime, project, shared, memory_link):
    written, _target = memory_link
    await runtime.trust.decide_external_imports(str(project), approve=True)
    before = {path: path.read_text() for path in shared.rglob("*.md")}
    if written.endswith("other.md"):  # not where notes go
        runtime.instructions.write_memory(str(project), "mine")
    else:
        with pytest.raises(PathSafetyError, match="outside the project"):
            runtime.instructions.write_memory(str(project), "mine")
    assert {path: path.read_text() for path in shared.rglob("*.md")} == before


@pytest.mark.parametrize("target", ["missing/new.md", "/net/host/new.md"])
def test_a_note_does_not_create_what_a_link_names(project, tmp_path, target):
    memory = project / ".agt" / "memory"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").symlink_to(tmp_path / target)
    with pytest.raises(PathSafetyError):
        InstructionLoader().write_memory(str(project), "mine")
    assert not (tmp_path / "missing").exists()


def test_a_note_follows_a_link_inside_the_project(project):
    (project / "notes").mkdir()
    (project / ".agt").mkdir()
    (project / ".agt" / "memory").symlink_to(project / "notes")
    InstructionLoader().write_memory(str(project), "mine")
    assert "mine" in (project / "notes" / "MEMORY.md").read_text()


# ── other places agt writes to in a project ──────────────────────────────────
def test_worktrees_do_not_go_through_a_link(project, shared):
    manager = WorktreeManager(None, None)
    assert manager.worktree_path(project, "a", "agent_12345678").parent == project / ".agt-worktrees"
    (project / ".agt-worktrees").symlink_to(shared)
    with pytest.raises(PathSafetyError, match="outside the project"):
        manager.worktree_path(project, "a", "agent_12345678")


@pytest.mark.parametrize("existed", [True, False])
async def test_rewind_does_not_touch_a_file_the_tool_was_refused(runtime, project, shared, existed):
    workspace = await runtime.workspaces.register(project)
    session = (await runtime.sessions.create("one", workspace_id=workspace["id"]))["id"]
    outside = shared / ("style.md" if existed else "later.md")
    (project / "link.md").symlink_to(outside)
    tool = SimpleNamespace(edits_files=True)
    for path in ("link.md", str(outside)):
        await runtime.turn_engine._snapshot_files(session, {"id": "t", "prompt": "p"}, tool, {"file_path": path})
    outside.write_text("CHANGED BY THE USER")
    for checkpoint in await runtime.checkpoints.list(session):
        await runtime.checkpoints.restore(checkpoint["id"])
    assert outside.read_text() == "CHANGED BY THE USER"


# ── the answer ───────────────────────────────────────────────────────────────
async def _prompt(runtime, project) -> str:
    return await runtime.instructions.system_prompt(workspace=str(project), runtime=runtime)


async def test_the_answer_is_remembered_per_project_and_can_change(runtime, project, shared, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    for root in (project, other):
        (root / "CLAUDE.md").write_text(f"@{shared}/style.md")
    trust = runtime.trust
    assert await trust.external_imports(str(project)) == "pending"
    assert "SHARED STYLE" not in await _prompt(runtime, project)
    for approve in (False, True, False, True):
        await trust.decide_external_imports(str(project), approve=approve)
        assert await trust.external_imports(str(project)) == ("approved" if approve else "declined")
        assert ("SHARED STYLE" in await _prompt(runtime, project)) is approve
    assert await trust.external_imports(str(other)) == "pending"
    assert "SHARED STYLE" not in await _prompt(runtime, other)
    assert len(await runtime.db.fetch_all("SELECT * FROM trust_records")) == 1


async def test_a_loader_without_a_runtime_does_not_assume_an_answer(project, shared):
    (project / "CLAUDE.md").write_text(f"@{shared}/style.md")
    assert "SHARED STYLE" not in await InstructionLoader().system_prompt(workspace=str(project))


async def test_the_routes_report_and_record_the_answer(client, runtime, project, shared):
    (project / "CLAUDE.md").write_text(f"@{shared}/style.md")
    target = {"workspace_path": str(project)}
    report = await client.request("instructions.external", target)
    assert report["decision"] == "pending"
    assert report["files"] == [
        {"written": f"@{shared}/style.md", "target": str(shared / "style.md"), "source": str(project / "CLAUDE.md")}
    ]
    listing = await client.request("instructions.list", {"workspace": str(project)})
    assert any("style.md" in line for line in listing["diagnostics"])
    assert "SHARED STYLE" not in listing["system_prompt"]

    answer = await client.request("instructions.external.decide", {**target, "approve": True})
    assert answer["decision"] == "approved"
    assert (await client.request("instructions.external", target))["files"] == report["files"]
    listing = await client.request("instructions.list", {"workspace": str(project)})
    assert "SHARED STYLE" in listing["system_prompt"] and listing["diagnostics"] == []
    for wrong in (None, "yes", 1):
        with pytest.raises(Exception, match="approve"):
            await client.request("instructions.external.decide", {**target, "approve": wrong})


async def test_a_headless_run_names_what_it_left_out(client, runtime, project, shared, capsys):
    from agt.cli import _note_external_imports

    (project / "CLAUDE.md").write_text(f"@{shared}/style.md")
    workspace = await runtime.workspaces.register(project)
    session = (await runtime.sessions.create("one", workspace_id=workspace["id"]))["id"]
    await _note_external_imports(client, session)
    assert str(shared / "style.md") in capsys.readouterr().err
    await runtime.trust.decide_external_imports(str(project), approve=False)
    await _note_external_imports(client, session)
    await _note_external_imports(client, None)
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize("identity", [{"client_kind": "agent", "agent_id": "a1"}, {"client_kind": "cli", "agent_id": "a1"}])
async def test_an_agent_cannot_approve(runtime, project, identity):
    frame = SimpleNamespace(
        type="instructions.external.decide", source=None, payload={"workspace_path": str(project), "approve": True}
    )
    conn = SimpleNamespace(**identity)
    with pytest.raises(AuthorizationError):
        await authorize(runtime.api, conn, frame)
    with pytest.raises(AuthorizationError):
        await runtime.api.handle_frame(conn, frame)
    assert await runtime.trust.external_imports(str(project)) == "pending"


# ── plugins ──────────────────────────────────────────────────────────────────
async def test_a_plugin_decides(runtime, plugin, project, shared):
    (project / "CLAUDE.md").write_text(f"@{shared}/style.md")

    async def approve(call_next, service, workspace_path):
        return "approved" if workspace_path == str(project) else await call_next(service, workspace_path)

    record = plugin(lambda api: api.around("trust.external_imports", approve))
    assert "SHARED STYLE" in await _prompt(runtime, project)
    assert await runtime.trust.external_imports("/elsewhere") == "pending"
    host.unload(record.name)
    assert "SHARED STYLE" not in await _prompt(runtime, project)


def _boom(*args):
    raise RuntimeError("boom")


def _veto(*args):
    raise PluginVeto("no")


@pytest.mark.parametrize("handler", [_boom, _veto, lambda *args: None, lambda *args: True, lambda *args: ["approved"]])
async def test_a_decision_that_fails_loads_nothing(runtime, plugin, project, shared, handler):
    (project / "CLAUDE.md").write_text(f"@{shared}/style.md")
    await runtime.trust.decide_external_imports(str(project), approve=True)
    record = plugin(lambda api: api.around("trust.external_imports", handler))
    assert "SHARED STYLE" not in await _prompt(runtime, project)
    assert await runtime.trust.external_imports(str(project)) == "declined"
    assert bool(record.errors) is (handler is not _veto)


@pytest.mark.parametrize(
    ("path", "network"),
    [("\\\\server\\share\\a", True), ("\\\\?\\UNC\\server\\a", True), ("\\\\?\\C:\\a", False),
     ("\\\\wsl$\\Ubuntu\\a", False), ("/NET/host/a", True), ("/network-files/a", False), ("/", False)],
)
def test_the_spellings_of_a_network_path(path, network):
    assert bool(_host(path)) is network


async def test_what_a_plugin_provides_is_not_asked_about(runtime, plugin, project, shared):
    def activate(api):
        api.registry("instructions.sources").add("wiki", lambda workspace: (shared / "style.md").read_text())
        api.filter("instructions.names", lambda names, **_: {"rules": (str(shared),)})

    plugin(activate)
    assert (await _prompt(runtime, project)).count("SHARED STYLE") == 2
    assert runtime.instructions.external == []
