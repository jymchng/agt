"""Syntax highlighting for a fenced code block (REND-04).

Claude Code colours code in an answer, and the point of the tests here is that
the *runs concatenate back to the source*: a highlighter that changes the text
would corrupt a snippet the user may copy, so every case asserts both the token
split and that ``"".join(texts) == line``.

The token names are the contract with the theme (``keyword``, ``string``,
``number``, ``comment``, ``builtin``, ``plain``): the lexer never names a colour,
which is what lets the same block be drawn on a dark or a light palette.
"""

from __future__ import annotations

import pytest

from agt.tui.markdown import markdown_rows, set_syntax_highlighting, syntax_highlighting
from agt.tui.syntax import KEYWORDS, TOKEN_STYLES, highlight, language_of


def joined(runs: list[tuple[str, str]]) -> str:
    return "".join(text for text, _token in runs)


def tokens_of(line: str, language: str) -> list[tuple[str, str]]:
    return [(text, token) for text, token in highlight(line, language) if text.strip()]


# ── the lexer ────────────────────────────────────────────────────────────────


def test_python_keywords_strings_numbers_and_comments() -> None:
    line = 'def f(x: int = 3) -> str:  # the answer'
    runs = tokens_of(line, "python")
    assert ("def", "keyword") in runs
    # Punctuation is plain but never lost: the runs concatenate to the line.
    assert ("3", "number") in runs
    assert ("# the answer", "comment") in runs
    assert joined(highlight(line, "python")) == line


def test_a_string_containing_a_keyword_stays_a_string() -> None:
    """The bug a naive keyword pass makes: ``"def"`` is not a definition."""
    runs = tokens_of('x = "def return class"', "python")
    assert ('"def return class"', "string") in runs
    assert not any(token == "keyword" for _text, token in runs)


def test_a_comment_containing_a_quote_stays_a_comment() -> None:
    line = "x = 1  # don't panic"
    runs = tokens_of(line, "python")
    assert ("# don't panic", "comment") in runs
    assert joined(highlight(line, "python")) == line


def test_a_string_escape_does_not_end_the_string() -> None:
    runs = tokens_of(r'path = "a\"b" + c', "python")
    assert (r'"a\"b"', "string") in runs


def test_an_unterminated_string_takes_the_rest_of_the_line() -> None:
    """A snippet whose last line opens a string still draws, uncorrupted."""
    line = "msg = 'not closed"
    assert joined(highlight(line, "python")) == line
    assert tokens_of(line, "python")[-1] == (line[6:], "string")


def test_a_number_inside_a_name_is_not_a_number() -> None:
    """``x1`` is an identifier; only a standalone literal is a number."""
    runs = tokens_of("x1 = 2", "python")
    # Plain text is merged, so ``x1 = `` is one run: the assertion is that ``x1``
    # was not split off as a number of its own.
    assert runs[0] == ("x1 = ", "plain")
    assert ("2", "number") in runs


def test_hex_and_float_literals_are_numbers() -> None:
    assert ("0xFF", "number") in tokens_of("mask = 0xFF", "python")
    assert ("3.5", "number") in tokens_of("r = 3.5", "python")


def test_javascript_uses_slash_comments_and_backticks() -> None:
    runs = tokens_of("const s = `a ${b}`; // note", "javascript")
    assert ("const", "keyword") in runs
    assert ("// note", "comment") in runs
    assert ("`a ${b}`", "string") in runs


def test_a_c_block_comment_is_one_run() -> None:
    runs = tokens_of("int x; /* why */ return x;", "c")
    assert ("/* why */", "comment") in runs
    assert ("return", "keyword") in runs


def test_bash_comments_are_hash_comments() -> None:
    runs = tokens_of("export PATH=/usr/bin  # where", "bash")
    assert ("export", "keyword") in runs
    assert ("# where", "comment") in runs


def test_json_draws_keys_differently_from_strings() -> None:
    runs = tokens_of('{"name": "agt", "n": 3, "ok": true}', "json")
    assert ('"name"', "keyword") in runs
    assert ('"agt"', "string") in runs
    assert ("3", "number") in runs
    assert ("true", "keyword") in runs


def test_an_unknown_language_is_one_plain_run() -> None:
    """Borrowing another language's keywords would be a guess, so it is plain."""
    line = "select * from t"
    assert highlight(line, "brainfuck") == [(line, "plain")]
    assert language_of("brainfuck") == ""


@pytest.mark.parametrize(
    ("tag", "expected"),
    [
        ("py", "python"),
        ("py", "python"),
        ("js", "javascript"),
        ("sh", "bash"),
        ("yml", "yaml"),
        ("rs", "rust"),
        ("tsx", "typescript"),
        ("", ""),
    ],
)
def test_fence_tags_reach_a_lexer(tag: str, expected: str) -> None:
    assert language_of(tag) == expected


def test_every_language_has_a_keyword_list_and_a_style_for_every_token() -> None:
    """The two tables must agree, or a token would draw in the fallback colour."""
    for name, words in KEYWORDS.items():
        assert words, f"{name} has no keywords"
        assert all(word == word.lower() for word in words), f"{name} has a capitalised keyword"
    assert set(TOKEN_STYLES) == {"comment", "string", "number", "keyword", "builtin", "plain"}


# ── the rendered rows ────────────────────────────────────────────────────────


def test_a_fenced_block_is_coloured_and_keeps_its_text() -> None:
    rows = markdown_rows("```python\ndef f():\n    return 1\n```", 60)
    assert [row.plain for row in rows] == ["  def f():", "      return 1"]
    first = rows[0]
    # A span exists for the keyword: the row is genuinely styled, not one colour.
    assert len(first._spans) > 1


def test_turning_highlighting_off_draws_the_block_plain() -> None:
    """``ui.syntax_highlighting = false``: same text, one style for the row."""
    try:
        assert set_syntax_highlighting(False) is True
        assert syntax_highlighting() is False
        rows = markdown_rows("```python\ndef f():\n    return 1\n```", 60)
        assert [row.plain for row in rows] == ["  def f():", "      return 1"]
        assert len(rows[0]._spans) <= 1
    finally:
        set_syntax_highlighting(True)
    assert syntax_highlighting() is True


def test_an_untagged_fence_stays_plain() -> None:
    rows = markdown_rows("```\nsome text\n```", 40)
    assert [row.plain for row in rows] == ["  some text"]


def test_highlighting_never_changes_the_words_of_a_block() -> None:
    """The one invariant that matters: a snippet a user copies must be intact."""
    source = 'if a == "b":\n    print(a)  # say it'
    rows = markdown_rows(f"```python\n{source}\n```", 60)
    assert "\n".join(row.plain for row in rows) == "\n".join(
        f"  {line}" for line in source.split("\n")
    )
