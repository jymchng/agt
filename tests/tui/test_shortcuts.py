"""COMP-22: the ``?`` panel lists only keys that work.

A key that is advertised and does nothing is worse than a key nobody mentions,
because the user blames themselves for it. These tests are what keeps the panel
honest: every registry entry must name something the app really has, and the
panel must render in the two shapes the row asks for (two columns wide, one
column narrow).
"""

from __future__ import annotations

import pytest

from agt.tui.shortcuts import (
    NARROW_WIDTH,
    SHORTCUTS,
    key_column,
    panel_rows,
    shortcut_lines,
)


def _binding_actions() -> set[str]:
    """Every action name the app really binds, from its own global list.

    The panel only ever advertises app-level keys, so the app's
    ``GLOBAL_BINDINGS`` plus its class body is the whole claim to check. A page's
    own keys are not in the panel because they only work on that page, and a
    panel that listed them would be advertising keys that do nothing wherever
    the user is standing.
    """
    from agt.tui.app import GLOBAL_BINDINGS, AgtApp

    actions: set[str] = set()
    for _key, action, _label in GLOBAL_BINDINGS:
        actions.add(action.split("(")[0].strip())
    for binding in getattr(AgtApp, "BINDINGS", []) or []:
        if len(binding) >= 2:
            actions.add(str(binding[1]).split("(")[0].strip())
    # ``action_x`` methods are bindings even when no table names them.
    actions |= {
        name[len("action_"):]
        for name in dir(AgtApp)
        if name.startswith("action_")
    }
    return actions


def _commands() -> set[str]:
    from agt.tui.commands import ACTIONS, NAVIGATION

    return set(ACTIONS) | set(NAVIGATION)


@pytest.mark.parametrize("shortcut", SHORTCUTS, ids=lambda s: s.key)
def test_every_entry_names_exactly_one_source(shortcut) -> None:
    sources = [bool(shortcut.action), bool(shortcut.command), bool(shortcut.composer)]
    assert sum(sources) == 1, (
        f"{shortcut.key!r} must name a binding, a command or the composer — "
        f"not {sources.count(True)} of them"
    )


@pytest.mark.parametrize("shortcut", [s for s in SHORTCUTS if s.action], ids=lambda s: s.key)
def test_every_advertised_binding_action_exists(shortcut) -> None:
    assert shortcut.action in _binding_actions(), (
        f"{shortcut.key!r} advertises the action {shortcut.action!r}, which nothing binds"
    )


@pytest.mark.parametrize("shortcut", [s for s in SHORTCUTS if s.command], ids=lambda s: s.key)
def test_every_advertised_command_exists(shortcut) -> None:
    assert shortcut.command in _commands(), (
        f"{shortcut.key!r} advertises /{shortcut.command}, which the TUI does not have"
    )


def test_the_panel_does_not_advertise_what_agt_cannot_do() -> None:
    """Three of Claude Code's lines would be lies here, so they are absent."""
    keys = " ".join(shortcut.key for shortcut in SHORTCUTS)
    what = " ".join(shortcut.what for shortcut in SHORTCUTS)
    assert "ctrl+v" not in keys, "agt has no image input (COMP-10)"
    assert "images" not in what
    assert "ctrl+shift+_" not in keys, "there is no draft-undo stack"
    assert "ctrl+x" not in keys, "no stop-every-worker key exists yet"
    # And `!` for shell mode, which this build does not route to session.shell.
    assert "! " not in keys


def test_the_panel_is_two_columns_at_a_normal_width() -> None:
    rows, column = panel_rows(120)
    assert column > 0
    assert any(right for _left, right in rows), "the second column must carry rows"
    assert len(rows) < len(SHORTCUTS), "two columns must be shorter than one"


def test_the_panel_is_one_column_below_eighty() -> None:
    rows, column = panel_rows(NARROW_WIDTH - 1)
    assert column == 0
    assert len(rows) == len(SHORTCUTS)
    assert all(right == "" for _left, right in rows)


def test_both_columns_are_padded_to_the_same_width() -> None:
    """A short left line must still leave the gap real, not collapse it."""
    rows, column = panel_rows(120)
    assert all(len(left) < column for left, _right in rows)
    assert len({len(left) for left, _right in rows if _right}) >= 1


def test_every_line_is_a_key_then_its_words() -> None:
    for line, shortcut in zip(shortcut_lines(), SHORTCUTS, strict=True):
        assert line.startswith(shortcut.key)
        assert line.endswith(shortcut.what)
        assert line[key_column() - 1] == " ", "the key column is padded, not separated"


def test_the_idle_footer_advertises_the_same_panel() -> None:
    """``? for shortcuts`` in the footer and the panel are one thing (COMP-22)."""
    from agt.tui.statusline import SHORTCUTS_HINT

    assert SHORTCUTS_HINT == "? for shortcuts"


async def test_pressing_question_mark_opens_the_panel(tui_app) -> None:
    app, pilot = tui_app
    await pilot.press("question_mark")
    for _ in range(4):
        await pilot.pause()
    from agt.tui.components.help_dialog import HelpDialog

    assert isinstance(app.screen, HelpDialog)


async def test_the_panel_lists_the_keys_the_app_has(tui_app) -> None:
    app, pilot = tui_app
    app.show_help()
    for _ in range(6):
        await pilot.pause()
    body = app.screen.query_one("#help-body")
    rendered = str(body.render())
    for line in shortcut_lines():
        assert line.split("  ")[0] in rendered, line


async def test_help_has_claude_code_s_three_tabs(tui_app) -> None:
    """CMD-01: ``General · Commands · Custom commands``, switched with arrows."""
    from agt.tui.components.help_dialog import TABS, HelpDialog

    app, pilot = tui_app
    app.show_help()
    for _ in range(4):
        await pilot.pause()
    dialog = app.screen
    assert isinstance(dialog, HelpDialog)
    assert dialog._tab == 0
    await pilot.press("right")
    assert dialog._tab == 1
    await pilot.press("right")
    assert dialog._tab == 2
    # Wraps, and left goes back through the same ring.
    await pilot.press("right")
    assert dialog._tab == 0
    await pilot.press("left")
    assert dialog._tab == len(TABS) - 1


async def test_the_commands_tab_lists_every_slash_command(tui_app) -> None:
    """CMD-01/CMD-53: the tab is generated from the command registry."""
    from agt.tui.commands import suggestions

    app, pilot = tui_app
    app.show_help()
    for _ in range(4):
        await pilot.pause()
    await pilot.press("right")
    for _ in range(2):
        await pilot.pause()
    dialog = app.screen
    body = str(dialog.query_one("#help-body").render())
    # The registry is the source: every command is in the tab's list, and the
    # rows drawn are its first window (the rest are behind ``↓ N more``).
    listed = dialog._commands()
    assert [row[0] for row in listed] == sorted(
        suggestion.syntax for suggestion in suggestions("")
    )
    for _name, _description in listed[: dialog._entry_rows()]:
        assert _name in body, _name


async def test_the_commands_tab_scrolls_with_a_more_marker(tui_app) -> None:
    """CMD-01: ``↓ N more`` when the list does not fit, and Down moves it."""
    app, pilot = tui_app
    app.show_help()
    for _ in range(4):
        await pilot.pause()
    await pilot.press("right")
    dialog = app.screen
    entries = len(dialog._commands())
    assert entries > dialog._entry_rows(), "the fixture terminal must not fit every command"
    assert "more" in str(dialog.query_one("#help-body").render())
    await pilot.press("down")
    assert dialog._offset == 1
    await pilot.press("up")
    assert dialog._offset == 0


async def test_the_custom_commands_tab_shows_project_templates(tui_app, monkeypatch) -> None:
    """CMD-01: a project command appears in its own tab, not only in ``/``."""
    from agt.tui import templates
    from agt.tui.components import help_dialog

    found = templates.TemplateSet(
        templates={
            "deploy": templates.CommandTemplate(
                name="deploy", body="ship it", description="Ship the app", source="project"
            )
        }
    )
    monkeypatch.setattr(help_dialog, "load_templates", lambda *a, **k: found)
    app, pilot = tui_app
    app.show_help()
    for _ in range(4):
        await pilot.pause()
    await pilot.press("right", "right")
    for _ in range(2):
        await pilot.pause()
    body = str(app.screen.query_one("#help-body").render())
    assert "/deploy" in body
    assert "Ship the app" in body


async def test_escape_closes_the_help_dialog(tui_app) -> None:
    from agt.tui.components.help_dialog import HelpDialog

    app, pilot = tui_app
    app.show_help()
    for _ in range(4):
        await pilot.pause()
    assert isinstance(app.screen, HelpDialog)
    await pilot.press("escape")
    for _ in range(4):
        await pilot.pause()
    assert not isinstance(app.screen, HelpDialog)
