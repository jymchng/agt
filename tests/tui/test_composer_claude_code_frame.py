"""The composer's frame is Claude Code's, not OpenCode's gutter box.

Claude Code fences the prompt with a full-width rule above and below, marks it
with a ``❯`` caret and puts the permission state in the *footer*, not in a row
inside the composer::

    ────────────────────────────────────────────────────────
    ❯ Ask anything…
    ────────────────────────────────────────────────────────
      ⏵⏵ accept edits on (shift+tab to cycle) · ? for shortcuts

The old design was OpenCode's: a one-sided ``┃`` gutter, a ``┃ Safe · model``
metadata row and a ``╹▀▀▀…`` foot edge. These tests pin the replacement, so the
box cannot come back without a failure.

Reference: ``captures/tui/06-first-exchange.txt`` (rules + ``❯``) and
``captures/tui/03-welcome-120x40.txt`` (rule above the composer, pill below).
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from textual.app import App, ComposeResult
from textual.widgets import Static

from agt.tui.components.composer import Composer
from agt.tui.theme import glyphs


class _Harness(App):
    """A throwaway app whose only child is the composer."""

    def compose(self) -> ComposeResult:
        yield Composer()


@asynccontextmanager
async def _mounted(width: int = 80, height: int = 12):
    """The harness mounted at *width*, ready to query, torn down on exit."""
    app = _Harness()
    async with app.run_test(size=(width, height)) as pilot:
        await pilot.pause()
        yield app, pilot


def _row_text(app: App, selector: str) -> str:
    static = app.query_one(selector, Static)
    renderable = static.render()
    return renderable.plain if hasattr(renderable, "plain") else str(renderable)


async def test_the_prompt_is_fenced_by_two_full_width_rules() -> None:
    async with _mounted(80) as (app, _pilot):
        top = _row_text(app, "#composer-rule-top")
        bottom = _row_text(app, "#composer-rule-bottom")
        assert top == glyphs().rule * 80
        assert bottom == glyphs().rule * 80


async def test_the_rules_are_the_only_frame_rows() -> None:
    """No gutter, metadata or foot row survives the port."""
    async with _mounted(80) as (app, _pilot):
        for dead in (
            "#composer-top",
            "#composer-gap",
            "#composer-meta",
            "#composer-foot",
            "#composer-row",
        ):
            assert not app.query(dead), f"{dead} is OpenCode's chrome and must not exist"


async def test_the_prompt_is_marked_with_the_claude_code_caret() -> None:
    async with _mounted(80) as (app, _pilot):
        assert _row_text(app, "#composer-lead").strip() == glyphs().prompt
        assert glyphs().prompt == "\u276f"


async def test_the_metadata_row_no_longer_draws_the_mode_or_the_model() -> None:
    """The pill in the footer is the one place the mode appears."""
    async with _mounted(80) as (app, pilot):
        composer = app.query_one(Composer)
        composer.set_mode("Safe")
        composer.set_model("gpt-6-luna", "high")
        await pilot.pause()
        for selector in ("#composer-rule-top", "#composer-rule-bottom", "#composer-lead"):
            text = _row_text(app, selector)
            assert "Safe" not in text
            assert "gpt-6-luna" not in text


async def test_the_rules_track_the_frame_width() -> None:
    for width in (24, 40, 100, 137):
        async with _mounted(width) as (app, _pilot):
            assert _row_text(app, "#composer-rule-top") == glyphs().rule * width


async def test_the_caret_survives_a_minimum_width_frame() -> None:
    """``_cols`` floors at 8, so the caret always has room: one cell."""
    async with _mounted(8) as (app, _pilot):
        assert _row_text(app, "#composer-lead").strip() == glyphs().prompt
        assert _row_text(app, "#composer-rule-top") == glyphs().rule * 8


async def test_the_user_echo_uses_the_same_caret() -> None:
    """A sent message is echoed under ``❯``, not inside a ``┃`` gutter."""
    from agt.tui.transcript import user_band

    rows = [row.plain for row in user_band("explain this repo", 40)]
    assert rows[0].startswith("\u276f explain")
    # Continuation lines indent to the caret's width, with no gutter bar.
    multi = [row.plain for row in user_band("line one\nline two", 40)]
    assert multi[1].startswith("  line two")
    assert not any("\u2503" in row for row in multi)


async def test_the_user_echo_condenses_a_long_message_under_the_caret() -> None:
    from agt.tui.transcript import user_band

    rows = [row.plain for row in user_band("\n".join(f"line {n}" for n in range(1, 21)), 40)]
    assert rows[0].startswith("\u276f ")
    assert any("more lines]" in row for row in rows)


async def test_the_user_echo_sits_on_a_dark_grey_band() -> None:
    """The user's words are tinted so they can be found by shape when scrolling.

    The tint runs the full width of every row, including the cells to the right
    of the text, so the message reads as one block rather than a ragged run.
    """
    from rich.color import Color

    from agt.tui.transcript import user_band

    rows = user_band("explain this repo", 40)
    assert rows, "the echo draws at least one row"
    for row in rows:
        assert len(row.plain) == 40, "the band is padded to the row width"
        tinted = [span for span in row.spans if span.style.bgcolor is not None]
        assert tinted, "the echo carries a background tint"
        assert isinstance(tinted[0].style.bgcolor, Color)


async def test_the_band_tint_comes_from_the_user_bg_token() -> None:
    """The tint is the palette's ``user_bg``, so a theme switch re-tints it."""
    from rich.color import ColorType

    from agt.tui.theme import style
    from agt.tui.transcript import user_band

    expected = style("text", background="user_bg").bgcolor
    assert expected is not None
    row = user_band("hi", 20)[0]
    tinted = [span.style.bgcolor for span in row.spans if span.style.bgcolor is not None]
    assert tinted, "the echo is tinted"
    assert tinted[0].triplet == expected.triplet
    assert expected.type is ColorType.TRUECOLOR


async def test_the_prompt_growth_cap_is_a_share_of_the_terminal() -> None:
    """COMP-04/D16: ``max(3, rows/3)`` rows, not a fixed eight.

    The cap is set on resize, so a tall terminal lets a long prompt grow and a
    short one keeps at least three rows. Eight was right only at 24 rows.
    """
    async with _mounted(80, height=60) as (app, _pilot):
        area = app.query_one("#composer-input")
        assert area.styles.max_height.value == 20
    async with _mounted(80, height=24) as (app, _pilot):
        area = app.query_one("#composer-input")
        assert area.styles.max_height.value == 8
    async with _mounted(80, height=9) as (app, _pilot):
        area = app.query_one("#composer-input")
        assert area.styles.max_height.value == 3, "three rows is the floor"
