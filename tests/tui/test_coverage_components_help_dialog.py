"""Coverage of the help dialog's tabs and scrolling (``help_dialog``).

The dialog is three tabs of text over the command registry: the assertions are
on what each tab really prints and on the counts it prints for rows it had to
hide.
"""

from __future__ import annotations

from rich.text import Text
from textual.app import App
from textual.widgets import Static

from agt.tui.components import help_dialog as help_module
from agt.tui.components.help_dialog import INTRO, MORE_HELP, HelpDialog, _wrap
from agt.tui.shortcuts import NARROW_WIDTH
from agt.tui.templates import CommandTemplate, TemplateSet
from agt.tui.theme import glyphs


class _Harness(App):
    def on_mount(self) -> None:
        self.push_screen(HelpDialog())


def _body(dialog: HelpDialog) -> str:
    return str(dialog.query_one("#help-body", Static).render())


async def test_the_general_tab_shows_the_intro_the_shortcuts_and_more_help():
    app = _Harness()
    async with app.run_test(size=(100, 24)) as pilot:
        await pilot.pause()
        dialog = app.screen
        assert isinstance(dialog, HelpDialog)
        assert dialog._tab == 0
        title = str(dialog.query_one("#help-title", Static).render())
        assert "Help" in title
        for tab in ("General", "Commands", "Custom commands"):
            assert tab in title
        body = _body(dialog)
        assert INTRO.split(",")[0] in body
        assert "Shortcuts" in body
        assert MORE_HELP in body
        foot = str(dialog.query_one("#help-foot", Static).render())
        assert f"{glyphs().left}/{glyphs().right} to switch" in foot
        assert "Esc to close" in foot
        dialog.action_close()
        await pilot.pause()
        assert not isinstance(app.screen, HelpDialog)


async def test_left_and_right_switch_tabs_and_reset_the_command_offset():
    app = _Harness()
    async with app.run_test(size=(100, 24)) as pilot:
        await pilot.pause()
        dialog = app.screen
        dialog._offset = 3
        dialog.action_tab(1)
        assert dialog._tab == 1
        assert dialog._offset == 0, "entering the commands tab starts at the top"
        foot = str(dialog.query_one("#help-foot", Static).render())
        assert f"{glyphs().down} to navigate" in foot
        dialog.action_tab(1)
        assert dialog._tab == 2
        dialog.action_tab(1)
        assert dialog._tab == 0, "the tabs wrap"


async def test_scrolling_only_moves_the_commands_tab():
    app = _Harness()
    async with app.run_test(size=(100, 24)) as pilot:
        await pilot.pause()
        dialog = app.screen
        dialog._tab = 0
        dialog.action_scroll(5)
        assert dialog._offset == 0
        dialog.action_tab(1)
        dialog.action_scroll(5)
        assert dialog._offset == 5
        dialog.action_scroll(-100)
        assert dialog._offset == 0, "it never goes negative"


async def test_the_commands_tab_counts_what_is_hidden_above_and_below():
    app = _Harness()
    async with app.run_test(size=(100, 16)) as pilot:
        await pilot.pause()
        dialog = app.screen
        dialog.action_tab(1)
        entries = dialog._commands()
        visible = dialog._entry_rows()
        assert len(entries) > visible, "this terminal shows fewer commands than exist"
        assert f"{glyphs().down} {len(entries) - visible} more" in _body(dialog)

        dialog._offset = len(entries) - visible
        dialog._paint()
        assert f"{glyphs().up} {dialog._offset} more" in _body(dialog)
        assert f"{glyphs().down} 0 more" not in _body(dialog)


async def test_the_custom_tab_lists_the_projects_commands(monkeypatch):
    found = TemplateSet(
        templates={"deploy": CommandTemplate(name="deploy", body="ship it", description="Ship it")}
    )
    monkeypatch.setattr(help_module, "load_templates", lambda workspace=None: found)
    app = _Harness()
    async with app.run_test(size=(100, 24)) as pilot:
        await pilot.pause()
        dialog = app.screen
        dialog._tab = 2
        dialog._paint()
        body = _body(dialog)
        assert "/deploy" in body
        assert "Ship it" in body


async def test_a_broken_commands_directory_does_not_take_the_dialog_down(monkeypatch):
    def explode(workspace=None):
        raise OSError("boom")

    monkeypatch.setattr(help_module, "load_templates", explode)
    app = _Harness()
    async with app.run_test(size=(100, 24)) as pilot:
        await pilot.pause()
        dialog = app.screen
        dialog._tab = 2
        dialog._paint()
        body = _body(dialog)
        assert "No custom commands in this project." in body
        assert ".agt/commands/<name>.md" in body


def test_the_unmounted_fallbacks_are_quiet():
    dialog = HelpDialog()
    assert dialog._width() == NARROW_WIDTH
    assert dialog._height() == 24
    dialog._paint()  # no widgets to paint into: must not raise
    dialog._set("#help-body", Text("x"))


def test_wrapping_empty_text_is_one_empty_line():
    assert _wrap("", 10) == [""]
    assert _wrap("one two three", 8) == ["one two", "three"]
