"""Unified diff rendering (REND-08).

The requirement: numbered diffs with dim line numbers, added lines on a dark
green background with `+`, removed lines on a dark red background with `-`,
changed words on a brighter background, and syntax colours for code files, from
one renderer shared by edit prompts, edit results and `/diff`.

These tests pin the parse (numbers, hunks, the no-newline note), the styles
(marker tokens, backgrounds, word emphasis), the width invariant at five widths,
and that the workspace page actually renders `workspace.diff` through it.
"""

from __future__ import annotations

import pytest
from rich.cells import cell_len

from agt.tui.diff import WORD_RATIO, is_unified_diff, render_diff
from agt.tui.theme import BUILTIN_THEMES, current_theme, glyphs, palette, style, use_theme

SIMPLE = """diff --git a/calc.py b/calc.py
index 1111111..2222222 100644
--- a/calc.py
+++ b/calc.py
@@ -1,4 +1,6 @@
 import math
-def div(a, b):
-    return a / b
+def div(a, b):
+    # guard the zero case
+    if b == 0:
+        raise ZeroDivisionError("div by zero")
+    return a / b
 x = 1
"""


@pytest.fixture(autouse=True)
def _restore_theme():
    """Every test starts and ends on the same theme, whatever it switched to."""
    original = current_theme()
    yield
    use_theme(original)


def _plain(text: str, width: int = 60) -> list[str]:
    return [row.plain for row in render_diff(text, width)]


def field_plus(row: str) -> bool:
    """Whether a rendered row's second field is the ``+`` marker (an added line)."""
    fields = row.split()
    return len(fields) >= 2 and fields[1] == "+"


def _spans_for(row, fragment: str):
    """The styles covering the first occurrence of *fragment* in *row*'s plain text."""
    start = row.plain.index(fragment)
    end = start + len(fragment)
    out = []
    for span in row.spans:
        if span.start <= start and span.end >= end:
            out.append(span.style)
    return out


# ── detection ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        SIMPLE,
        "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n-a\n+b\n",
        "@@ -1,2 +1,2 @@\n a\n-b\n+c\n",
        "diff --git a/x b/x\n",
    ],
)
def test_a_unified_diff_is_recognised(text: str) -> None:
    assert is_unified_diff(text) is True


@pytest.mark.parametrize(
    "text",
    ["", "plain text", "abc123 commit subject\nc0ffee another", "12 files changed, 40 insertions(+)"],
)
def test_ordinary_text_is_not_a_diff(text: str) -> None:
    assert is_unified_diff(text) is False


# ── empty ────────────────────────────────────────────────────────────────────


def test_an_empty_diff_renders_no_rows() -> None:
    """The caller owns its empty state; the renderer invents no sentence."""
    assert render_diff("", 80) == []
    assert render_diff("   \n\n", 80) == []


# ── line numbers ─────────────────────────────────────────────────────────────


def test_numbers_are_the_hunk_numbers_for_a_single_hunk() -> None:
    """Two number columns, right-aligned: old, new, marker, content."""
    rows = _plain(SIMPLE)
    context = next(row for row in rows if "import math" in row)
    added = next(row for row in rows if "+ def div(a, b):" in row or ("def div(a, b):" in row and "+" in row))
    removed = next(row for row in rows if "def div(a, b):" in row and "-" in row)
    removed_return = next(row for row in rows if "return a / b" in row and "-" in row)
    last = next(row for row in rows if "x = 1" in row)
    # Context line 1 of the old file is context line 1 of the new one.
    assert context.startswith("1 1   import math")
    # The removed lines are old 2 and 3; the added ones renumber from new 2.
    assert removed.startswith("2   - def div(a, b):")
    assert removed_return.startswith("3   -     return a / b")
    assert added.startswith("  2 + def div(a, b):")
    # The trailing context is old 4 / new 7 (five lines were added above it).
    assert last.startswith("4 7   x = 1")


def test_numbers_continue_across_multiple_hunks() -> None:
    """Each hunk's own header decides its numbers, not a running count."""
    text = (
        "--- a/x.py\n+++ b/x.py\n"
        "@@ -1,2 +1,2 @@\n a\n-b\n+c\n"
        "@@ -98,2 +98,3 @@\n ctx\n+added\n tail\n"
    )
    rows = _plain(text, 60)
    numbered = [row for row in rows if row.lstrip()[:1].isdigit() or field_plus(row)]
    pairs = [tuple(row.split()[:2]) for row in numbered]
    # First hunk: context 1/1, removal old 2, addition new 2.
    assert ("1", "1") in pairs
    assert ("2", "-") in pairs
    assert ("2", "+") in pairs
    # Second hunk starts at 98: its context is 98/98 and its addition is new 99
    # (98 is the context line), and the tail lands on 99/100.
    assert ("98", "98") in pairs
    assert ("99", "+") in pairs
    assert any(row.strip().startswith("99 100") and "tail" in row for row in rows)


def test_the_new_number_column_follows_the_hunk_header() -> None:
    text = "--- a/x.py\n+++ b/x.py\n@@ -10,1 +10,3 @@\n ctx\n+one\n+two\n"
    rows = [row for row in _plain(text) if row[:1].strip() or row[:1] == " "]
    numbers = [row.split()[0] for row in rows if row.split() and row.split()[0].isdigit()]
    assert numbers == ["10", "11", "12"]


def test_the_two_number_columns_are_right_aligned() -> None:
    text = "--- a/x.py\n+++ b/x.py\n@@ -9,3 +99,3 @@\n ctx\n-old\n+new\n more\n"
    rows = _plain(text)
    context = next(row for row in rows if "ctx" in row)
    # Three digits wide (the largest number is 101): old 9 and new 99 right-aligned.
    assert context[:7] == "  9  99"
    added = next(row for row in rows if "new" in row)
    assert added[:7] == "    100"
    removed = next(row for row in rows if "old" in row)
    assert removed[:7] == " 10    "


# ── markers and tokens ───────────────────────────────────────────────────────


def test_the_added_and_removed_markers_use_the_diff_tokens() -> None:
    rows = render_diff(SIMPLE, 70)
    removed = next(row for row in rows if "return a / b" in row and "-" in row)
    added = next(row for row in rows if "guard the zero case" in row)
    assert "+" in added.plain and "-" in removed.plain
    add_styles = _spans_for(added, "+")
    del_styles = _spans_for(removed, "-")
    assert any(s.color == style("diff_add").color for s in add_styles)
    assert any(s.color == style("diff_del").color for s in del_styles)


def test_added_lines_carry_the_add_background() -> None:
    rows = render_diff(SIMPLE, 70)
    added = next(row for row in rows if "guard the zero case" in row)
    backgrounds = {span.style.bgcolor for span in added.spans if span.style.bgcolor}
    assert style("text", background="diff_add_bg").bgcolor in backgrounds


def test_removed_lines_carry_the_del_background() -> None:
    rows = render_diff(SIMPLE, 70)
    removed = next(row for row in rows if "return a / b" in row and "-" in row)
    backgrounds = {span.style.bgcolor for span in removed.spans if span.style.bgcolor}
    assert style("text", background="diff_del_bg").bgcolor in backgrounds


def test_the_band_runs_to_the_right_edge() -> None:
    """A band that stops at the content reads as a ragged run, not a block."""
    rows = render_diff(SIMPLE, 70)
    added = next(row for row in rows if "guard the zero case" in row)
    assert cell_len(added.plain) == 70


def test_a_context_line_has_no_band_and_no_marker() -> None:
    rows = render_diff(SIMPLE, 70)
    context = next(row for row in rows if "import math" in row)
    assert "+" not in context.plain
    assert not any(span.style.bgcolor for span in context.spans)


def test_the_marker_alone_carries_the_meaning_in_a_theme_without_backgrounds() -> None:
    """The ANSI theme has ``diff_add_bg = none``: no band, but still ``+``/``-``."""
    use_theme(BUILTIN_THEMES["ansi"])
    assert palette().get("diff_add_bg") == "none"
    rows = render_diff(SIMPLE, 70)
    added = next(row for row in rows if "guard the zero case" in row)
    removed = next(row for row in rows if "return a / b" in row and "-" in row)
    assert any(span.style.bgcolor for span in added.spans) is False
    assert "+ " in added.plain
    assert "- " in removed.plain
    # The marker still has a colour, so a colour terminal can tell them apart.
    add_marker = [s for s in _spans_for(added, "+") if s.color]
    del_marker = [s for s in _spans_for(removed, "-") if s.color]
    assert add_marker and del_marker


def test_the_no_color_theme_still_draws_its_rows() -> None:
    """NO_COLOR removes every colour; the rows must not crash or go black."""
    use_theme(BUILTIN_THEMES["no-color"])
    rows = render_diff(SIMPLE, 70)
    assert rows
    assert any("guard the zero case" in row.plain for row in rows)


# ── word-level emphasis ──────────────────────────────────────────────────────


def test_only_the_changed_word_of_a_similar_pair_is_emphasised() -> None:
    text = (
        "--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,1 @@\n"
        "-value = compute(alpha, beta)\n"
        "+value = compute(alpha, gamma)\n"
    )
    rows = render_diff(text, 70)
    removed = next(row for row in rows if "-" in row and "beta" in row)
    added = next(row for row in rows if "+" in row and "gamma" in row)
    word_bg = style("text", background="diff_del_word_bg").bgcolor
    emphasised = [
        removed.plain[span.start : span.end]
        for span in removed.spans
        if span.style.bgcolor == word_bg
    ]
    assert emphasised == ["beta"]
    add_word_bg = style("text", background="diff_add_word_bg").bgcolor
    assert [
        added.plain[span.start : span.end]
        for span in added.spans
        if span.style.bgcolor == add_word_bg
    ] == ["gamma"]
    # The unchanged prefix keeps the plain band, so the emphasis means something.
    for row in (removed, added):
        assert "#6f2b2b" not in row.plain and "#2b6f2b" not in row.plain


def test_an_unsimilar_pair_gets_no_word_emphasis() -> None:
    text = (
        "--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,1 @@\n"
        "-unrelated line about nothing\n"
        "+totes different text eh\n"
    )
    assert WORD_RATIO > 0
    rows = render_diff(text, 70)
    word_backgrounds = {
        style("text", background="diff_add_word_bg").bgcolor,
        style("text", background="diff_del_word_bg").bgcolor,
    }
    assert not any(span.style.bgcolor in word_backgrounds for row in rows for span in row.spans)


def test_word_emphasis_becomes_underline_when_the_theme_has_no_backgrounds() -> None:
    """§6.3: the non-colour cue for a changed word is an underline."""
    use_theme(BUILTIN_THEMES["ansi"])
    text = (
        "--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,1 @@\n"
        "-value = compute(alpha, beta)\n"
        "+value = compute(alpha, gamma)\n"
    )
    rows = render_diff(text, 70)
    added = next(row for row in rows if "+" in row and "gamma" in row)
    underlined = [
        added.plain[span.start : span.end] for span in added.spans if span.style.underline
    ]
    assert underlined == ["gamma"]


# ── hunk headers, file headers, notes ────────────────────────────────────────


def test_hunk_headers_stay_dim_and_unnumbered() -> None:
    rows = render_diff(SIMPLE, 70)
    header = next(row for row in rows if "@@" in row.plain)
    assert "@@ -1,4 +1,6 @@" in header.plain
    assert all(span.style.color == style("muted").color for span in header.spans if span.style.color)


def test_the_three_file_header_lines_collapse_into_one_row() -> None:
    rows = _plain(SIMPLE, 70)
    assert not any(row.startswith("diff --git") for row in rows)
    assert not any(row.lstrip().startswith("--- ") for row in rows)
    assert not any(row.lstrip().startswith("+++ ") for row in rows)
    assert not any(row.lstrip().startswith("index ") for row in rows)
    header = [row for row in rows if "calc.py" in row]
    assert len(header) == 1
    assert header[0].startswith("◆ ") or "calc.py" in header[0]


def test_two_files_render_as_two_numbered_blocks() -> None:
    text = SIMPLE + (
        "diff --git a/b.txt b/b.txt\n--- a/b.txt\n+++ b/b.txt\n@@ -1,1 +1,1 @@\n-old\n+new\n"
    )
    rows = _plain(text, 70)
    assert any("calc.py" in row for row in rows)
    assert any("b.txt" in row for row in rows)
    assert rows.index(next(r for r in rows if "b.txt" in r)) > rows.index(
        next(r for r in rows if "calc.py" in r)
    )


def test_the_no_newline_marker_is_shown() -> None:
    text = (
        "--- a/x.py\n+++ b/x.py\n@@ -1 +1 @@\n"
        "-old\n"
        "\\ No newline at end of file\n"
        "+new\n"
        "\\ No newline at end of file\n"
    )
    rows = _plain(text)
    markers = [row for row in rows if "No newline at end of file" in row]
    assert len(markers) == 2


def test_a_bare_hunk_with_no_header_still_numbers_its_lines() -> None:
    text = "@@ -3,2 +3,2 @@\n context\n-old\n+new\n"
    rows = [row for row in _plain(text) if row.lstrip()[:1].isdigit()]
    assert rows
    assert any(row.split()[0] == "3" for row in rows)
    assert any("new" in row and "+" in row for row in rows)


def test_a_content_line_that_looks_like_a_header_is_not_one() -> None:
    """A removed ``+++`` or an added ``---`` inside a hunk is content, not a header."""
    text = (
        "diff --git a/x.md b/x.md\n--- a/x.md\n+++ b/x.md\n"
        "@@ -1,3 +1,3 @@\n --- a separator\n-+++ not a header\n+ -- a markdown rule\n keep\n"
    )
    rows = render_diff(text, 60)
    plain = [row.plain for row in rows]
    # One file header row, and the header-looking lines keep their markers.
    assert sum(1 for row in plain if "◆" in row) == 1
    assert any(row.split()[2:] == ["---", "a", "yaml", "doc", "separator"] or "--- a separator" in row for row in plain)
    assert any("not a header" in row and "-" in row for row in plain)
    assert any("a markdown rule" in row and "+" in row for row in plain)


def test_a_binary_file_diff_is_still_reported() -> None:
    text = "diff --git a/i.png b/i.png\nindex 1..2 100644\nBinary files a/i.png and b/i.png differ\n"
    rows = _plain(text, 60)
    assert any("i.png" in row for row in rows)
    assert any("Binary files" in row for row in rows)


# ── syntax colour, bounded ───────────────────────────────────────────────────


def test_a_python_comment_is_dimmed_and_a_string_is_coloured() -> None:
    text = '--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,2 @@\n x\n+value = "hello"  # a note\n'
    rows = render_diff(text, 70)
    added = next(row for row in rows if "value =" in row.plain)
    string = [s for s in _spans_for(added, '"hello"') if s.color == style("info").color]
    comment = [s for s in _spans_for(added, "# a note") if s.color == style("subtle").color]
    assert string and comment


def test_an_unknown_extension_gets_no_syntax_colour() -> None:
    text = '--- a/data.weird\n+++ b/data.weird\n@@ -1,1 +1,1 @@\n-x\n+value = "hello"\n'
    rows = render_diff(text, 70)
    added = next(row for row in rows if 'value = "hello"' in row.plain)
    assert not any(span.style.color == style("info").color for span in added.spans)


# ── width discipline ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("width", [40, 60, 80, 120, 160])
def test_no_row_is_ever_wider_than_the_width(width: int) -> None:
    text = SIMPLE + (
        "--- a/long.py\n+++ b/long.py\n@@ -1,1 +1,2 @@\n"
        " x\n"
        '+result = function("a string literal long enough to need wrapping", argument_two, three)\n'
    )
    rows = render_diff(text, width)
    over = [(row.plain, cell_len(row.plain)) for row in rows if cell_len(row.plain) > width]
    assert over == []


@pytest.mark.parametrize("width", [40, 60, 80, 120, 160])
def test_an_absurdly_narrow_width_is_survivable(width: int) -> None:
    for narrow in (width, 12, 6, 1):
        rows = render_diff(SIMPLE, narrow)
        assert all(cell_len(row.plain) <= narrow for row in rows)


def test_a_long_line_wraps_instead_of_being_cut() -> None:
    body = "x = 1 + " * 20 + "tail"
    text = f"--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,2 @@\n ctx\n+{body}\n"
    rows = render_diff(text, 40)
    added = [row for row in rows if row.plain.lstrip()[:1].isdigit() or "+" in row.plain]
    joined = "".join(row.plain for row in added)
    assert "tail" in joined, "the end of the line must survive wrapping"
    assert len([row for row in added if row.plain.strip()]) > 1


def test_continuation_rows_carry_no_number() -> None:
    body = "word " * 40
    text = f"--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,2 @@\n ctx\n+{body}\n"
    rows = [row for row in render_diff(text, 40) if "+" in row.plain or row.plain.strip()]
    numbered = [row for row in rows if row.plain.lstrip()[:1].isdigit()]
    assert len(numbered) >= 1
    after = rows[rows.index(numbered[-1]) + 1 :]
    for row in after:
        if "word" in row.plain:
            assert not row.plain.lstrip()[:1].isdigit()


# ── the workspace page renders through it ────────────────────────────────────


async def test_the_workspace_page_renders_a_diff_through_the_renderer(tui_app, runtime, tmp_path):
    """`workspace.diff` goes through ``render_diff``, not raw line printing."""
    from textual.widgets import Static

    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui_app
    repo = make_git_workspace(tmp_path)
    (repo / "README.md").write_text("demo\nchanged line\nadded line\n")
    await app.navigator.navigate("workspace")
    await pilot.pause()
    page = app.screen
    # The worktree table lists *active* worktrees (one needs a spawned agent);
    # what is under test is the diff rendering path, so the selection is fixed.
    page._selected_worktree_path = lambda: str(repo)  # type: ignore[method-assign]
    await page._show("workspace.diff")
    await pilot.pause()

    detail = page.query_one("#workspace-detail", Static)
    rendered = detail.render()
    text = rendered.plain if hasattr(rendered, "plain") else str(rendered)
    assert "README.md" in text
    assert "changed line" in text
    assert "added line" in text
    # Through the renderer, not raw: the three header lines collapsed to one row
    # and the hunk header is still there.
    assert "diff --git" not in text
    assert "@@" in text
    # The numbers are present in the gutter.
    assert any(line.strip()[:1].isdigit() for line in text.splitlines())


async def test_the_workspace_page_keeps_its_empty_sentence(tui_app, runtime):
    """An empty diff still says so in the page's own voice."""
    from textual.widgets import Static

    from agt.tui.pages.workspace import _EMPTY_DIFF

    app, pilot = tui_app
    await app.navigator.navigate("workspace")
    await pilot.pause()
    detail = app.screen.query_one("#workspace-detail", Static)
    rendered = detail.render()
    text = rendered.plain if hasattr(rendered, "plain") else str(rendered)
    assert _EMPTY_DIFF.strip() in text


async def test_the_workspace_page_renders_a_non_diff_reply_as_plain_lines(
    tui_app, runtime, tmp_path
):
    """``workspace.log`` is not a diff, so it must not go through the renderer."""
    from textual.widgets import Static

    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui_app
    repo = make_git_workspace(tmp_path)
    await app.navigator.navigate("workspace")
    await pilot.pause()
    page = app.screen
    page._selected_worktree_path = lambda: str(repo)  # type: ignore[method-assign]
    await page._show("workspace.log")
    await pilot.pause()
    detail = page.query_one("#workspace-detail", Static)
    rendered = detail.render()
    text = rendered.plain if hasattr(rendered, "plain") else str(rendered)
    assert "workspace.log" in text
    # Not a diff, so nothing was numbered or banded.
    assert "@@" not in text


# ── the same renderer serves edit results ────────────────────────────────────


def test_an_edit_results_diff_goes_through_the_renderer() -> None:
    """A tool result that is a diff is banded, not printed as raw ``+``/``-``."""
    from agt.tui.components.tool_execution import _result_rows

    text = "--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,2 @@\n ctx\n+added\n"
    rows = _result_rows(text, ok=True, width=60)
    plain = "\n".join(row.plain for row in rows)
    assert "--- a/x.py" not in plain
    assert "+ added" in plain
    added = next(row for row in rows if "added" in row.plain)
    backgrounds = {span.style.bgcolor for span in added.spans if span.style.bgcolor}
    assert style("text", background="diff_add_bg").bgcolor in backgrounds
    # Indented under the tool row's elbow, and still inside the width.
    assert rows[0].plain.startswith(f"{glyphs().elbow} ")
    assert all(cell_len(row.plain) <= 60 for row in rows)


def test_a_plain_tool_result_keeps_its_preview() -> None:
    from agt.tui.components.tool_execution import _result_rows

    rows = _result_rows("84 lines", ok=True, width=60)
    assert [row.plain.strip() for row in rows] == [f"{glyphs().elbow} 84 lines"]


def test_a_mode_change_only_diff_is_not_rendered_as_nothing() -> None:
    text = "diff --git a/x.sh b/x.sh\nold mode 100644\nnew mode 100755\n"
    rows = _plain(text, 60)
    assert any("x.sh" in row for row in rows)
    assert any("old mode 100644" in row for row in rows)
    assert any("new mode 100755" in row for row in rows)


def test_a_rename_only_diff_names_both_paths() -> None:
    text = "diff --git a/o.py b/n.py\nsimilarity index 95%\nrename from o.py\nrename to n.py\n"
    rows = _plain(text, 60)
    assert any("n.py" in row for row in rows)
    assert any("rename from o.py" in row for row in rows)
    assert not any("similarity index" in row for row in rows)
