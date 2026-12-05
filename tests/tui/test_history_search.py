"""Ctrl+R: reverse incremental search over sent prompts (KEY-03).

The overlay crashed on the key that opened it — `compose` drew the match rows
before they were mounted, so `query_one("#history-rows")` raised `NoMatches` and
the user got a traceback instead of their history. These tests mount the real
screen, which is the only way that ordering shows up.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from textual.app import App, ComposeResult
from textual.widgets import Input, Static

from agt.tui.components.history_search import HistorySearch


class _Composer:
    """Records what the overlay hands back."""

    def __init__(self) -> None:
        self.text = ""

    def set_text(self, value: str) -> None:
        self.text = value


class _Harness(App):
    def __init__(self) -> None:
        super().__init__()
        self.composer = _Composer()

    def compose(self) -> ComposeResult:
        yield Static("base")

    def on_mount(self) -> None:
        self.push_screen(
            HistorySearch(self.composer, ["first prompt", "second prompt", "third one"])
        )


@asynccontextmanager
async def _mounted():
    app = _Harness()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.pause()
        yield app, pilot


def _rows(screen: HistorySearch) -> str:
    static = screen.query_one("#history-rows", Static)
    rendered = static.render()
    return rendered.plain if hasattr(rendered, "plain") else str(rendered)


async def test_the_overlay_opens_without_raising() -> None:
    async with _mounted() as (app, _pilot):
        screen = app.screen
        assert isinstance(screen, HistorySearch), "the key must open the overlay"
        assert app.is_running


async def test_it_lists_history_newest_first() -> None:
    async with _mounted() as (app, _pilot):
        screen = app.screen
        rows = _rows(screen)
        assert "third one" in rows
        assert rows.index("third one") < rows.index("first prompt")


async def test_typing_filters_and_moves_the_selection() -> None:
    async with _mounted() as (app, pilot):
        screen = app.screen
        screen.query_one("#history-input", Input).value = "sec"
        await pilot.pause()
        rows = _rows(screen)
        assert "second prompt" in rows
        assert "first prompt" not in rows


async def test_a_query_with_no_match_says_so_instead_of_dying() -> None:
    async with _mounted() as (app, pilot):
        screen = app.screen
        screen.query_one("#history-input", Input).value = "zzzz"
        await pilot.pause()
        assert "no matching prompts" in _rows(screen)


async def test_choose_hands_the_prompt_back_to_the_composer() -> None:
    async with _mounted() as (app, pilot):
        screen = app.screen
        screen.query_one("#history-input", Input).value = "first"
        await pilot.pause()
        screen.action_choose()
        await pilot.pause()
        assert app.composer.text == "first prompt"
