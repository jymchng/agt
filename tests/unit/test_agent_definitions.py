"""Agent definitions: the Markdown-with-frontmatter loader behind ``/agents``.

A definition file is the difference between ``agent.spawn`` making a nameless
child and the session knowing *what kinds of agent exist*: the frontmatter is
the metadata the ``@`` popup and ``/agents defs`` read, and the body is the
subagent's system prompt. Almost nothing here is cosmetic:

* A file that cannot be read must be **reported**, not dropped, so a typo in
  one definition never silently removes an agent type from the session.
* Unknown fields must be **ignored but named** — Claude Code's
  ``sub-agents#frontmatter-reference`` says unknown keys are not errors, and
  "silently ignored" must not become "silently lost".
* Precedence must be **project over user on a name clash**, and the shadowed
  file must be named in the diagnostics so "my edit did nothing" has an answer.

The tests build their own workspaces under ``tmp_path`` and never look at a
real ``.agt/agents``: the loader's contract is about the files it is handed,
and a test that depended on the repo's own definitions would break the first
time someone added one.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from agt.agents.definitions import (
    AGENT_DIRS,
    MAX_NAME,
    DefinitionSet,
    load_definition,
    load_definitions,
    parse_frontmatter,
)

_FULL = """\
---
name: reviewer
description: Reviews a diff for correctness and style
model: sonnet
effort: high
color: blue
permissionMode: plan
isolation: worktree
background: true
omitClaudeMd: false
maxTurns: 12
tools: [Read, Grep, Bash]
disallowedTools: Write, Edit
skills: [release-notes]
---
You review code. Be specific and terse.

Prefer a small comment over a rewrite.
"""


def _write(directory: Path, filename: str, text: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / filename
    path.write_text(text, encoding="utf-8")
    return path


# ── a whole definition ───────────────────────────────────────────────────────


def test_every_supported_field_of_a_definition_is_read(tmp_path) -> None:
    """One file carrying the complete reference, because a field that is
    parsed by name is easy to break one at a time."""
    path = _write(tmp_path, "reviewer.md", _FULL)
    definition, problem = load_definition(path, source="project")

    assert problem is None
    assert definition is not None
    assert definition.name == "reviewer"
    assert definition.description == "Reviews a diff for correctness and style"
    assert definition.model == "sonnet"
    assert definition.effort == "high"
    assert definition.color == "blue"
    assert definition.permission_mode == "plan"
    assert definition.isolation == "worktree"
    assert definition.background is True
    assert definition.omit_claude_md is False
    assert definition.max_turns == 12
    assert definition.tools == ["Read", "Grep", "Bash"]
    assert definition.disallowed_tools == ["Write", "Edit"]
    assert definition.skills == ["release-notes"]
    assert definition.source == "project"
    assert definition.path == str(path)


def test_the_body_is_the_system_prompt_with_its_paragraphs_intact(tmp_path) -> None:
    """The body is what the agent *is*; collapsing its blank lines would send a
    different prompt than the file describes."""
    path = _write(tmp_path, "reviewer.md", _FULL)
    definition, _problem = load_definition(path)

    assert definition is not None
    assert definition.body == (
        "You review code. Be specific and terse.\n\nPrefer a small comment over a rewrite."
    )


def test_leading_and_trailing_blank_lines_around_the_body_are_dropped(tmp_path) -> None:
    """The blank line after the closing ``---`` is layout, not prompt."""
    path = _write(tmp_path, "tidy.md", "---\nname: tidy\ndescription: d\n---\n\n\n  indented\n\n\n")
    definition, _problem = load_definition(path)

    assert definition is not None
    assert definition.body == "  indented"


def test_raw_keeps_every_key_as_written(tmp_path) -> None:
    """``raw`` is the escape hatch that keeps an unsupported key from vanishing."""
    path = _write(tmp_path, "reviewer.md", "---\nname: r\ndescription: d\nfutureKey: on\n---\nbody\n")
    definition, _problem = load_definition(path)

    assert definition is not None
    assert definition.raw == {"name": "r", "description": "d", "futureKey": "on"}


# ── values: lists, booleans, numbers, quotes ─────────────────────────────────


def test_a_block_list_accumulates_every_dash_item() -> None:
    data, _body, problem = parse_frontmatter(
        "---\nname: n\ndescription: d\ntools:\n  - Read\n  - Grep\n  - Bash\n---\n"
    )
    assert problem is None
    assert data["tools"] == ["Read", "Grep", "Bash"]


def test_an_inline_list_may_be_bracketed_or_bare() -> None:
    bracketed, _body, _problem = parse_frontmatter(
        "---\nname: n\ndescription: d\nskills: [release, changelog]\n---\n"
    )
    bare, _body, _problem = parse_frontmatter("---\nname: n\ndescription: d\nskills: release, changelog\n---\n")

    assert bracketed["skills"] == ["release", "changelog"]
    assert bare["skills"] == ["release", "changelog"]


def test_quotes_inside_a_list_are_stripped() -> None:
    """``tools: ["Read", 'Grep']`` is what people write; the quotes are syntax."""
    data, _body, _problem = parse_frontmatter(
        '---\nname: n\ndescription: d\ntools: ["Read", \'Grep\', Bash]\n---\n'
    )
    assert data["tools"] == ["Read", "Grep", "Bash"]


def test_true_and_false_become_booleans_and_digits_become_an_int() -> None:
    """``background``/``omitClaudeMd`` are booleans and ``maxTurns`` is a count;
    a string in either place would render as truthy or not at all."""
    data, _body, _problem = parse_frontmatter(
        "---\nname: n\ndescription: d\nbackground: true\nomitClaudeMd: false\nmaxTurns: 5\n---\n"
    )
    assert data["background"] is True
    assert data["omitClaudeMd"] is False
    assert data["maxTurns"] == 5


def test_a_quoted_scalar_loses_only_its_quotes() -> None:
    data, _body, _problem = parse_frontmatter(
        '---\nname: "quoted name"\ndescription: \'it has: a colon\'\nmodel: "sonnet"\n---\n'
    )
    assert data["name"] == "quoted name"
    assert data["description"] == "it has: a colon"
    assert data["model"] == "sonnet"


def test_a_value_may_contain_a_colon() -> None:
    """``description: Fix: the parser`` must not be read as a nested key."""
    data, _body, _problem = parse_frontmatter(
        "---\nname: n\ndescription: Fix: the parser\n---\n"
    )
    assert data["description"] == "Fix: the parser"


def test_a_value_absent_from_the_file_is_empty_rather_than_wrong(tmp_path) -> None:
    """Everything not written stays empty/None: the loader never invents metadata."""
    path = _write(tmp_path, "minimal.md", "---\nname: minimal\ndescription: d\n---\nbody\n")
    definition, problem = load_definition(path)

    assert problem is None
    assert definition is not None
    assert definition.model == "" and definition.effort == "" and definition.color == ""
    assert definition.permission_mode == "" and definition.isolation == ""
    assert definition.background is False and definition.omit_claude_md is False
    assert definition.max_turns is None
    assert definition.tools == [] and definition.disallowed_tools == [] and definition.skills == []


# ── the frontmatter must be well-formed ──────────────────────────────────────


def test_a_file_without_frontmatter_is_reported_and_yields_nothing(tmp_path) -> None:
    """A plain Markdown file in the directory is not an agent; saying so is the
    only way a user learns why their definition never appeared."""
    path = _write(tmp_path, "notes.md", "# Just notes\n\nNothing to see.\n")
    definition, problem = load_definition(path)

    assert definition is None
    assert problem is not None
    assert "no frontmatter" in problem
    assert str(path) in problem


def test_an_unterminated_frontmatter_is_reported(tmp_path) -> None:
    """Without the closing ``---`` there is no body to tell from metadata."""
    path = _write(tmp_path, "broken.md", "---\nname: broken\ndescription: d\nbody, never closed\n")
    definition, problem = load_definition(path)

    assert definition is None
    assert problem is not None
    assert "not closed" in problem


def test_a_line_that_is_not_key_value_is_reported_with_its_line_number(tmp_path) -> None:
    """The line number is the whole value of this diagnostic."""
    path = _write(tmp_path, "broken.md", "---\nname: broken\ndescription d\n---\nbody\n")
    definition, problem = load_definition(path)

    assert definition is None
    assert problem is not None
    assert "`key: value`" in problem
    assert "line 3" in problem


def test_a_list_item_before_any_key_is_reported(tmp_path) -> None:
    path = _write(tmp_path, "broken.md", "---\n- Read\nname: broken\ndescription: d\n---\n")
    definition, problem = load_definition(path)

    assert definition is None
    assert problem is not None
    assert "no key" in problem


def test_a_missing_name_is_an_error(tmp_path) -> None:
    """An unnamed definition cannot be spawned or addressed, so it is not read."""
    path = _write(tmp_path, "anon.md", "---\ndescription: d\n---\nbody\n")
    definition, problem = load_definition(path)

    assert definition is None
    assert problem is not None
    assert "`name` is required" in problem


def test_a_blank_name_is_an_error(tmp_path) -> None:
    path = _write(tmp_path, "blank.md", '---\nname: "  "\ndescription: d\n---\nbody\n')
    definition, problem = load_definition(path)

    assert definition is None
    assert problem is not None
    assert "`name` is required" in problem


def test_a_missing_description_is_an_error(tmp_path) -> None:
    """The model chooses a definition by its description; without one the agent
    type is unreachable even though it loads."""
    path = _write(tmp_path, "nodesc.md", "---\nname: nodesc\n---\nbody\n")
    definition, problem = load_definition(path)

    assert definition is None
    assert problem is not None
    assert "`description` is required" in problem


def test_a_colon_in_the_name_is_an_error(tmp_path) -> None:
    """``name: a: b`` is either a typo or an attempt at namespacing; both would
    make ``@name`` ambiguous, so the reference forbids the colon."""
    path = _write(tmp_path, "colon.md", "---\nname: team:reviewer\ndescription: d\n---\nbody\n")
    definition, problem = load_definition(path)

    assert definition is None
    assert problem is not None
    assert "colon" in problem


def test_a_name_at_the_limit_is_accepted_and_one_past_it_is_not(tmp_path) -> None:
    at_limit = _write(tmp_path, "long.md", f"---\nname: {'a' * MAX_NAME}\ndescription: d\n---\nbody\n")
    over = _write(tmp_path, "toolong.md", f"---\nname: {'a' * (MAX_NAME + 1)}\ndescription: d\n---\nbody\n")

    good, good_problem = load_definition(at_limit)
    bad, bad_problem = load_definition(over)

    assert good_problem is None and good is not None and len(good.name) == MAX_NAME
    assert bad is None
    assert bad_problem is not None
    assert f"longer than {MAX_NAME}" in bad_problem


# ── tolerance: typos never stop the session ──────────────────────────────────


def test_an_unknown_field_is_ignored_but_named_in_the_diagnostic(tmp_path) -> None:
    """Claude Code ignores unknown keys; a user must still be told about the typo
    rather than watching the field do nothing."""
    path = _write(tmp_path, "typo.md", "---\nname: typo\ndescription: d\nmodle: sonnet\n---\nbody\n")
    definition, problem = load_definition(path)

    assert definition is not None, "a typo does not make the definition unreadable"
    assert definition.model == "", "the misspelt key sets nothing"
    assert definition.raw["modle"] == "sonnet", "and it is still visible in raw"
    assert problem is not None
    assert "modle" in problem
    assert "ignored unknown field" in problem


def test_a_comment_line_is_skipped_not_read_as_a_key() -> None:
    data, _body, problem = parse_frontmatter(
        "---\n# the name is required\nname: n\n# description too\ndescription: d\n---\n"
    )
    assert problem is None
    assert data == {"name": "n", "description": "d"}


def test_blank_lines_inside_the_frontmatter_are_skipped() -> None:
    data, _body, problem = parse_frontmatter("---\nname: n\n\ndescription: d\n\n---\n")
    assert problem is None
    assert data == {"name": "n", "description": "d"}


def test_crlf_line_endings_do_not_leak_into_values_or_the_body(tmp_path) -> None:
    """A definition written on Windows must read the same as one written here."""
    path = _write(tmp_path, "crlf.md", "---\r\nname: crlf\r\ndescription: d\r\ntools: [Read]\r\n---\r\nbody line\r\n")
    definition, problem = load_definition(path)

    assert problem is None
    assert definition is not None
    assert definition.name == "crlf"
    assert definition.description == "d"
    assert definition.tools == ["Read"]
    assert definition.body == "body line"


# ── discovery and precedence ─────────────────────────────────────────────────


def test_load_definitions_reads_every_markdown_file_and_sorts_the_names(tmp_path, monkeypatch) -> None:
    """The listing order is alphabetical so ``/agents defs`` and the popup are
    stable between two identical invocations."""
    monkeypatch.setattr("agt.agents.definitions.AGENT_DIRS", (("agents", "project"),))
    _write(tmp_path / "agents", "reviewer.md", "---\nname: reviewer\ndescription: d\n---\n")
    _write(tmp_path / "agents", "architect.md", "---\nname: architect\ndescription: d\n---\n")
    _write(tmp_path / "agents", "ignored.txt", "not markdown, not a definition\n")

    found = load_definitions(str(tmp_path))

    assert found.names() == ["architect", "reviewer"]
    assert found.get("reviewer") is not None
    assert found.get("nope") is None
    assert found.diagnostics == [], "nothing is wrong with these two files"


def test_a_definition_row_carries_what_the_tui_lists(tmp_path, monkeypatch) -> None:
    """``rows()`` is the daemon/TUI shape; a missing key renders as a blank column."""
    monkeypatch.setattr("agt.agents.definitions.AGENT_DIRS", (("agents", "project"),))
    _write(tmp_path / "agents", "reviewer.md", _FULL)

    rows = load_definitions(str(tmp_path)).rows()

    assert len(rows) == 1
    row = rows[0]
    assert row["name"] == "reviewer"
    assert row["description"].startswith("Reviews a diff")
    assert row["source"] == "project"
    assert row["model"] == "sonnet"
    assert row["effort"] == "high"
    assert row["color"] == "blue"
    assert row["tools"] == ["Read", "Grep", "Bash"]
    assert row["disallowed_tools"] == ["Write", "Edit"]
    assert set(row) == {
        "name",
        "description",
        "path",
        "source",
        "model",
        "effort",
        "color",
        "tools",
        "disallowed_tools",
    }


def test_a_project_definition_shadows_a_user_one_and_says_so(tmp_path, monkeypatch) -> None:
    """Project wins on a name clash — and the shadowed file is named, because
    "my edit did nothing" is otherwise unfalsifiable."""
    monkeypatch.setattr(
        "agt.agents.definitions.AGENT_DIRS",
        (("project/agents", "project"), ("user/agents", "user")),
    )
    project = _write(
        tmp_path / "project/agents", "reviewer.md", "---\nname: reviewer\ndescription: from project\n---\n"
    )
    user = _write(
        tmp_path / "user/agents", "reviewer.md", "---\nname: reviewer\ndescription: from user\n---\n"
    )

    found = load_definitions(str(tmp_path))

    assert found.names() == ["reviewer"]
    definition = found.get("reviewer")
    assert definition is not None
    assert definition.description == "from project"
    assert definition.source == "project"
    assert definition.path == str(project)
    shadow = [line for line in found.diagnostics if "shadowed" in line]
    assert len(shadow) == 1
    assert str(user) in shadow[0]
    assert str(project) in shadow[0]


def test_two_different_names_in_the_two_sources_both_load(tmp_path, monkeypatch) -> None:
    """Shadowing is per name: a user definition the project does not override
    must still be available, or installing a project would hide every
    personal agent type."""
    monkeypatch.setattr(
        "agt.agents.definitions.AGENT_DIRS",
        (("project/agents", "project"), ("user/agents", "user")),
    )
    _write(tmp_path / "project/agents", "project-only.md", "---\nname: project-only\ndescription: d\n---\n")
    _write(tmp_path / "user/agents", "personal.md", "---\nname: personal\ndescription: d\n---\n")

    found = load_definitions(str(tmp_path))

    assert found.names() == ["personal", "project-only"]
    assert found.get("personal") is not None
    assert found.get("personal").source == "user"  # type: ignore[union-attr]
    assert found.diagnostics == []


def test_a_broken_file_does_not_stop_the_others_from_loading(tmp_path, monkeypatch) -> None:
    """One unreadable definition must cost the session exactly one agent type."""
    monkeypatch.setattr("agt.agents.definitions.AGENT_DIRS", (("agents", "project"),))
    _write(tmp_path / "agents", "good.md", "---\nname: good\ndescription: d\n---\n")
    _write(tmp_path / "agents", "bad.md", "no frontmatter at all\n")

    found = load_definitions(str(tmp_path))

    assert found.names() == ["good"]
    assert len(found.diagnostics) == 1
    assert "bad.md" in found.diagnostics[0]


def test_an_unknown_field_still_surfaces_as_a_diagnostic_through_discovery(tmp_path, monkeypatch) -> None:
    """``load_definition`` returns a definition *and* a problem; discovery must
    keep both, otherwise the typo-ignored-but-reported rule dies at the seam."""
    monkeypatch.setattr("agt.agents.definitions.AGENT_DIRS", (("agents", "project"),))
    _write(tmp_path / "agents", "typo.md", "---\nname: typo\ndescription: d\nmodle: sonnet\n---\n")

    found = load_definitions(str(tmp_path))

    assert found.names() == ["typo"]
    assert any("ignored unknown field" in line for line in found.diagnostics)


def test_a_missing_workspace_and_missing_directories_yield_an_empty_set(tmp_path, monkeypatch) -> None:
    """A workspace with no ``.agt/agents`` is normal: the popup shows live agents
    only, and this must not raise."""
    monkeypatch.setattr("agt.agents.definitions.AGENT_DIRS", (("agents", "project"),))

    found = load_definitions(str(tmp_path))

    assert isinstance(found, DefinitionSet)
    assert found.names() == []
    assert found.rows() == []
    assert found.diagnostics == []


def test_an_empty_definition_set_is_usable() -> None:
    """The callers index into it unconditionally, so its defaults must hold."""
    empty = DefinitionSet()

    assert empty.names() == []
    assert empty.rows() == []
    assert empty.get("anything") is None


def test_the_project_directory_is_searched_before_the_user_one() -> None:
    """The order of ``AGENT_DIRS`` *is* the precedence rule (project first), so
    it is asserted where a reader will look for it."""
    assert AGENT_DIRS[0] == (".agt/agents", "project")
    assert AGENT_DIRS[1] == ("~/.config/agt/agents", "user")


@pytest.mark.parametrize("field", ["tools", "disallowedTools", "skills", "mcpServers"])
def test_each_documented_list_field_accepts_an_inline_list(field: str) -> None:
    """The four list fields are documented as lists; a scalar there would be
    iterated character by character later."""
    data, _body, problem = parse_frontmatter(f"---\nname: n\ndescription: d\n{field}: [a, b]\n---\n")

    assert problem is None
    assert data[field] == ["a", "b"]
