"""The workspace listing behind ``@`` and the structured reference (COMP-17).

Three claims are checked here, and each is a way the feature fails on a real
checkout rather than in a demo:

1. **The listing is bounded and confined.** A million files must not stall the
   keystroke, and a symlink out of the workspace must not turn the listing into
   a tour of ``/``.
2. **``.gitignore`` is honoured** both ways: ``git ls-files`` inside a
   repository, our own walk outside one.
3. **A reference is a path the daemon validated**, and what the model receives
   is the file's text in a tagged block — not just the words ``@file``.
"""

from __future__ import annotations

import subprocess

import pytest

from agt.exceptions import AgtError, PathSafetyError
from agt.workspaces.listing import (
    MAX_DEPTH,
    SKIP_DIRS,
    collect,
    derive_directories,
    walk_entries,
)
from agt.workspaces.references import (
    MAX_REFERENCES,
    FileReference,
    parse_references,
    render_references,
    resolve_reference,
)


def _git(repo, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


def _repo(tmp_path):
    repo = tmp_path / "project"
    repo.mkdir()
    _git(repo, "init", "-q")
    _git(repo, "config", "user.email", "t@agt.local")
    _git(repo, "config", "user.name", "agt test")
    return repo


# ── the listing: confinement and bounds ──────────────────────────────────────


def test_a_listing_stays_inside_the_root(tmp_path) -> None:
    """A walk never descends a symlink, so ``@`` cannot list ``/etc``.

    The listing is the model's view of "the workspace"; following a symlink out
    of it would make a mention of ``@outside`` read a file the user never
    shared.
    """
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("nope\n")
    root = tmp_path / "root"
    root.mkdir()
    (root / "inside.txt").write_text("yes\n")
    (root / "escape").symlink_to(outside)

    listing = collect(root)
    paths = {entry["path"] for entry in listing["entries"]}
    assert "inside.txt" in paths
    assert "escape" in paths, "the link itself is listed"
    assert "escape/secret.txt" not in paths, "but it is never entered"


def test_the_listing_is_capped_and_says_so(tmp_path) -> None:
    """``truncated`` is the honest half of a cap: a partial list, labelled."""
    root = tmp_path / "many"
    root.mkdir()
    for index in range(30):
        (root / f"f{index:02}.txt").write_text("x")
    listing = collect(root, max_entries=10)
    assert len(listing["entries"]) <= 10
    assert listing["truncated"] is True
    tiny = collect(root, max_entries=10_000)
    assert tiny["truncated"] is False


def test_the_walk_stops_at_the_depth_limit(tmp_path) -> None:
    deep = tmp_path / "deep"
    node = deep
    for index in range(MAX_DEPTH + 3):
        node = node / f"d{index}"
    node.mkdir(parents=True)
    (node / "leaf.txt").write_text("x")
    entries = walk_entries(deep)
    assert all(len(entry.path.split("/")) <= MAX_DEPTH for entry in entries)


def test_generated_directories_are_skipped(tmp_path) -> None:
    root = tmp_path / "skip"
    root.mkdir()
    (root / "keep.py").write_text("x")
    for name in (".venv", "node_modules", "__pycache__"):
        directory = root / name
        directory.mkdir()
        (directory / "junk.py").write_text("x")
    paths = {entry.path for entry in walk_entries(root)}
    assert paths == {"keep.py"}
    assert ".venv" in SKIP_DIRS


def test_a_huge_tree_is_bounded_by_the_cap(tmp_path) -> None:
    """Bounded at the entry cap even with directories interleaved."""
    root = tmp_path / "big"
    root.mkdir()
    for index in range(200):
        (root / f"n{index}.txt").write_text("x")
    listing = collect(root, max_entries=50, include_dirs=False)
    assert len(listing["entries"]) == 50
    assert listing["truncated"] is True


# ── gitignore ────────────────────────────────────────────────────────────────


def test_a_git_listing_honours_gitignore(tmp_path) -> None:
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text("*.log\nbuild/\n")
    (repo / "kept.py").write_text("x")
    (repo / "noise.log").write_text("x")
    (repo / "build").mkdir()
    (repo / "build" / "out.bin").write_text("x")
    _git(repo, "add", "kept.py")
    _git(repo, "commit", "-q", "-m", "init")

    listing = collect(repo)
    paths = {entry["path"] for entry in listing["entries"]}
    assert listing["source"] == "git"
    assert "kept.py" in paths
    assert "noise.log" not in paths
    assert "build/out.bin" not in paths


def test_a_tracked_file_is_listed_even_when_it_is_ignored(tmp_path) -> None:
    """``git ls-files --cached``: tracked beats ignored, as git itself says."""
    repo = _repo(tmp_path)
    (repo / ".gitignore").write_text("*.log\n")
    (repo / "tracked.log").write_text("x")
    _git(repo, "add", "-f", "tracked.log")
    _git(repo, "commit", "-q", "-m", "init")
    paths = {entry["path"] for entry in collect(repo)["entries"]}
    assert "tracked.log" in paths


def test_the_walk_honours_gitignore_outside_a_repository(tmp_path) -> None:
    root = tmp_path / "plain"
    root.mkdir()
    (root / ".gitignore").write_text("*.pyc\nsecret/\n!keep.pyc\n")
    (root / "a.py").write_text("x")
    (root / "a.pyc").write_text("x")
    (root / "keep.pyc").write_text("x")
    (root / "secret").mkdir()
    (root / "secret" / "s.txt").write_text("x")
    paths = {entry.path for entry in walk_entries(root)}
    assert "a.py" in paths
    assert "a.pyc" not in paths
    assert "keep.pyc" in paths, "the negation wins, as in git"
    assert not any(path.startswith("secret/") for path in paths)


def test_the_setting_can_turn_gitignore_off(tmp_path) -> None:
    """``honour_gitignore=False`` is the escape hatch for a hidden-but-wanted file."""
    root = tmp_path / "plain"
    root.mkdir()
    (root / ".gitignore").write_text("*.log\n")
    (root / "kept.log").write_text("x")
    ignored = {entry.path for entry in walk_entries(root)}
    assert "kept.log" not in ignored
    everything = {entry.path for entry in walk_entries(root, honour_gitignore=False)}
    assert "kept.log" in everything


def test_directories_are_offered_as_well_as_files(tmp_path) -> None:
    root = tmp_path / "tree"
    (root / "src" / "agt").mkdir(parents=True)
    (root / "src" / "agt" / "app.py").write_text("x")
    listing = collect(root)
    dirs = {entry["path"] for entry in listing["entries"] if entry["kind"] == "dir"}
    files = {entry["path"] for entry in listing["entries"] if entry["kind"] == "file"}
    assert {"src", "src/agt"} <= dirs
    assert "src/agt/app.py" in files


def test_derive_directories_needs_no_second_walk() -> None:
    from agt.workspaces.listing import ListingEntry

    entries = [ListingEntry("a/b/c.py"), ListingEntry("d/e.py")]
    dirs = {entry.path for entry in derive_directories(entries)}
    assert dirs == {"a", "a/b", "d"}


# ── references ───────────────────────────────────────────────────────────────


def test_a_reference_is_workspace_relative(tmp_path) -> None:
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x")
    reference = resolve_reference(tmp_path, "src/a.py")
    assert reference.path == "src/a.py"
    assert reference.kind == "file"


def test_a_reference_that_escapes_the_workspace_is_refused(tmp_path) -> None:
    root = tmp_path / "root"
    root.mkdir()
    (tmp_path / "outside.txt").write_text("x")
    with pytest.raises(PathSafetyError):
        resolve_reference(root, "../outside.txt")


def test_a_symlink_out_of_the_workspace_is_refused(tmp_path) -> None:
    outside = tmp_path / "outside.txt"
    outside.write_text("x")
    root = tmp_path / "root"
    root.mkdir()
    (root / "link.txt").symlink_to(outside)
    with pytest.raises(PathSafetyError):
        resolve_reference(root, "link.txt")


def test_a_missing_reference_is_an_error_not_silence(tmp_path) -> None:
    with pytest.raises(AgtError):
        resolve_reference(tmp_path, "nope.py")


def test_duplicate_references_collapse_in_order(tmp_path) -> None:
    (tmp_path / "a.py").write_text("x")
    (tmp_path / "b.py").write_text("x")
    references = parse_references(tmp_path, ["a.py", {"path": "a.py"}, "b.py"])
    assert [reference.path for reference in references] == ["a.py", "b.py"]


def test_a_turn_cannot_carry_unlimited_references(tmp_path) -> None:
    for index in range(MAX_REFERENCES + 5):
        (tmp_path / f"f{index}.py").write_text("x")
    references = parse_references(tmp_path, [f"f{index}.py" for index in range(MAX_REFERENCES + 5)])
    assert len(references) == MAX_REFERENCES


def test_the_rendered_block_carries_the_file_text(tmp_path) -> None:
    (tmp_path / "a.py").write_text("print('hello')\n")
    block = render_references([resolve_reference(tmp_path, "a.py")])
    assert '<file-reference path="a.py">' in block
    assert "print('hello')" in block


def test_a_binary_reference_is_named_not_dumped(tmp_path) -> None:
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01\x02binary")
    block = render_references([resolve_reference(tmp_path, "blob.bin")])
    assert "binary file" in block
    assert "\x00" not in block


def test_a_long_file_is_truncated_with_a_note(tmp_path) -> None:
    (tmp_path / "long.txt").write_text("line\n" * 20_000)
    block = render_references([resolve_reference(tmp_path, "long.txt")], max_file_bytes=200)
    assert "truncated" in block
    assert len(block) < 2000


def test_a_directory_reference_lists_its_entries(tmp_path) -> None:
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "a.py").write_text("x")
    reference = resolve_reference(tmp_path, "pkg")
    assert reference.kind == "dir"
    block = render_references([FileReference(path="pkg/", kind="dir", absolute=str(tmp_path / "pkg"))])
    assert "a.py" in block


def test_no_references_means_no_block() -> None:
    assert render_references([]) == ""
