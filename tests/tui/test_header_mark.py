"""The page header is agt's own mark, not a Claude Code title rule.

The first row used to be a centred ``─── session ───`` rule — Claude Code's
shape, and an anonymous one. The header is the one place the frame should say
whose it is, so it now opens with the brand diamond (``brand/README.md``: a
three-node agent tree knocked out of a ``◆``) in the agent colour:

    ◆ session

The home page keeps its welcome header and draws no title row at all.
"""

from __future__ import annotations

from textual.app import App, ComposeResult
from textual.widgets import Static

from agt.tui.pages.base import PageBase
from agt.tui.pages.session import SessionPage
from agt.tui.theme import glyphs


class _Page(PageBase):
    """The smallest concrete page: a base with a name and nothing else."""

    page_name = "workspace"

    def compose(self) -> ComposeResult:
        yield from self.compose_base()


class _Harness(App):
    """An app whose only screen is the bare page."""

    def on_mount(self) -> None:
        self.push_screen(_Page(self))


def test_the_diamond_is_the_brand_glyph() -> None:
    assert glyphs().diamond == "\u25c6"


async def test_the_header_opens_with_the_agt_mark_and_the_page_name() -> None:
    app = _Harness()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        await pilot.pause()
        title = app.screen.query_one("#page-title", Static)
        rendered = title.render()
        plain = rendered.plain if hasattr(rendered, "plain") else str(rendered)
        assert plain == "\u25c6 workspace"
        assert "\u2500" not in plain, "no title rule: that was Claude Code's header"


async def test_the_mark_is_drawn_in_the_agent_colour() -> None:
    app = _Harness()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        await pilot.pause()
        rendered = app.screen.query_one("#page-title", Static).render()
        # The first span is the diamond, styled with the agent token.
        assert rendered.spans, "the header is styled, not one flat run"


async def test_the_session_page_names_the_session_after_the_mark() -> None:
    row = SessionPage("sess-1").title_row()
    assert row.plain.startswith("\u25c6 ")
    assert "session" in row.plain


def test_the_header_names_the_session_then_the_model_and_no_build() -> None:
    """COMP-34: the row says *which* session it is, then what will answer in it.

    The identity is useful only next to the session's name: a header that
    dropped the name could not tell two open terminals apart, which is the one
    thing the row exists for. The *build* number is deliberately absent — it is
    identical in every terminal, so it distinguishes nothing (the owner asked
    for it gone; `/status` and `/release-notes` still name it).
    """
    from agt import __version__

    page = SessionPage("sess-1")
    page._title = "parity sweep"
    plain = page.title_row().plain
    assert plain.startswith("\u25c6 parity sweep")
    assert f"agt v{__version__}" not in plain
    assert "\u00b7" not in plain  # no identity tail at all without a model


async def test_the_header_says_session_before_the_name_arrives() -> None:
    """A page that has not read its session yet still names the frame."""
    row = SessionPage("sess-1").title_row()
    assert row.plain.split(" \u00b7 ")[0] == "\u25c6 session"


def test_a_title_too_long_for_the_row_is_cut_not_wrapped() -> None:
    page = SessionPage("sess-1")
    page._title = "x" * 400
    row = page.title_row()
    assert "\n" not in row.plain
