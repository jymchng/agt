"""Coverage of the workspace listing's edges (``agt.workspaces.listing``).

The happy paths are covered by ``tests/unit/test_workspace_listing.py``; this
file goes after the branches it does not reach: the gitignore translator's
wildcards and classes, a nested ignore file, a git invocation that fails or
hangs, an unreadable directory, and a listing with nowhere to look.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from agt.workspaces import listing as listing_mod
from agt.workspaces.listing import (
    ListingEntry,
    _compile,
    _read_rules,
    _rule_matches,
    collect,
    git_entries,
    walk_entries,
)


def _gitignore(directory: Path, text: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / ".gitignore").write_text(text, encoding="utf-8")


def _touch(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x", encoding="utf-8")


# ── rows and the ignore grammar ─────────────────────────────────────────────


def test_an_entry_keeps_its_size_on_the_wire_dict_only_when_known():
    assert ListingEntry("a.py").to_dict() == {"path": "a.py", "kind": "file"}
    assert ListingEntry("a.py", "file", 12).to_dict() == {"path": "a.py", "kind": "file", "size": 12}


def test_a_double_star_crosses_directories_but_a_single_star_does_not():
    crossing = _compile("logs/**/debug.log", "")
    assert _rule_matches(crossing, "logs/a/b/debug.log", False)
    assert _rule_matches(crossing, "logs/debug.log", False), "**/ may match zero directories"
    single = _compile("logs/*.log", "")
    assert _rule_matches(single, "logs/a.log", False)
    assert not _rule_matches(single, "logs/a/b.log", False)


def test_question_marks_and_bracket_classes_match_one_name():
    question = _compile("file?.txt", "")
    assert _rule_matches(question, "file1.txt", False)
    assert not _rule_matches(question, "file12.txt", False)
    bracket = _compile("[ab].txt", "")
    assert _rule_matches(bracket, "a.txt", False)
    assert not _rule_matches(bracket, "c.txt", False)


def test_an_unclosed_bracket_is_a_literal():
    rule = _compile("weird[", "")
    assert _rule_matches(rule, "weird[", False)


def test_a_nested_ignore_file_is_anchored_to_its_own_directory(tmp_path):
    root = tmp_path / "root"
    _gitignore(root / "sub", "*.log\n")
    _touch(root / "sub" / "kept_here.log")
    _touch(root / "kept.log")
    paths = {entry.path for entry in walk_entries(root)}
    assert "sub/kept_here.log" not in paths
    assert "kept.log" in paths, "the nested rule does not reach the root"

    rules = _read_rules(root / "sub", "sub/")
    assert _rule_matches(rules[0], "sub", True) is False, "a rule never matches its own directory"


def test_an_anchored_directory_rule_hides_everything_beneath_it(tmp_path):
    root = tmp_path / "root"
    _gitignore(root, "/dist/\n")
    _touch(root / "dist" / "x" / "y.py")
    _touch(root / "keep.py")
    paths = {entry.path for entry in walk_entries(root)}
    assert "dist" not in paths
    assert not any(path.startswith("dist/") for path in paths)
    assert "keep.py" in paths


def test_escaped_markers_are_literal_names(tmp_path):
    root = tmp_path / "root"
    _gitignore(root, "\\!important.txt\n\\#notes.txt\n")
    _touch(root / "!important.txt")
    _touch(root / "#notes.txt")
    _touch(root / "kept.txt")
    paths = {entry.path for entry in walk_entries(root)}
    assert "!important.txt" not in paths
    assert "#notes.txt" not in paths
    assert "kept.txt" in paths


def test_a_rule_with_nothing_left_is_ignored(tmp_path):
    root = tmp_path / "root"
    _gitignore(root, "/\n!\n# a comment\n\n")
    _touch(root / "a.py")
    paths = {entry.path for entry in walk_entries(root)}
    assert "a.py" in paths


# ── sources ────────────────────────────────────────────────────────────────


def test_a_git_invocation_that_fails_or_hangs_is_none(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    _touch(repo / "a.py")

    def boom(*_args, **_kwargs):
        raise OSError("no git here")

    monkeypatch.setattr(listing_mod.subprocess, "run", boom)
    assert git_entries(repo) is None
    assert collect(repo)["source"] == "walk", "the walk takes over"

    def hang(*_args, **_kwargs):
        raise subprocess.TimeoutExpired("git", 5)

    monkeypatch.setattr(listing_mod.subprocess, "run", hang)
    assert git_entries(repo) is None


def test_a_non_zero_git_exit_is_none_not_an_empty_listing(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    monkeypatch.setattr(
        listing_mod.subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess([], 1, b"", b"fatal"),
    )
    assert git_entries(repo) is None


def test_git_entries_skips_deep_paths_and_generated_directories(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / ".git").mkdir(parents=True)
    output = b"a.py\0deep/x/z.py\0node_modules/j.js\0"
    monkeypatch.setattr(
        listing_mod.subprocess,
        "run",
        lambda *_a, **_k: subprocess.CompletedProcess([], 0, output, b""),
    )
    assert [entry.path for entry in git_entries(repo, max_depth=2)] == ["a.py"]


def test_a_missing_root_lists_nothing(tmp_path):
    result = collect(tmp_path / "nope")
    assert result["entries"] == []
    assert result["source"] == "none"
    assert result["truncated"] is False


def test_directory_rows_can_push_the_listing_over_the_cap(tmp_path):
    root = tmp_path / "root"
    for index in range(5):
        _touch(root / f"d{index}" / "f.txt")
    result = collect(root, max_entries=3, include_dirs=True)
    assert result["truncated"] is True
    assert len(result["entries"]) <= 3


def test_the_query_prefilter_keeps_substrings_and_subsequences(tmp_path):
    for name in ("composer.py", "commands_data.py", "unrelated.txt"):
        _touch(tmp_path / name)
    subsequence = {row["path"] for row in collect(tmp_path, query="cmpsr")["entries"]}
    assert "composer.py" in subsequence
    assert "unrelated.txt" not in subsequence
    substring = {row["path"] for row in collect(tmp_path, query="data")["entries"]}
    assert "commands_data.py" in substring
    assert collect(tmp_path, query="zzz")["entries"] == []


# ── the walk's defensive branches ──────────────────────────────────────────


def test_an_unreadable_directory_is_skipped(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _touch(root / "ok.py")
    _touch(root / "unreadable" / "inside.py")
    real_iterdir = Path.iterdir

    def flaky(self):
        if self.name == "unreadable":
            raise OSError("permission denied")
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", flaky)
    paths = {entry.path for entry in walk_entries(root)}
    assert "ok.py" in paths
    assert "unreadable" in paths, "the directory itself is listed"
    assert not any(path.startswith("unreadable/") for path in paths), "its contents are not"


def test_an_entry_whose_kind_cannot_be_read_is_skipped(tmp_path, monkeypatch):
    root = tmp_path / "root"
    _touch(root / "ok.py")
    (root / "trap").mkdir()
    real_is_dir = Path.is_dir

    def flaky(self):
        if self.name == "trap":
            raise OSError("stat failed")
        return real_is_dir(self)

    monkeypatch.setattr(Path, "is_dir", flaky)
    paths = {entry.path for entry in walk_entries(root)}
    assert "ok.py" in paths
    assert "trap" not in paths


def test_hidden_directories_are_skipped_and_non_files_are_not_listed(tmp_path):
    import os

    root = tmp_path / "root"
    _touch(root / ".secret" / "x.py")
    _touch(root / "kept.py")
    os.mkfifo(root / "pipe")
    (root / "broken").symlink_to(root / "does-not-exist")
    paths = {entry.path for entry in walk_entries(root)}
    assert paths == {"kept.py"}


@pytest.mark.parametrize("name", ["a.py", "b/c.py"])
def test_the_listing_is_always_root_relative(tmp_path, name):
    root = tmp_path / "root"
    _touch(root / name)
    for entry in walk_entries(root):
        assert not Path(entry.path).is_absolute()
