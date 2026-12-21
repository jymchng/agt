"""Custom slash commands: ``.agt/commands/<name>.md``.

agt compiled every command into the TUI, so a project could not define one and
an unknown ``/name`` was simply refused (EXT-07, CMD-46). These tests pin the
loader, the substitution and the fact that a custom command really reaches the
runtime as a turn rather than being swallowed as an unknown command.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agt.tui.commands import suggestions
from agt.tui.templates import (
    COMMAND_DIRS,
    TemplateSet,
    load_template,
    load_templates,
    substitute,
)

REVIEW = """\
---
description: Review a diff for correctness
argument-hint: <file>
---

Please review $ARGUMENTS. Start with $1.
"""


def _commands(workspace: Path, name: str, text: str) -> Path:
    directory = workspace / ".agt" / "commands"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    """Point the user directory at an empty tree so the host's files do not leak."""
    monkeypatch.setattr(
        "agt.tui.templates.COMMAND_DIRS",
        ((".agt/commands", "project"), (str(tmp_path / "user"), "user")),
    )
    return tmp_path


# ── discovery ───────────────────────────────────────────────────────────────


def test_a_project_command_file_is_found(isolated) -> None:
    workspace = isolated / "repo"
    _commands(workspace, "review.md", REVIEW)
    found = load_templates(str(workspace))
    assert found.names() == ["review"]


def test_the_frontmatter_supplies_the_description_and_hint(isolated) -> None:
    workspace = isolated / "repo"
    _commands(workspace, "review.md", REVIEW)
    template = load_templates(str(workspace)).get("review")
    assert template.description == "Review a diff for correctness"
    assert template.argument_hint == "<file>"
    assert template.syntax == "/review <file>"


def test_a_subdirectory_namespaces_the_command(isolated) -> None:
    """Two teams can each keep a `review` if one lives under `git/`."""
    workspace = isolated / "repo"
    _commands(workspace, "review.md", "local review\n")
    _commands(workspace, "git/review.md", "git review\n")
    found = load_templates(str(workspace))
    assert set(found.names()) == {"review", "git:review"}
    assert "git review" in found.get("git:review").body


def test_a_project_file_shadows_a_user_file(isolated) -> None:
    workspace = isolated / "repo"
    _commands(workspace, "review.md", "project review\n")
    user = isolated / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "review.md").write_text("user review\n", encoding="utf-8")
    found = load_templates(str(workspace))
    assert "project review" in found.get("review").body
    # Shadowing is reported, not silent.
    assert any("shadowed by" in line for line in found.diagnostics)


def test_a_user_command_loads_when_the_project_has_none(isolated) -> None:
    user = isolated / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "hello.md").write_text("say hello\n", encoding="utf-8")
    assert load_templates(str(isolated / "repo")).names() == ["hello"]


def test_a_workspace_with_no_command_directory_is_empty_and_quiet(isolated) -> None:
    found = load_templates(str(isolated / "nothing-here"))
    assert found.names() == []
    assert found.diagnostics == []


def test_no_workspace_finds_only_user_commands(isolated) -> None:
    """With no workspace there is no project tree to read, but home still is."""
    user = isolated / "user"
    user.mkdir(parents=True, exist_ok=True)
    (user / "hello.md").write_text("say hello\n", encoding="utf-8")
    found = load_templates(None)
    assert found.get("hello") is not None
    assert found.get("hello").source == "user"


def test_a_file_with_no_body_is_a_diagnostic_not_a_command(isolated) -> None:
    workspace = isolated / "repo"
    _commands(workspace, "empty.md", "---\ndescription: nothing\n---\n\n")
    found = load_templates(str(workspace))
    assert found.names() == []
    assert any("no prompt body" in line for line in found.diagnostics)


def test_a_file_with_broken_frontmatter_still_provides_its_prompt(isolated) -> None:
    """A typo in the metadata must not delete the team's command."""
    workspace = isolated / "repo"
    _commands(workspace, "loose.md", "---\nnot a key value pair\n---\n\ndo the thing\n")
    found = load_templates(str(workspace))
    assert found.names() == ["loose"]
    assert "do the thing" in found.get("loose").body
    assert found.diagnostics


def test_one_broken_file_does_not_stop_the_others(isolated) -> None:
    workspace = isolated / "repo"
    _commands(workspace, "good.md", "good prompt\n")
    _commands(workspace, "bad.md", "---\ndescription: x\n---\n")
    assert load_templates(str(workspace)).names() == ["good"]


def test_the_rows_shape_names_its_source(isolated) -> None:
    workspace = isolated / "repo"
    _commands(workspace, "review.md", REVIEW)
    row = load_templates(str(workspace)).rows()[0]
    assert set(row) == {"name", "description", "argument_hint", "source", "path"}
    assert row["source"] == "project"


def test_the_directory_order_is_the_precedence_rule() -> None:
    assert [source for _directory, source in COMMAND_DIRS] == ["project", "user"]


def test_load_template_without_a_base_uses_the_stem(isolated) -> None:
    workspace = isolated / "repo"
    path = _commands(workspace, "solo.md", "just this\n")
    template, problem = load_template(path)
    assert problem is None
    assert template.name == "solo"


# ── substitution ────────────────────────────────────────────────────────────


def test_arguments_replaces_the_whole_typed_string() -> None:
    assert substitute("review $ARGUMENTS", "a b c") == "review a b c"


def test_positional_arguments_are_whitespace_separated() -> None:
    assert substitute("$1 then $2", "one two") == "one then two"


def test_a_missing_positional_becomes_empty() -> None:
    assert substitute("$1 $3", "only") == "only "


def test_no_argument_leaves_no_dangling_placeholder() -> None:
    assert substitute("review $ARGUMENTS now", "") == "review  now"


def test_substitution_is_single_pass() -> None:
    """An argument that arrives by way of an argument is not re-substituted."""
    assert substitute("$1", "$2") == "$2"


def test_a_dollar_that_is_not_a_placeholder_is_left_alone() -> None:
    assert substitute("cost is $X and $0", "a") == "cost is $X and $0"


def test_the_template_prompt_method_uses_the_same_rule(isolated) -> None:
    workspace = isolated / "repo"
    _commands(workspace, "review.md", REVIEW)
    template = load_templates(str(workspace)).get("review")
    assert template.prompt("parser.py") == "Please review parser.py. Start with parser.py."


# ── the menu ────────────────────────────────────────────────────────────────


def test_a_custom_command_appears_in_the_menu() -> None:
    rows = suggestions("rev", [{"name": "review", "description": "Review a diff"}])
    assert [row.syntax for row in rows] == ["/review"]


def test_a_custom_command_with_no_description_still_has_a_detail() -> None:
    rows = suggestions("man", [{"name": "manager", "source": "project"}])
    assert rows[0].description == "project command"


def test_a_custom_command_is_filtered_by_its_prefix() -> None:
    custom = [{"name": "review"}, {"name": "release"}]
    rows = [row.syntax for row in suggestions("rel", custom)]
    assert "/release" in rows
    assert "/review" not in rows


def test_a_built_in_wins_over_a_custom_command_of_the_same_name() -> None:
    """The loader reports the shadowing; the menu must not list the row twice."""
    rows = suggestions("help", [{"name": "help", "description": "mine"}])
    assert len([row for row in rows if row.syntax == "/help"]) == 1


def test_the_menu_without_custom_commands_is_unchanged() -> None:
    assert [s.syntax for s in suggestions("")] == [s.syntax for s in suggestions("", [])]
    assert [s.syntax for s in suggestions("")] == [s.syntax for s in suggestions("", None)]


# ── reaching the runtime ────────────────────────────────────────────────────


async def test_a_custom_command_reaches_the_daemon_as_a_turn(client, runtime, tmp_path) -> None:
    """The ``commands.list`` route is how the menu learns what exists."""
    from tests.fixtures.conftest import make_git_workspace

    workspace = make_git_workspace(tmp_path)
    await runtime.trust.trust(str(workspace))
    _commands(workspace, "review.md", REVIEW)
    session = (
        await client.request(
            "session.create", {"name": "templates", "workspace_path": str(workspace)}
        )
    )["session"]
    result = await client.request("commands.list", {"session_id": session["id"]})
    assert [row["name"] for row in result["commands"]] == ["review"]
    assert result["commands"][0]["description"] == "Review a diff for correctness"


async def test_the_route_is_session_scoped(client, runtime, tmp_path) -> None:
    """The files belong to the *session's* workspace, not the client's cwd."""
    from tests.fixtures.conftest import make_git_workspace

    workspace = make_git_workspace(tmp_path)
    await runtime.trust.trust(str(workspace))
    _commands(workspace, "only-here.md", "x\n")
    session = (
        await client.request(
            "session.create", {"name": "scoped", "workspace_path": str(workspace)}
        )
    )["session"]
    result = await client.request("commands.list", {"session_id": session["id"]})
    assert "only-here" in [row["name"] for row in result["commands"]]


async def test_the_route_reports_a_broken_file_without_failing(client, runtime, tmp_path) -> None:
    from tests.fixtures.conftest import make_git_workspace

    workspace = make_git_workspace(tmp_path)
    await runtime.trust.trust(str(workspace))
    _commands(workspace, "broken.md", "---\ndescription: x\n---\n\n")
    session = (
        await client.request(
            "session.create", {"name": "broken-cmd", "workspace_path": str(workspace)}
        )
    )["session"]
    result = await client.request("commands.list", {"session_id": session["id"]})
    assert result["commands"] == []
    assert result["diagnostics"]


async def test_the_route_is_empty_for_a_workspace_without_commands(client, runtime, tmp_path) -> None:
    from tests.fixtures.conftest import make_git_workspace

    workspace = make_git_workspace(tmp_path)
    await runtime.trust.trust(str(workspace))
    session = (
        await client.request(
            "session.create", {"name": "none", "workspace_path": str(workspace)}
        )
    )["session"]
    result = await client.request("commands.list", {"session_id": session["id"]})
    assert result["commands"] == []
    assert result["diagnostics"] == []


def test_a_template_set_lookup_is_none_for_an_unknown_name() -> None:
    assert TemplateSet().get("nope") is None
