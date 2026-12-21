"""Coverage of the pure ``@`` file matcher (``agt.tui.file_mentions``).

The matcher is a total order over paths, so the tests here are about the two
shapes the popup really feeds it: a token that is only separators (an empty
query), and listing rows that are objects rather than the daemon's wire dicts.
"""

from __future__ import annotations

from types import SimpleNamespace

from agt.tui.file_mentions import (
    PAGE_SIZE,
    FileMatch,
    match_entries,
    page,
    rank_entries,
    score,
)


def test_a_query_of_only_slashes_ranks_as_an_empty_query():
    """``@///`` is still "show me everything", not a match on a slash."""
    key = score("///", "src/agt/app.py")
    assert key is not None
    assert key[0] == 0, "the name-prefix tier, the same as no query at all"
    assert key == score("", "src/agt/app.py")


def test_rank_entries_accepts_objects_not_only_wire_dicts():
    rows = rank_entries([SimpleNamespace(path="pkg/tool.py", kind="dir")])
    assert rows == [FileMatch(path="pkg/tool.py", kind="dir", tier=0, position=0)]
    assert rows[0].is_dir is True


def test_a_page_past_the_end_is_empty_not_an_error():
    rows = rank_entries(["a.py", "b.py"])
    assert page(rows, 0) == rows
    assert page(rows, 99) == []
    assert len(match_entries(["a.py", "b.py"], "", page_size=1)) == 1
    assert PAGE_SIZE >= 1
