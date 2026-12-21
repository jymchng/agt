"""Coverage of the Markdown renderer's harder shapes (``agt.tui.markdown``).

The renderer is a small subset on purpose, so the tests pin the cases where a
naive pass would mis-split: nested emphasis, a link, a word that cannot fit,
and a width too small to wrap at all.
"""

from __future__ import annotations

import pytest
from rich.cells import cell_len
from rich.text import Text

from agt.tui.markdown import _inline, _runs, markdown_rows


def _plain(text: str, width: int = 60) -> str:
    return "\n".join(row.plain for row in markdown_rows(text, width))


def test_nested_emphasis_keeps_the_outer_style_only():
    """``**a *b* c**`` is one bold run; the inner span is dropped as a style.

    The inner markers stay as literal characters in the outer span's text (the
    renderer does not re-parse the inside of a span), so the row is bold but
    reads ``bold with *italic* inside``.
    """
    row = markdown_rows("**bold with *italic* inside**", 60)[0]
    assert row.plain == "bold with *italic* inside"
    assert row.spans[0].style.bold is True


def test_a_link_is_rendered_as_its_label_and_url():
    linked = markdown_rows("[docs](https://example.test/x)", 40)[0]
    assert linked.plain == "docs (https://example.test/x)"
    assert linked.spans[0].style.link == "https://example.test/x"


@pytest.mark.xfail(
    raises=TypeError,
    strict=True,
    reason="BUG: _spans reads match.group(8) for a strike match, but the strike "
    "content is group 7 (group 8 is the link label), so '~~x~~' appends None",
)
def test_strike_is_rendered_as_struck_text():
    struck = markdown_rows("~~gone~~", 40)[0]
    assert struck.plain == "gone"
    assert struck.spans[0].style.strike is True


def test_runs_fill_the_unstyled_gaps_before_and_after_a_span():
    line = _inline("aa **bb** cc")
    assert [chunk for chunk, _style in _runs(line)] == ["aa ", "bb", " cc"]
    assert _runs(line)[0][1] is None
    assert _runs(line)[-1][1] is None


def test_a_double_space_does_not_become_an_empty_word():
    body = _plain("**a**  **b**", 3)
    assert body == "a b"


def test_a_word_longer_than_the_width_is_broken_across_rows():
    rows = markdown_rows("**" + "x" * 30 + "**", 10)
    assert all(cell_len(row.plain) <= 10 for row in rows)
    assert "".join(row.plain for row in rows) == "x" * 30


def test_a_leading_blank_line_does_not_open_with_an_empty_row():
    rows = markdown_rows("\n# Heading", 40)
    assert rows[0].plain == "Heading"


def test_a_width_of_zero_falls_back_to_the_line_unwrapped():
    """``_hard_wrap`` with no room keeps the line whole rather than guessing."""
    assert [row.plain for row in markdown_rows("one two", 0)] == ["one two"]
    assert [row.plain for row in markdown_rows("one two", 2, indent="  ")] == ["  one two"]


def test_text_with_no_markup_is_passed_through_unchanged():
    assert _plain("just a sentence") == "just a sentence"
    assert _runs(Text("plain")) == [("plain", None)]
