"""The slash menu's row layout, as Claude Code draws it.

Claude Code does not align descriptions into a column. A row is the command
name, one space, then the description, so a long name
(``/fewer-permission-prompts``) starts its text further right instead of every
short row being pushed out to a fixed column
(``captures/claude-code/07-slash-menu-builtin.txt``).
"""

from __future__ import annotations

from textual.app import App, ComposeResult

from agt.tui.commands import suggestions
from agt.tui.components.composer import Composer

_WIDE = "/fewer-permission-prompts"
_WIDE_DESCRIPTION = "Pre-approve safe read-only commands based on your usage"


class _Harness(App):
    """A throwaway app whose only child is the composer."""

    def compose(self) -> ComposeResult:
        yield Composer()


async def _render_full(syntax: str, description: str, width: int, *, selected: bool = False) -> str:
    app = _Harness()
    async with app.run_test(size=(width, 12)) as pilot:
        await pilot.pause()
        composer = app.query_one(Composer)
        # The width is the frame's own: ``_cols`` reads the node, so
        # ``run_test(size=...)`` is what sets it.
        line = composer.menu_row(syntax, description, selected=selected)
        return line.plain


def _inner(row: str) -> str:
    """*row* past its two-cell selection gutter.

    Every row carries the gutter — ``❯ `` when selected, two spaces otherwise —
    so selecting a row never shifts the names sideways
    (``captures/tui/05-slash-suggestions.txt``).
    """
    return row[MENU_GUTTER:]


MENU_GUTTER = 2


async def _render(syntax: str, description: str, width: int, *, selected: bool = False) -> str:
    return _inner(await _render_full(syntax, description, width, selected=selected))


async def test_a_long_name_starts_its_description_after_one_space() -> None:
    row = await _render(_WIDE, _WIDE_DESCRIPTION, 110)
    assert f"{_WIDE} Pre-approve" in row


async def test_a_short_name_is_not_padded_to_a_column() -> None:
    """``/btw`` is followed immediately by its description, as in CC."""
    row = await _render("/btw", "Ask a side question", 110)
    assert "/btw Ask a side question" in row


async def test_rows_do_not_share_a_description_column() -> None:
    short = await _render("/btw", "Ask a side question", 110)
    wide = await _render(_WIDE, _WIDE_DESCRIPTION, 110)
    assert short.index("Ask a side question") != wide.index("Pre-approve")


async def test_a_long_description_is_cropped_rather_than_wrapped() -> None:
    full = await _render_full(_WIDE, "x" * 400, 60)
    assert len(full) == 60
    assert "\n" not in full
    assert "x" * 5 in full


async def test_a_name_too_long_for_the_frame_is_cropped_not_overflowed() -> None:
    """A 24-cell name in a narrow frame is cropped, never wrapped or overflowed."""
    full = await _render_full(_WIDE, _WIDE_DESCRIPTION, 24)
    assert len(full) == 24
    assert _inner(full).startswith("/fewer")
    assert "\n" not in full


async def test_the_row_never_exceeds_the_width() -> None:
    for width in (24, 40, 60, 80, 120, 200):
        row = await _render_full(_WIDE, _WIDE_DESCRIPTION, width)
        assert len(row) <= width, (width, row)


async def test_every_menu_row_starts_with_its_name_and_fits_80_columns() -> None:
    """No command in the real menu can overflow an 80-column frame."""
    for suggestion in suggestions()[:80]:
        full = await _render_full(suggestion.syntax, suggestion.description, 80)
        assert len(full) <= 80, suggestion.syntax
        assert _inner(full).startswith(suggestion.syntax), suggestion.syntax
