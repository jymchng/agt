"""Enter on an exact ``/command`` runs it, as Claude Code does (COMP-14).

Found by driving the real TUI: typing ``/status`` and pressing Enter once only
had the effect of accepting the menu row, so the command needed a *second*
Enter. Claude Code charges one keystroke, and every ``/`` command in the
reference behaves that way — the menu's job is to complete what is half-typed,
and there is nothing half-typed once the prompt is the highlighted row.
"""

from __future__ import annotations

import pytest
from textual.app import App, ComposeResult

from agt.tui.components.composer import Composer


class _Harness(App):
    """A minimal app whose only child is the composer; it records submissions."""

    def __init__(self) -> None:
        super().__init__()
        self.submitted: list = []

    def compose(self) -> ComposeResult:
        yield Composer()

    def on_composer_submitted(self, event: Composer.Submitted) -> None:
        self.submitted.append(event)


@pytest.fixture()
def composer_app():
    return _Harness


async def test_an_exact_command_is_run_by_the_first_enter(composer_app) -> None:
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "/status":
            await pilot.press(character)
        await pilot.pause()
        assert composer.menu_open, "the menu offers /status as you type"
        assert composer.text == "/status"

        await pilot.press("enter")
        await pilot.pause()

        assert [event.text for event in app.submitted] == ["/status"]


async def test_a_prefix_still_only_completes(composer_app) -> None:
    """``/sta`` is a choice in progress, not the command itself."""
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "/stat":
            await pilot.press(character)
        await pilot.pause()
        assert composer.menu_open

        await pilot.press("enter")
        await pilot.pause()

        assert app.submitted == [], "a half-typed command must never be sent"
        assert composer.text.startswith("/stat")
        assert not composer.menu_open


async def test_a_mention_is_never_exact(composer_app) -> None:
    """An ``@`` mention needs an argument, so Enter only completes it."""
    app = composer_app()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.set_mention_sources(
            [{"name": "reviewer", "id": "id-rev", "role": "worker", "status": "idle"}], ""
        )
        composer.focus_input()
        await pilot.pause()
        for character in "@reviewer":
            await pilot.press(character)
        await pilot.pause()
        assert composer.menu_open

        await pilot.press("enter")
        await pilot.pause()

        assert app.submitted == [], "the mention inserts a token, it does not submit"
        assert composer.text == "@reviewer "
