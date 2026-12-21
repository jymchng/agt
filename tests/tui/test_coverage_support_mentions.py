"""Coverage of the mention sources and reference extraction (``agt.tui.mentions``)."""

from __future__ import annotations

from agt.tui.file_mentions import FileMatch
from agt.tui.mentions import (
    file_entries_mention,
    file_references,
    files_mention,
    unknown_mention_at_start,
)


def test_files_mention_walks_a_real_tree_and_skips_generated_dirs(tmp_path):
    (tmp_path / "a.py").write_text("x")
    (tmp_path / ".hidden").write_text("x")
    (tmp_path / ".hidden_dir").mkdir()
    (tmp_path / ".hidden_dir" / "x.py").write_text("x")
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "j.js").write_text("x")
    (tmp_path / ".agt").mkdir()
    (tmp_path / ".agt" / "agent.md").write_text("x")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "b.py").write_text("x")

    paths = [row.label for row in files_mention(tmp_path, "", limit=100)]
    assert "a.py" in paths
    assert "sub/b.py" in paths
    assert ".agt/agent.md" in paths, "the session's own directory is allowed"
    assert ".hidden" not in paths, "hidden files are skipped"
    assert not any(path.startswith(".hidden_dir") for path in paths)
    assert not any(path.startswith("node_modules") for path in paths)


def test_files_mention_with_nowhere_to_look_is_empty(tmp_path):
    assert files_mention(None) == []
    a_file = tmp_path / "one.py"
    a_file.write_text("x")
    assert files_mention(a_file) == [], "a file is not a workspace"


def test_file_entries_mention_drops_a_row_whose_path_is_blank():
    rows = file_entries_mention(["   ", "real.py"])
    assert [row.label for row in rows] == ["real.py"]


def test_a_directory_row_completes_with_a_trailing_slash():
    rows = file_entries_mention([{"path": "src", "kind": "dir"}, {"path": "src/a.py", "kind": "file"}])
    by_label = {row.label: row for row in rows}
    assert by_label["src"].insert == "@src/"
    assert by_label["src"].kind == "dir"
    assert by_label["src/a.py"].insert == "@src/a.py"


def test_file_references_accept_string_entries_and_skip_blank_ones():
    refs = file_references(
        "@a.py @agent @missing",
        ["a.py", "", "b.py"],
        agents=[{"name": "agent"}],
    )
    assert refs == [{"path": "a.py", "kind": "file"}]


def test_file_references_reads_dict_entries_and_keeps_the_kind():
    refs = file_references("@pkg/", [{"path": "pkg", "kind": "dir"}])
    assert refs == [{"path": "pkg", "kind": "dir"}]


def test_unknown_mention_consults_the_listing_it_is_given():
    agents = [{"name": "reviewer"}]
    assert unknown_mention_at_start("@README.md look", agents, known_paths=[{"path": "README.md"}]) is None
    assert unknown_mention_at_start("@README.md look", agents, known_paths=[FileMatch("README.md")]) is None
    assert unknown_mention_at_start("@nope look", agents, known_paths=[{"path": "README.md"}]) == "nope"
