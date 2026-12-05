"""The ``@`` file matcher: ranking, paging, determinism (COMP-17).

The matcher is the part of the feature a user judges directly: ``@comp`` has to
put ``composer.py`` first, ``@tui`` has to find ``src/agt/tui/app.py`` without
the user typing the prefix, and the list must not reshuffle between two
identical keystrokes (the highlight would move under the finger).
"""

from __future__ import annotations

from agt.tui.file_mentions import (
    NAME_PREFIX,
    PAGE_SIZE,
    PATH_SUBSTRING,
    SEGMENT_PREFIX,
    SEGMENT_SUBSTRING,
    SUBSEQUENCE,
    match_entries,
    page,
    rank_entries,
    score,
)

_PATHS = [
    "src/agt/tui/components/composer.py",
    "src/agt/tui/components/history_search.py",
    "src/agt/tui/mentions.py",
    "src/agt/tui/file_mentions.py",
    "src/agt/turns/engine.py",
    "tests/tui/test_mentions.py",
    "tests/tui/test_composer_menu_layout.py",
    "README.md",
    "docs/ipc-protocol.md",
]


def _paths(rows) -> list[str]:
    return [row.path for row in rows]


# ── matching anywhere in the path ────────────────────────────────────────────


def test_a_name_prefix_wins() -> None:
    rows = rank_entries(_PATHS, "comp")
    assert rows[0].path == "src/agt/tui/components/composer.py"
    assert rows[0].tier == NAME_PREFIX


def test_a_segment_prefix_matches_mid_path() -> None:
    """``@tui`` names a directory, not a leading path fragment."""
    rows = rank_entries(_PATHS, "tui")
    assert rows
    # Every path that *contains* the string comes before the ones that merely
    # have t-u-i in order (``src/agt/turns/engine.py`` is a subsequence hit).
    substring = [index for index, row in enumerate(rows) if "tui" in row.path]
    others = [index for index, row in enumerate(rows) if "tui" not in row.path]
    assert substring and (not others or max(substring) < min(others))
    assert rows[0].tier in (NAME_PREFIX, SEGMENT_PREFIX)


def test_a_segment_prefix_beats_a_mid_segment_match() -> None:
    """A directory name (``turns``) outranks a mid-word hit (``returns``)."""
    entries = ["src/agt/returns.py", "src/agt/turns/engine.py"]
    rows = rank_entries(entries, "turn")
    assert rows[0].path == "src/agt/turns/engine.py"
    assert rows[0].tier == SEGMENT_PREFIX
    assert rows[1].tier == SEGMENT_SUBSTRING


def test_a_match_across_segments_is_still_found() -> None:
    rows = rank_entries(_PATHS, "tui/file")
    assert "src/agt/tui/file_mentions.py" in _paths(rows)
    assert rows[0].tier == PATH_SUBSTRING


def test_a_subsequence_finds_the_half_remembered_name() -> None:
    rows = rank_entries(_PATHS, "cmpsr")
    assert rows[0].path == "src/agt/tui/components/composer.py"
    assert rows[0].tier == SUBSEQUENCE


def test_a_miss_matches_nothing() -> None:
    assert rank_entries(_PATHS, "zzzz") == []


def test_an_empty_query_lists_everything_alphabetically() -> None:
    rows = rank_entries(_PATHS, "")
    assert len(rows) == len(_PATHS)
    assert _paths(rows) == sorted(
        _PATHS, key=lambda path: (len(path.split("/")), len(path), path.casefold(), path)
    )


# ── ranking details ──────────────────────────────────────────────────────────


def test_a_shallower_path_wins_a_tie() -> None:
    rows = rank_entries(["a/b/c/target.py", "target.py"], "target")
    assert _paths(rows) == ["target.py", "a/b/c/target.py"]


def test_a_shorter_path_wins_after_depth() -> None:
    rows = rank_entries(["src/target.py", "src/target_extra.py"], "target")
    assert _paths(rows)[0] == "src/target.py"


def test_directories_keep_their_kind() -> None:
    entries = [
        {"path": "src/agt/tui", "kind": "dir"},
        {"path": "src/agt/tui/app.py", "kind": "file"},
    ]
    rows = rank_entries(entries, "tui")
    kinds = {row.path: row.kind for row in rows}
    assert kinds["src/agt/tui"] == "dir"
    assert rows[0].is_dir is True


def test_case_is_folded_both_ways() -> None:
    assert score("readme", "README.md") is not None
    assert score("README", "readme.md") is not None


def test_unicode_paths_match_and_do_not_crash() -> None:
    entries = ["docs/ünïcode-café.md", "src/Ünicode.py"]
    rows = rank_entries(entries, "üni")
    assert "docs/ünïcode-café.md" in _paths(rows)


def test_a_trailing_slash_in_the_query_is_ignored() -> None:
    """Picking a directory in the popup appends ``/``; the next token keeps matching."""
    first = _paths(rank_entries(_PATHS, "tui/"))
    second = _paths(rank_entries(_PATHS, "tui"))
    assert first == second


def test_odd_names_are_matched_verbatim() -> None:
    entries = ["weird name with spaces.py", "hash#tag.md", "quote'.py"]
    assert _paths(rank_entries(entries, "spaces")) == ["weird name with spaces.py"]
    assert _paths(rank_entries(entries, "hash#")) == ["hash#tag.md"]


def test_duplicate_entries_collapse() -> None:
    rows = rank_entries(["a.py", "a.py", {"path": "a.py", "kind": "file"}], "")
    assert _paths(rows) == ["a.py"]


def test_entries_without_a_path_are_ignored() -> None:
    rows = rank_entries([{"kind": "file"}, "", "real.py"], "")
    assert _paths(rows) == ["real.py"]


# ── paging and determinism ───────────────────────────────────────────────────


def test_a_page_is_a_window_of_the_same_ranking() -> None:
    many = [f"src/f{index:03}.py" for index in range(30)]
    ranked = rank_entries(many, "")
    first = page(ranked, 0, PAGE_SIZE)
    second = page(ranked, 1, PAGE_SIZE)
    assert len(first) == PAGE_SIZE
    assert len(second) == PAGE_SIZE
    assert _paths(first + second) == _paths(ranked[: PAGE_SIZE * 2])


def test_a_page_past_the_end_is_empty() -> None:
    assert page(rank_entries(_PATHS, ""), 99) == []


def test_match_entries_is_rank_then_page() -> None:
    entries = [f"src/{index:02}.py" for index in range(20)]
    direct = page(rank_entries(entries, ""), 1, 5)
    assert match_entries(entries, "", page_index=1, page_size=5) == direct


def test_the_order_is_the_same_every_time() -> None:
    """The highlight must not move under the user's finger on a re-render."""
    shuffled = list(reversed(_PATHS))
    for query in ("", "tui", "comp", "py", "src/"):
        assert _paths(rank_entries(_PATHS, query)) == _paths(rank_entries(shuffled, query))
        assert _paths(rank_entries(_PATHS, query)) == _paths(rank_entries(list(_PATHS), query))


def test_the_ranking_is_a_total_order() -> None:
    """Ties are broken by the path's own text, never by input order."""
    entries = ["zz/a.py", "aa/a.py"]
    first = _paths(rank_entries(entries, "a"))
    assert _paths(rank_entries(list(reversed(entries)), "a")) == first
    # Both are name-prefix hits on the file name; the shallower/shortest text
    # decides, and it is the same decision whichever order the daemon sent.
    assert first == ["aa/a.py", "zz/a.py"]
