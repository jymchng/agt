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


async def test_typing_a_real_prompt_never_crashes_the_key_handler() -> None:
    """The user-visible bug: typing ``/goal `` raised ``KeyError: 'dim'``.

    A hint is decoration, and this path runs from the prompt's key handler, so
    an unknown theme token (or any other drawing fault) must leave the prompt
    working. The regression is asserted end to end: the text lands *and* the
    app is still alive.
    """
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.focus()
        await pilot.press(*"/goal ")
        await pilot.pause()
        assert composer.text == "/goal "
        assert app.is_running


async def test_a_broken_theme_token_does_not_escape_the_hint_painter(monkeypatch) -> None:
    """Even if a bad token slips in, the keystroke survives it."""
    from agt.tui import components

    async with _mounted() as (app, _pilot):
        composer = app.query_one(Composer)

        def _boom(_token: str) -> object:
            raise KeyError("unknown theme token 'dim'")

        monkeypatch.setattr(components.composer, "style", _boom)
        composer._area.text = "/goal"
        composer._show_argument_hint()  # must not raise
        assert _hint(app).strip() == ""


async def test_submitting_clears_the_hint_with_the_text() -> None:
    """A stale hint under an empty prompt describes nothing.

    ``/scroll-speed`` + Enter left its ``[1-10|accelerate|noaccelerate]`` under
    an empty composer: the prompt cleared, the hint did not. It is the same
    class of bug as the ``KeyError`` above — decoration outliving its subject —
    but it showed only on a real screen, where the leftover read as though the
    command were still waiting for an argument.
    """
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.focus()
        # The hint describes what comes *next*, so it appears once the command
        # name is complete — which is what Tab does here.
        composer._area.text = "/scroll-speed"
        composer._area.move_cursor(composer._area.document.end)
        composer.refresh_menu()
        await pilot.pause()
        composer.complete_from_menu()
        await pilot.pause()
        assert _hint(app).strip() == "[1-10|accelerate|noaccelerate]"
        composer.submit()
        await pilot.pause()
        assert composer.text == ""
        assert _hint(app).strip() == ""
