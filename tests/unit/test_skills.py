"""Skill package discovery and reload semantics."""

from pathlib import Path

from agt.skills.discovery import load_skill, load_skills
from agt.skills.registry import SkillRegistry


def _skill(root: Path, folder: str, *, name: str, description: str = "Example", body: str = "Do it") -> Path:
    directory = root / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "SKILL.md"
    path.write_text(f"---\nname: {name}\ndescription: {description}\n---\n{body}\n", encoding="utf-8")
    return path


def test_load_skill_extracts_body_and_invocation_metadata(tmp_path: Path) -> None:
    path = tmp_path / "SKILL.md"
    path.write_text(
        "---\nname: pdf\ndescription: Read PDFs\nwhen-to-use: User asks about PDFs\n"
        "argument-hint: <file>\nuser-invocable: false\ndisable-model-invocation: true\n---\n\nRead it.\n",
        encoding="utf-8",
    )

    skill, problem = load_skill(path)

    assert problem is None and skill is not None
    assert skill.body == "Read it."
    assert skill.when_to_use == "User asks about PDFs"
    assert skill.argument_hint == "<file>"
    assert not skill.user_invocable and not skill.model_invocable
    assert skill.tokens > 0


def test_project_skill_shadows_user_and_reports_diagnostic(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("agt.skills.discovery.SKILL_DIRS", (("project", "project"), ("user", "user")))
    project = _skill(tmp_path, "project/pdf", name="pdf", description="Project")
    user = _skill(tmp_path, "user/pdf", name="pdf", description="User")

    found = load_skills(str(tmp_path))

    assert found.get("pdf").description == "Project"
    assert found.get("pdf").path == str(project)
    assert any(str(user) in line and "shadowed" in line for line in found.diagnostics)


def test_bad_skill_is_diagnostic_and_does_not_hide_good_skill(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("agt.skills.discovery.SKILL_DIRS", (("skills", "project"),))
    _skill(tmp_path, "skills/good", name="good")
    bad = tmp_path / "skills/bad/SKILL.md"
    bad.parent.mkdir()
    bad.write_text("plain markdown", encoding="utf-8")

    found = load_skills(str(tmp_path))

    assert found.names() == ["good"]
    assert any(str(bad) in line for line in found.diagnostics)


def test_registry_caches_lists_and_reload_picks_up_disk_changes(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr("agt.skills.discovery.SKILL_DIRS", (("skills", "project"),))
    registry = SkillRegistry()
    path = _skill(tmp_path, "skills/one", name="one")

    assert registry.cached(str(tmp_path)).names() == ["one"]
    _skill(tmp_path, "skills/two", name="two")
    assert registry.cached(str(tmp_path)).names() == ["one"]
    assert registry.reload(str(tmp_path)).names() == ["one", "two"]
    assert registry.scans == 2
    assert registry.cached(str(tmp_path)).get("one").path == str(path)
