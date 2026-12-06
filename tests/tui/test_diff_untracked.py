"""The `untracked` badge on a diff's file header (STANCE-08, REND-08).

The daemon synthesises an addition diff for a file git has never seen and flags
it in ``workspace.diff``'s ``files[].untracked``. These tests pin the renderer
half: the header row of such a file carries the word the reference shows
(capture cc/16, ``notes.txt untracked``), the badge comes from that data and not
from a ``new file mode`` header a *staged* new file also has, and the workspace
page passes the flag through to the renderer.
"""

from __future__ import annotations

import pytest
from rich.cells import cell_len

from agt.tui.diff import UNTRACKED_BADGE, render_diff
from agt.tui.pages.workspace import WorkspacePage, _diff_notes, _untracked_paths
from agt.tui.theme import current_theme, style, use_theme

MIXED = """diff --git a/notes.txt b/notes.txt
new file mode 100644
index 0000000..1111111
--- /dev/null
+++ b/notes.txt
@@ -0,0 +1,2 @@
+first line
+second line
diff --git a/calc.py b/calc.py
index 2222222..3333333 100644
--- a/calc.py
+++ b/calc.py
@@ -1,2 +1,2 @@
 import math
-return a / b
+return a % b
"""


@pytest.fixture(autouse=True)
def _restore_theme():
    original = current_theme()
    yield
    use_theme(original)


def _header(rows, fragment: str) -> str:
    return next(row.plain for row in rows if fragment in row.plain and "@@" not in row.plain)


def test_the_untracked_badge_is_drawn_on_the_files_header_row() -> None:
    rows = render_diff(MIXED, 70, untracked={"notes.txt"})
    header = _header(rows, "notes.txt")
    assert header.strip().endswith(UNTRACKED_BADGE)
    assert UNTRACKED_BADGE == "untracked"
    # The badge sits on the header row itself, not on a row of its own.
    assert len([row for row in rows if UNTRACKED_BADGE in row.plain]) == 1
    # And the tracked file beside it gets no badge — the badge means something.
    assert UNTRACKED_BADGE not in _header(rows, "calc.py")


def test_a_staged_new_file_is_not_badged_without_the_flag() -> None:
    """``new file mode`` also appears for a staged file, so it is not the signal."""
    rows = render_diff(MIXED, 70)
    assert not any(UNTRACKED_BADGE in row.plain for row in rows)
    assert any("notes.txt" in row.plain for row in rows)


def test_the_badge_is_dim_so_the_path_stays_the_heading() -> None:
    rows = render_diff(MIXED, 70, untracked={"notes.txt"})
    header = next(row for row in rows if UNTRACKED_BADGE in row.plain)
    badge_start = header.plain.index(UNTRACKED_BADGE)
    badge_spans = [span for span in header.spans if span.start <= badge_start < span.end]
    assert badge_spans, "the badge must carry a style, not be plain text"
    # It is quieter than the path: the path is the heading, the badge a footnote.
    badge_style = badge_spans[0].style
    assert badge_style.bold is not True
    assert badge_style.color == style("subtle").color


@pytest.mark.parametrize("width", [80, 60, 40, 24])
def test_a_badged_row_never_overruns_the_width(width: int) -> None:
    rows = render_diff(MIXED, width, untracked={"notes.txt"})
    over = [row.plain for row in rows if cell_len(row.plain) > width]
    assert over == []


def test_a_narrow_row_keeps_the_path_and_drops_the_badge() -> None:
    """A badge that eats the path has cost more than it told the reader."""
    rows = render_diff(MIXED, 12, untracked={"notes.txt"})
    assert any("notes" in row.plain for row in rows)
    assert not any(UNTRACKED_BADGE in row.plain for row in rows)


def test_a_long_path_wraps_before_the_badge() -> None:
    path = "src/agt/tui/components/some_rather_long_module_name.py"
    text = f"diff --git a/{path} b/{path}\nnew file mode 100644\n@@ -0,0 +1 @@\n+x = 1\n"
    rows = render_diff(text, 40, untracked={path})
    header_rows = [row for row in rows if "src/" in row.plain or "untracked" in row.plain]
    assert len(header_rows) > 1, "a path this long has to wrap"
    assert UNTRACKED_BADGE in header_rows[-1].plain


def test_untracked_paths_reads_the_daemons_flags() -> None:
    result = {
        "diff": "…",
        "files": [
            {"path": "notes.txt", "untracked": True, "binary": False},
            {"path": "calc.py", "untracked": False, "binary": False},
            {"path": "blob.png", "untracked": True, "binary": True},
        ],
    }
    assert _untracked_paths(result) == {"notes.txt", "blob.png"}
    # An older daemon answers without files: no badge is invented.
    assert _untracked_paths({"diff": "…"}) == set()


def test_the_closing_note_says_what_was_cut() -> None:
    assert _diff_notes({}) == ""
    noted = _diff_notes({"truncated": True, "untracked_omitted": 4})
    assert "4 more untracked file" in noted
    assert "truncated" in noted


def test_the_page_accepts_the_flag_from_the_runtime() -> None:
    """``WorkspacePage._show`` hands ``files[].untracked`` to the renderer."""
    import inspect

    source = inspect.getsource(WorkspacePage._show)
    assert "render_diff(text, width, untracked=" in source


async def test_the_workspace_page_badges_an_untracked_file(tui_app, runtime, tmp_path):
    """The whole path: a real repo, a real untracked file, a badge on the screen."""
    from textual.widgets import Static

    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui_app
    repo = make_git_workspace(tmp_path)
    (repo / "notes.txt").write_text("first line\nsecond line\n")
    (repo / "README.md").write_text("demo\nchanged\n")
    await app.navigator.navigate("workspace")
    await pilot.pause()
    page = app.screen
    page._selected_worktree_path = lambda: str(repo)  # type: ignore[method-assign]
    await page._show("workspace.diff")
    await pilot.pause()

    detail = page.query_one("#workspace-detail", Static)
    rendered = detail.render()
    text = rendered.plain if hasattr(rendered, "plain") else str(rendered)
    lines = text.splitlines()
    header = next(line for line in lines if "notes.txt" in line)
    assert header.strip().endswith(UNTRACKED_BADGE)
    # The synthesised addition is there as numbered `+` rows under a header, not
    # as raw diff text: the renderer numbered them (REND-08) and the file is new.
    assert "new file mode 100644" in text
    first = next(line for line in lines if "first line" in line)
    assert "+" in first and first.lstrip()[:1].isdigit()
    # The modified tracked file is in the same diff and is not badged as new.
    assert "README.md" in text
    assert not next(line for line in lines if "README.md" in line).strip().endswith(UNTRACKED_BADGE)
