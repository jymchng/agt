"""The ``/`` menu must show its selection, and admit to what it is not showing.

Two failures are possible in a list of ninety commands drawn into eight rows,
and both were real before this file existed (found by pressing ``/`` in tmux):

* **the selection walks off the fold.** ``Composer.move_menu`` moved the index
  but ``_paint_menu`` drew a fixed slice from the top, so four presses of ↓ left
  the highlight on an undrawn row and Enter ran a command that was never on
  screen;
* **the list looked complete.** Eight page jumps filled the popup and the
  eighty-two slash commands below them were unseen and uncounted, so a user had
  no way to know the menu continued.

The rule is arithmetic and lives in :mod:`agt.tui.menu_window`; the painting is
the composer's. Both are tested here, the second through the real widget because
a rule the popup ignores is not a fix.
"""

from __future__ import annotations

from textual.app import App, ComposeResult

from agt.tui.components.composer import Composer
from agt.tui.menu_window import MENU_VISIBLE_ROWS, more_rows, window_rows


class _Harness(App):
    """A throwaway app whose only child is the composer."""

    def compose(self) -> ComposeResult:
        yield Composer()


# ── the window rule ──────────────────────────────────────────────────────────


def test_a_list_that_fits_shows_every_row_and_counts_nothing() -> None:
    window = window_rows(3, 0)
    assert (window.first, window.last) == (0, 3)
    assert (window.above, window.below) == (0, 0)
    assert more_rows(window.above, window.below) == []


def test_the_head_of_a_long_list_is_pinned_to_the_top() -> None:
    """Row 0 is the first thing read, as in the reference capture."""
    window = window_rows(90, 0)
    assert window.first == 0
    assert window.last == MENU_VISIBLE_ROWS
    assert window.below == 90 - MENU_VISIBLE_ROWS
    assert more_rows(window.above, window.below) == [f"↓ {window.below} more"]


def test_the_last_visible_slot_does_not_scroll_yet() -> None:
    window = window_rows(90, MENU_VISIBLE_ROWS - 1)
    assert window.first == 0


def test_one_past_the_slot_scrolls_one_row() -> None:
    window = window_rows(90, MENU_VISIBLE_ROWS)
    assert window.first == 1
    assert window.above == 1


def test_the_selection_is_always_inside_the_window() -> None:
    """The property that made the bug: every index is drawable."""
    for total in (1, 2, 8, 9, 90):
        for selected in range(total):
            window = window_rows(total, selected)
            assert window.first <= selected < window.last, (total, selected, window)


def test_the_end_of_the_list_pins_to_the_bottom() -> None:
    window = window_rows(90, 89)
    assert window.last == 90
    assert window.below == 0
    assert window.above == 90 - MENU_VISIBLE_ROWS


def test_the_window_never_runs_past_the_end() -> None:
    window = window_rows(10, 9)
    assert window.last <= 10
    assert window.last - window.first == MENU_VISIBLE_ROWS


def test_a_stale_selection_is_clamped_not_raised() -> None:
    """A key handler must not turn a stale index into a traceback."""
    assert window_rows(3, 99).last == 3
    assert window_rows(3, -5).first == 0


def test_an_empty_list_draws_nothing() -> None:
    assert window_rows(0, 0).empty


def test_the_counts_are_the_rows_outside_the_window() -> None:
    window = window_rows(90, 45)
    assert window.above + (window.last - window.first) + window.below == 90


def test_both_counts_are_drawn_when_the_list_overhangs_both_ways() -> None:
    labels = more_rows(12, 5)
    assert labels == ["↑ 12 more", "↓ 5 more"]


def test_a_count_of_one_still_reads_as_a_sentence() -> None:
    assert more_rows(0, 1) == ["↓ 1 more"]


# ── the painted popup ────────────────────────────────────────────────────────


async def _open_menu(width: int = 100, height: int = 30) -> tuple:
    """Open the popup the way a user does: focus the prompt and type ``/``."""
    app = _Harness()
    pilot_context = app.run_test(size=(width, height))
    pilot = await pilot_context.__aenter__()
    await pilot.pause()
    composer = app.query_one(Composer)
    composer.focus_input()
    await pilot.pause()
    await pilot.press("slash")
    await pilot.pause()
    return pilot_context, pilot, composer


async def _menu_text(composer: Composer) -> list[str]:
    from textual.widgets import Static

    painted = composer.query_one("#composer-menu", Static).render()
    plain = painted.plain if hasattr(painted, "plain") else str(painted)
    return plain.split("\n")


async def test_the_popup_says_how_many_commands_are_below_the_fold() -> None:
    """``/`` in a real widget shows the overhang, not a silent truncation."""
    ctx, _pilot, composer = await _open_menu()
    try:
        lines = await _menu_text(composer)
        assert len(composer._menu_rows) > MENU_VISIBLE_ROWS
        hidden = len(composer._menu_rows) - MENU_VISIBLE_ROWS
        assert lines[-1].strip() == f"↓ {hidden} more"
    finally:
        await ctx.__aexit__(None, None, None)


async def test_the_selected_row_is_painted_after_walking_past_the_fold() -> None:
    """The bug itself: ↓ used to move a highlight nobody could see."""
    ctx, _pilot, composer = await _open_menu()
    try:
        for _ in range(MENU_VISIBLE_ROWS + 2):
            composer.move_menu(1)
        lines = await _menu_text(composer)
        chosen = composer._menu_rows[composer._menu_index].syntax
        assert any(line.strip().startswith(f"❯ {chosen}") for line in lines), lines
    finally:
        await ctx.__aexit__(None, None, None)


async def test_walking_up_from_scratch_reveals_the_upper_count() -> None:
    ctx, pilot, composer = await _open_menu()
    try:
        composer._menu_index = len(composer._menu_rows) - 1
        composer._paint_menu()
        await pilot.pause()
        lines = await _menu_text(composer)
        assert lines[0].strip().startswith("↑ ")
    finally:
        await ctx.__aexit__(None, None, None)


async def test_wrapping_past_the_end_returns_to_the_top_of_the_list() -> None:
    ctx, _pilot, composer = await _open_menu()
    try:
        composer._menu_index = len(composer._menu_rows) - 1
        composer.move_menu(1)
        assert composer._menu_index == 0
        lines = await _menu_text(composer)
        assert not lines[0].strip().startswith("↑ ")
    finally:
        await ctx.__aexit__(None, None, None)


async def test_every_real_command_is_reachable_by_arrowing() -> None:
    """Ninety rows of ↓ must visit every command, not just the first eight."""
    ctx, _pilot, composer = await _open_menu()
    try:
        seen = set()
        for _ in range(len(composer._menu_rows)):
            seen.add(composer._menu_index)
            composer.move_menu(1)
        assert seen == set(range(len(composer._menu_rows)))
    finally:
        await ctx.__aexit__(None, None, None)


async def test_a_mention_popup_also_keeps_its_selection_visible() -> None:
    """The ``@`` popup shares the painter, so it inherits the window."""
    ctx, pilot, composer = await _open_menu()
    try:
        from agt.tui.mentions import Mention

        rows = [
            Mention(insert=f"@agent{n}", label=f"@agent{n}", kind="agent")
            for n in range(1, 30)
        ]
        composer._menu_rows = rows
        composer._menu_kind = "mention"
        composer._menu_index = len(rows) - 1
        composer._paint_menu()
        await pilot.pause()
        lines = await _menu_text(composer)
        assert "@agent29" in "\n".join(lines)
    finally:
        await ctx.__aexit__(None, None, None)
