"""`!` is Claude Code's shell mode, not a character (COMP-19).

Typing `!` on an empty prompt must switch the *prompt* into shell mode: the caret
becomes `!`, the placeholder says what will happen, and Enter runs the command
instead of sending a message. Anywhere else `!` is ordinary punctuation, and Esc
or an empty Enter leaves the mode.
"""

from __future__ import annotations

from contextlib import asynccontextmanager

from textual.app import App, ComposeResult
from textual.widgets import Static

from agt.tui.components.composer import PLACEHOLDER, Composer


class _Harness(App):
    """A throwaway app that records every Submitted message."""

    def __init__(self) -> None:
        super().__init__()
        self.submitted: list = []

    def compose(self) -> ComposeResult:
        yield Composer()

    def on_composer_submitted(self, event: Composer.Submitted) -> None:
        self.submitted.append(event)


@asynccontextmanager
async def _mounted():
    app = _Harness()
    async with app.run_test(size=(80, 12)) as pilot:
        await pilot.pause()
        yield app, pilot


def _lead(app: App) -> str:
    static = app.query_one("#composer-lead", Static)
    rendered = static.render()
    return rendered.plain if hasattr(rendered, "plain") else str(rendered)


async def test_bang_on_an_empty_prompt_enters_shell_mode_and_types_nothing() -> None:
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.focus()
        await pilot.press("!")
        await pilot.pause()
        assert composer.shell_mode is True
        assert composer.text == "", "the ! is the mode marker, not text"
        assert _lead(app) == "!"
        assert "shell" in composer._area.placeholder.lower()


async def test_a_bang_mid_sentence_is_just_punctuation() -> None:
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.focus()
        await pilot.press(*"wow")
        await pilot.press("!")
        await pilot.pause()
        assert composer.shell_mode is False
        assert composer.text == "wow!"


async def test_enter_in_shell_mode_runs_the_command_not_a_message() -> None:
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.focus()
        await pilot.press("!")
        await pilot.press(*"ls -la")
        await pilot.press("enter")
        await pilot.pause()
        assert len(app.submitted) == 1
        sent = app.submitted[0]
        assert sent.text == "ls -la"
        assert sent.shell is True, "the page must run it, not submit a turn"
        assert composer.shell_mode is False, "one command per !"
        assert composer.text == ""


async def test_an_ordinary_enter_still_submits_a_message() -> None:
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.focus()
        await pilot.press(*"hello")
        await pilot.press("enter")
        await pilot.pause()
        assert app.submitted[0].shell is False


async def test_an_empty_enter_leaves_shell_mode_without_running_anything() -> None:
    async with _mounted() as (app, pilot):
        composer = app.query_one(Composer)
        composer._area.focus()
        await pilot.press("!")
        await pilot.press("enter")
        await pilot.pause()
        assert app.submitted == []
        assert composer.shell_mode is False
        assert composer._area.placeholder == PLACEHOLDER
        assert _lead(app) != "!"
