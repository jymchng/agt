"""Markdown answers: the renderer, and the transcript using it.

The model answers in Markdown and agt printed it raw, so `**bold**` and
`## Heading` reached the user as literal punctuation (REND-03). These tests pin
the subset the renderer claims, and pin that the transcript answer path actually
goes through it.
"""

from __future__ import annotations

import pytest

from agt.tui.markdown import MarkdownRenderer, is_plain, markdown_rows
from agt.tui.transcript import _answer_rows


def _plain(text: str, width: int = 40) -> list[str]:
    return [row.plain for row in markdown_rows(text, width)]


# ── what counts as plain ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    ["just a sentence", "a sentence with a full stop.", "no markup here at all", ""],
)
def test_plain_text_is_recognised(text: str) -> None:
    assert is_plain(text) is True


@pytest.mark.parametrize("text", ["**b**", "a `code` span", "# head", "- item", "[x](y)"])
def test_markup_is_not_plain(text: str) -> None:
    assert is_plain(text) is False


def test_plain_text_is_not_rewritten() -> None:
    """A plain answer must come through byte-identical, not re-flowed oddly."""
    assert _plain("one two three") == ["one two three"]


# ── inline ───────────────────────────────────────────────────────────────────


def test_bold_loses_its_asterisks_and_gains_the_attribute() -> None:
    rows = markdown_rows("a **strong** word", 40)
    assert rows[0].plain == "a strong word"
    bold = [rows[0].plain[s.start : s.end] for s in rows[0].spans if s.style.bold]
    assert bold == ["strong"]


def test_italic_keeps_its_attribute() -> None:
    rows = markdown_rows("an *emphatic* word", 40)
    assert rows[0].plain == "an emphatic word"
    italic = [rows[0].plain[s.start : s.end] for s in rows[0].spans if s.style.italic]
    assert italic == ["emphatic"]


def test_inline_code_loses_its_backticks() -> None:
    assert _plain("call `foo()` now") == ["call foo() now"]


def test_fenced_code_is_kept_verbatim_and_indented() -> None:
    rows = _plain("```python\ndef f():\n    return 1\n```", 40)
    assert any(row.strip() == "def f():" for row in rows)
    assert any(row.endswith("    return 1") for row in rows)
    # The language tag is chrome in a terminal with no highlighting.
    assert "python" not in " ".join(rows)


def test_a_fenced_block_is_never_inline_styled() -> None:
    rows = markdown_rows("```\n**not bold**\n```", 40)
    assert any("**not bold**" in row.plain for row in rows)


def test_a_link_keeps_its_label_and_shows_its_url() -> None:
    assert _plain("see [the docs](https://x.test) now") == ["see the docs (https://x.test) now"]


def test_a_bare_url_is_left_alone() -> None:
    assert _plain("go to https://x.test/a_b now") == ["go to https://x.test/a_b now"]


# ── block ────────────────────────────────────────────────────────────────────


def test_a_heading_loses_its_hashes() -> None:
    rows = _plain("# Title", 40)
    assert rows == ["Title"]


def test_a_heading_is_bold_and_deeper_levels_are_dimmed() -> None:
    h1 = markdown_rows("# Title", 40)[0]
    assert h1.spans[0].style.bold
    h4 = markdown_rows("#### Deep", 40)[0]
    assert h4.spans[0].style.bold


def test_bullets_become_a_marker_and_drop_the_dash() -> None:
    assert _plain("- one\n- two") == ["• one", "• two"]


def test_ordered_items_keep_their_number() -> None:
    assert _plain("1. first\n2. second") == ["1. first", "2. second"]


def test_a_wrapped_bullet_aligns_under_its_text() -> None:
    rows = _plain("- " + "word " * 12, 30)
    assert rows[0].startswith("• word")
    assert rows[1].startswith("  word")


def test_a_wrapped_ordered_item_aligns_under_its_text() -> None:
    rows = _plain("10. " + "word " * 12, 30)
    assert rows[0].startswith("10. word")
    assert rows[1].startswith("    word")


def test_a_quote_gets_a_bar() -> None:
    assert _plain("> quoted") == ["│ quoted"]


def test_paragraphs_are_separated_by_one_blank_row() -> None:
    assert _plain("first\n\nsecond") == ["first", "", "second"]


def test_repeated_blank_lines_collapse() -> None:
    assert _plain("first\n\n\n\nsecond") == ["first", "", "second"]


def test_trailing_blank_rows_are_dropped() -> None:
    assert _plain("text\n\n\n") == ["text"]


# ── width discipline ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("width", [12, 20, 33, 40, 80, 137])
def test_no_row_overflows_the_width(width: int) -> None:
    from rich.cells import cell_len

    text = "# Head\n\nSome **bold** words and a [link](http://a.test) here.\n\n- " + "w " * 30
    for row in _plain(text, width):
        assert cell_len(row) <= width, f"{cell_len(row)} > {width}: {row!r}"


def test_a_word_longer_than_the_line_is_broken() -> None:
    rows = _plain("averylongsinglewordthatcannotfit", 10)
    assert len(rows) > 1
    assert "".join(rows) == "averylongsinglewordthatcannotfit"


def test_an_indent_is_honoured() -> None:
    assert _plain("text", 20) == ["text"]
    assert [row.plain for row in markdown_rows("text", 20, indent="   ")] == ["   text"]


def test_wrapping_keeps_styles_across_the_break() -> None:
    rows = markdown_rows("aaaa **bbbb cccc** dddd", 12)
    joined = rows[0].plain + rows[1].plain
    assert "bbbb" in joined and "cccc" in joined


# ── the transcript path ──────────────────────────────────────────────────────


def test_the_answer_path_renders_markdown() -> None:
    """The whole point: `## Heading` must not reach the user with its hashes."""
    rows = _answer_rows("## Heading\n\n- a **bullet**", 40)
    text = "\n".join(row.plain for row in rows)
    assert "##" not in text
    assert "**" not in text
    assert "Heading" in text


def test_a_plain_answer_path_is_unchanged_in_text() -> None:
    """Only the ``●`` marker is added: the prose itself is byte-identical."""
    rows = _answer_rows("just words", 40)
    assert "".join(row.plain for row in rows).strip() == "● just words"
    assert rows[0].plain.endswith("just words")


def test_the_answer_path_indents_every_row() -> None:
    """Claude Code: ``●`` in column 0, every row of prose at column 2."""
    rows = _answer_rows("one\n\ntwo", 40)
    marked = [row.plain for row in rows if row.plain]
    assert marked[0].startswith("● ")
    assert all(row.startswith("  ") for row in marked[1:])
    # No row is flush left, and no row carries the old three-column gutter.
    assert all(not row.startswith("   ") for row in marked[1:])


def test_the_marker_can_be_turned_off_for_a_continuation() -> None:
    """A second render of the same answer must not repeat the bullet."""
    rows = _answer_rows("more words", 40, marker=False)
    assert rows[0].plain.startswith("  ")


# ── the cache ────────────────────────────────────────────────────────────────


def test_the_renderer_caches_by_text_and_width() -> None:
    renderer = MarkdownRenderer()
    first = renderer.render("**a**", 40)
    assert renderer.render("**a**", 40) is first
    assert renderer.render("**a**", 20) is not first


def test_the_cache_is_bounded() -> None:
    renderer = MarkdownRenderer(capacity=2)
    for index in range(10):
        renderer.render(f"**{index}**", 40)
    assert len(renderer._cache) <= 2
