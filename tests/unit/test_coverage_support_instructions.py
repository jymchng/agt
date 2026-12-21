"""Coverage of instruction files, memory and the assembled prompt (WP2).

The chain is a promise about *order* and about what is silently skipped: a file
that cannot be read is a diagnostic, a duplicate is loaded once, an ``@import``
is expanded in place, and a host with no home directory has no user files to
read. Each test below is one of those promises.
"""

from __future__ import annotations

from pathlib import Path

from agt.config.paths import data_dir
from agt.instructions import BASE_SYSTEM_PROMPT, IMPORT_MAX_DEPTH, InstructionLoader


def _workspace(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    root.mkdir()
    return root


# ── discovery ──────────────────────────────────────────────────────────────


async def test_the_chain_runs_from_the_root_down_and_names_each_kind(tmp_path):
    root = _workspace(tmp_path)
    (tmp_path / "AGENTS.md").write_text("parent rules", encoding="utf-8")
    (root / "CLAUDE.md").write_text("project rules", encoding="utf-8")
    (root / "CLAUDE.local.md").write_text("local rules", encoding="utf-8")
    (root / ".agt" / "rules").mkdir(parents=True)
    (root / ".agt" / "rules" / "r1.md").write_text("rule one", encoding="utf-8")

    loader = InstructionLoader()
    files = loader.discover(str(root))
    by_name = {Path(item.path).name: item for item in files}

    assert by_name["CLAUDE.md"].kind == "project"
    assert by_name["CLAUDE.local.md"].kind == "local"
    assert by_name["r1.md"].kind == "rule"
    assert by_name["CLAUDE.md"].source == "claude"
    assert by_name["AGENTS.md"].source == "agt"
    assert by_name["CLAUDE.md"].tokens == (len("project rules") + 3) // 4
    names = [Path(item.path).name for item in files]
    assert names.index("AGENTS.md") < names.index("CLAUDE.md"), "parents come first"


async def test_a_file_that_cannot_be_read_is_a_diagnostic_not_a_failure(tmp_path, monkeypatch):
    root = _workspace(tmp_path)
    (root / "CLAUDE.md").write_text("rules", encoding="utf-8")
    real = Path.read_text

    def flaky(self, *args, **kwargs):
        if self.name == "CLAUDE.md":
            raise OSError("permission denied")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", flaky)
    loader = InstructionLoader()
    assert loader.discover(str(root)) == []
    assert any("could not read" in line for line in loader.diagnostics)


async def test_a_file_that_cannot_be_statted_is_skipped(tmp_path, monkeypatch):
    root = _workspace(tmp_path)
    (root / "CLAUDE.md").write_text("rules", encoding="utf-8")
    real = Path.is_file

    def flaky(self):
        if self.name == "CLAUDE.md":
            raise OSError("stat failed")
        return real(self)

    monkeypatch.setattr(Path, "is_file", flaky)
    assert InstructionLoader().discover(str(root)) == []


async def test_the_same_file_is_loaded_once(tmp_path):
    root = _workspace(tmp_path)
    (root / "CLAUDE.md").write_text("rules", encoding="utf-8")
    (root / "CLAUDE.local.md").symlink_to(root / "CLAUDE.md")
    files = InstructionLoader().discover(str(root))
    assert len(files) == 1
    assert files[0].kind == "project"


async def test_imports_are_expanded_in_place_and_missing_ones_dropped(tmp_path):
    root = _workspace(tmp_path)
    (root / "extra.md").write_text("extra body", encoding="utf-8")
    (root / "CLAUDE.md").write_text("before\n@extra.md\n@missing.md\nafter", encoding="utf-8")
    files = InstructionLoader().discover(str(root))
    content = next(item.content for item in files if item.path.endswith("CLAUDE.md"))
    assert "extra body" in content
    assert "@extra.md" not in content
    assert "@missing.md" not in content
    assert "before" in content and "after" in content


async def test_an_import_at_the_depth_limit_is_left_alone(tmp_path):
    root = _workspace(tmp_path)
    (root / "extra.md").write_text("extra body", encoding="utf-8")
    loader = InstructionLoader()
    assert (
        loader._expand_imports("@extra.md", root / "CLAUDE.md", set(), IMPORT_MAX_DEPTH)
        == "@extra.md"
    )


async def test_a_host_without_a_home_directory_has_no_user_files(tmp_path, monkeypatch):
    monkeypatch.setattr("agt.config.paths.home_or_none", lambda: None)
    loader = InstructionLoader()
    assert loader.discover(str(_workspace(tmp_path))) == []
    assert loader.memory_files(None) == []


# ── memory ────────────────────────────────────────────────────────────────


async def test_user_and_project_memory_are_read_and_listed(tmp_path):
    root = _workspace(tmp_path)
    user_file = Path.home() / ".config" / "agt" / "memory" / "MEMORY.md"
    user_file.parent.mkdir(parents=True)
    user_file.write_text("a user note", encoding="utf-8")
    memory_dir = root / ".agt" / "memory"
    memory_dir.mkdir(parents=True)
    (memory_dir / "MEMORY.md").write_text("a project note", encoding="utf-8")
    (memory_dir / "extra.md").write_text("another project note", encoding="utf-8")

    loader = InstructionLoader()
    memories = loader.memory_files(str(root))
    kinds = {(item.kind, Path(item.path).name) for item in memories}
    assert ("user", "MEMORY.md") in kinds
    assert ("project", "MEMORY.md") in kinds
    assert ("project", "extra.md") in kinds
    assert sum(1 for item in memories if Path(item.path).name == "MEMORY.md") == 2


async def test_agent_memory_is_its_own_kind(tmp_path):
    memories = InstructionLoader().memory_files(None, agent={"memory": "carry this"})
    assert [(item.kind, item.content) for item in memories] == [("agent", "carry this")]


async def test_a_note_written_to_project_memory_reads_back(tmp_path):
    root = _workspace(tmp_path)
    loader = InstructionLoader()
    written = loader.write_memory(str(root), "remember this")
    target = root / ".agt" / "memory" / "MEMORY.md"
    assert Path(written.path) == target
    assert "remember this" in target.read_text(encoding="utf-8")
    assert "- (" and ")" in target.read_text(encoding="utf-8")

    loader.write_memory(str(root), "and this too")
    content = target.read_text(encoding="utf-8")
    assert content.count("remember this") == 1
    assert "and this too" in content


async def test_a_note_written_to_user_memory_lands_under_home(tmp_path):
    loader = InstructionLoader()
    written = loader.write_memory(None, "user note")
    expected = Path.home() / ".config" / "agt" / "memory" / "MEMORY.md"
    assert Path(written.path) == expected
    assert "user note" in expected.read_text(encoding="utf-8")


async def test_a_host_without_a_home_writes_user_memory_to_the_data_dir(tmp_path, monkeypatch):
    monkeypatch.setattr("agt.config.paths.home_or_none", lambda: None)
    written = InstructionLoader().write_memory(None, "wasix note")
    assert str(written.path).startswith(str(data_dir()))
    assert Path(written.path).is_file()


# ── the system prompt ─────────────────────────────────────────────────────


async def test_the_prompt_carries_instructions_memory_and_skills(tmp_path):
    root = _workspace(tmp_path)
    (root / "CLAUDE.md").write_text("project rules", encoding="utf-8")
    loader = InstructionLoader()
    prompt = await loader.system_prompt(
        workspace=str(root),
        agent={"memory": "agent note"},
        skills=[{"name": "pdf", "description": "Read PDFs"}],
    )
    assert BASE_SYSTEM_PROMPT in prompt
    assert "# Instructions" in prompt
    assert "project rules" in prompt
    assert "# Memory" in prompt
    assert "agent note" in prompt
    assert "(agent)" in prompt
    assert "# Skills" in prompt
    assert "- pdf: Read PDFs" in prompt
    assert loader.loaded and loader.memory


async def test_the_prompt_asks_the_runtime_for_the_workspace_only_when_it_must(tmp_path):
    root = _workspace(tmp_path)
    (root / "CLAUDE.md").write_text("project rules", encoding="utf-8")
    asked: list[str] = []

    class Resolver:
        async def _resolve_session_workspace(self, session_id: str) -> str | None:
            asked.append(session_id)
            return str(root)

    loader = InstructionLoader(runtime=Resolver())
    prompt = await loader.system_prompt(session_id="ses_1")
    assert "project rules" in prompt
    assert asked == ["ses_1"]

    asked.clear()
    await loader.system_prompt(session_id="ses_1", workspace=str(root))
    assert asked == [], "a known workspace is not resolved again"


async def test_a_definition_body_joins_the_prompt_and_can_omit_instructions(tmp_path):
    root = _workspace(tmp_path)
    (root / "CLAUDE.md").write_text("project rules", encoding="utf-8")
    agents = root / ".agt" / "agents"
    agents.mkdir(parents=True)
    (agents / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Reviews code\n---\n\nReview carefully.\n",
        encoding="utf-8",
    )
    (agents / "silent.md").write_text(
        "---\nname: silent\ndescription: Says little\nomitClaudeMd: true\n---\n\nBe quiet.\n",
        encoding="utf-8",
    )

    loader = InstructionLoader()
    prompt = await loader.system_prompt(workspace=str(root), agent={"definition": "reviewer"})
    assert "# Agent: reviewer" in prompt
    assert "Reviews code" in prompt
    assert "Review carefully." in prompt
    assert "# Instructions" in prompt

    silent = await loader.system_prompt(workspace=str(root), agent={"definition": "silent"})
    assert "# Agent: silent" in silent
    assert "# Instructions" not in silent
    assert loader.loaded == [], "an omitting definition clears what was loaded"

    unnamed = await loader.system_prompt(workspace=str(root), agent={"definition": "   "})
    assert "# Agent:" not in unnamed


def test_the_listing_names_loaded_files_and_memory(tmp_path):
    loader = InstructionLoader()
    loader.loaded = loader.discover(str(_workspace(tmp_path)))
    loader.memory = loader.memory_files(None, agent={"memory": "note"})
    rows = loader.listing()
    assert any(row["kind"] == "memory:agent" for row in rows)
    assert all({"path", "kind", "tokens"} <= set(row) for row in rows)
