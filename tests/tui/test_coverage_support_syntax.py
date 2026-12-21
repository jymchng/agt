"""Coverage of the syntax lexer's edge cases (``agt.tui.syntax``)."""

from __future__ import annotations

from agt.tui.syntax import _merge, highlight


def joined(runs: list[tuple[str, str]]) -> str:
    return "".join(text for text, _token in runs)


def test_an_unterminated_block_comment_takes_the_rest_of_the_line():
    """A snippet whose ``/*`` never closes still draws, as one comment run."""
    runs = highlight("x = 1 /* open", "c")
    assert [text for text, token in runs if token == "comment"] == ["/* open"]
    assert joined(runs) == "x = 1 /* open"


def test_merge_drops_empty_runs_and_joins_equal_neighbours():
    assert _merge([("", "plain"), ("a", "plain"), ("b", "plain"), ("c", "keyword")]) == [
        ("ab", "plain"),
        ("c", "keyword"),
    ]
