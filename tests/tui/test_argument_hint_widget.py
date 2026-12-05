"""The argument hint must actually reach the screen, not just the rule (COMP-16).

A helper returning ``"[name]"`` proves nothing if the composer never paints it:
this drives a mounted composer through Tab-completion and reads the widget back.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from textual.app import App, ComposeResult
from textual.widgets import Static

from agt.tui.components.composer import Composer


class _Harness(App):
    def compose(self) -> ComposeResult:
        yield Composer()


@asynccontextmanager
async def _mounted():
    app = _Harness()
    async with app.run_test(size=(80, 12)) as pilot:
        await pilot.pause()
        yield app, pilot


def _hint(app: App) -> str:
    static = app.query_one("#composer-hint", Static)
    renderable = static.render()
    return renderable.plain if hasattr(renderable, "plain") else str(renderable)


async def test_completing_a_command_paints_its_argument_hint() -> None:
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.text = "/model"
        composer._area.move_cursor(composer._area.document.end)
        composer.refresh_menu()
        await pilot.pause()
        # Tab accepts the highlighted row, which is `/model` itself while the
        # prompt is already the whole name.
        composer.complete_from_menu()
        await pilot.pause()
        assert "[name]" in _hint(app)


async def test_the_hint_clears_once_an_argument_is_typed() -> None:
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.text = "/model gpt"
        composer._area.move_cursor(composer._area.document.end)
        composer.refresh_menu()
        await pilot.pause()
        composer.close_menu()
        await pilot.pause()
        assert _hint(app).strip() == ""


async def test_a_command_without_arguments_gets_no_hint() -> None:
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.text = "/status"
        composer._area.move_cursor(composer._area.document.end)
        composer.refresh_menu()
        await pilot.pause()
        composer.complete_from_menu()
        await pilot.pause()
        assert _hint(app).strip() == ""
