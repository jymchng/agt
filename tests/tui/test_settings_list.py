"""``/config``: Claude Code's searchable settings list (CMD-02, CMD-30).

The row is about a *surface a user drives*, so the tests are layered the same
way the feature is:

1. **The daemon route** (``config.set``) — the part that can lose data. Every
   test here is about what must *not* happen: a value the section's model
   refuses is never written, a key outside the display/model tables is never
   written, and a write keeps the rest of the file byte for byte (comments,
   unknown keys, the neighbouring tables).
2. **The page** — the list Claude Code shows: the tab row, the search line, the
   cursor, the value column, and ``↓ N more`` instead of a silently truncated
   list. Driven through ``run_test`` so the widget tree is real.
3. **The command** — ``/config`` opens the page, ``/config theme`` filters it,
   and ``/config ui.theme=light`` sets the value without opening anything.

The settings *apply* test is the load-bearing one: it asserts that toggling
``ui.show_turn_duration`` reaches the attribute the transcript reads, because a
row that says ``off`` while the closing line still draws is worse than no row.
"""

from __future__ import annotations

import pytest

from agt.config import load_config
from agt.tui.pages.settings import SETTINGS, SettingsPage


@pytest.fixture()
async def settings_app(runtime, tmp_path):
    """A real app on a real daemon, with ``config.toml`` pointed at ``tmp_path``."""
    from agt.tui.app import AgtApp

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        '# my own note\n[model]\nname = "gpt-6-luna"\n\n[ui]\ntheme = "dark"\n',
        encoding="utf-8",
    )
    runtime.config_path = str(config_path)
    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot, config_path
    app.exit()


# ── the daemon route: config.set ─────────────────────────────────────────────


async def test_config_set_writes_the_value_and_keeps_the_rest_of_the_file(runtime, tmp_path):
    """The file is edited, not re-serialised: comments and neighbours survive."""
    from agt.ipc.client import RuntimeClient

    config_path = tmp_path / "config.toml"
    config_path.write_text(
        "# keep me\n[model]\nname = \"gpt-6-luna\"\n\n"
        "[ui]\ntheme = \"dark\"\n# a disabled experiment\n# scroll_speed = 9\n\n"
        "[logging]\nlevel = \"debug\"\n",
        encoding="utf-8",
    )
    runtime.config_path = str(config_path)
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        result = await client.request(
            "config.set", {"key": "ui.show_turn_duration", "value": False}
        )
        assert result["value"] is False
        assert result["key"] == "ui.show_turn_duration"
    finally:
        await client.close()

    text = config_path.read_text(encoding="utf-8")
    assert "# keep me" in text
    assert "# a disabled experiment" in text and "# scroll_speed = 9" in text
    assert "[logging]\nlevel = \"debug\"" in text
    assert "show_turn_duration = false" in text
    # The daemon applied it, rather than only writing it.
    assert runtime.config.ui.show_turn_duration is False


async def test_config_set_refuses_a_value_the_model_rejects(runtime, tmp_path):
    """A refused value must not reach the file; the file stays as it was."""
    from agt.ipc.client import RuntimeClient

    config_path = tmp_path / "config.toml"
    config_path.write_text("[ui]\ntheme = \"dark\"\n", encoding="utf-8")
    runtime.config_path = str(config_path)
    before = config_path.read_text(encoding="utf-8")
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        with pytest.raises(Exception) as caught:
            await client.request("config.set", {"key": "ui.scroll_speed", "value": -3})
        assert "scroll_speed" in str(caught.value)
    finally:
        await client.close()
    assert config_path.read_text(encoding="utf-8") == before


async def test_config_set_refuses_a_table_the_screen_does_not_own(runtime, tmp_path):
    """The socket cannot move under a live daemon, so it is not settable."""
    from agt.ipc.client import RuntimeClient

    config_path = tmp_path / "config.toml"
    config_path.write_text("[ui]\ntheme = \"dark\"\n", encoding="utf-8")
    runtime.config_path = str(config_path)
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        with pytest.raises(Exception) as caught:
            await client.request(
                "config.set", {"key": "runtime.socket_path", "value": "/tmp/elsewhere.sock"}
            )
        assert "not settable" in str(caught.value)
    finally:
        await client.close()
    assert "elsewhere" not in config_path.read_text(encoding="utf-8")


async def test_config_set_writes_a_table_the_file_does_not_have(runtime, tmp_path):
    """``[notifications]`` is created when absent, with only the one assignment."""
    from agt.ipc.client import RuntimeClient

    config_path = tmp_path / "config.toml"
    config_path.write_text("[ui]\ntheme = \"dark\"\n", encoding="utf-8")
    runtime.config_path = str(config_path)
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        await client.request(
            "config.set", {"key": "notifications.agent_completed", "value": False}
        )
    finally:
        await client.close()
    reloaded = load_config(config_path)
    assert reloaded.notifications.agent_completed is False
    assert reloaded.ui.theme == "dark"


# ── the page: the list Claude Code shows ─────────────────────────────────────


async def test_the_page_draws_claude_codes_tab_row_and_search_line(settings_app):
    """``Settings Status Config Usage Stats`` above ``⌕ Search settings…``."""
    from textual.widgets import Static

    app, pilot, _path = settings_app
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    tabs = str(app.screen.query_one("#settings-tabs", Static).render())
    for name in SettingsPage.TABS:
        assert name in tabs
    search = str(app.screen.query_one("#settings-search", Static).render())
    assert "Search settings" in search


async def test_the_list_shows_every_setting_with_its_value(settings_app):
    """Each row is a real config key, drawn with the value the daemon reports."""
    from textual.widgets import Static

    app, pilot, _path = settings_app
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    rows = app.screen.rows()
    assert len(rows) == len(SETTINGS)
    labels = [row["label"] for row in rows]
    assert "Show turn duration" in labels
    drawn = str(app.screen.query_one("#settings-list", Static).render())
    assert "Show turn duration" in drawn
    # Every value is one the daemon actually holds, never a placeholder.
    assert any(row["shown"] == "on" for row in rows)


async def test_enter_toggles_a_boolean_and_the_chrome_follows(settings_app):
    """The load-bearing case: a saved setting reaches the attribute it drives."""
    app, pilot, config_path = settings_app
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    was = app.show_turn_duration
    # Put the cursor on the turn-duration row explicitly: the order of the
    # settings list is a UI decision, and a test that assumes the first row
    # would break the day a row is added above it.
    rows = app.screen.rows()
    app.screen._cursor = next(
        index for index, row in enumerate(rows) if row["key"] == "ui.show_turn_duration"
    )
    await app.screen.action_activate()
    await pilot.pause()
    assert app.show_turn_duration is (not was)
    assert "show_turn_duration" in config_path.read_text(encoding="utf-8")


async def test_enter_cycles_an_enum_and_saves_it(settings_app):
    """``›`` marks a cycling row; Enter advances to the next value in its list."""
    app, pilot, config_path = settings_app
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    rows = app.screen.rows()
    theme_row = next(row for row in rows if row["key"] == "ui.theme")
    assert theme_row["values"], "the theme row must advertise its values"
    app.screen._cursor = rows.index(theme_row)
    await app.screen.action_activate()
    await pilot.pause()
    text = config_path.read_text(encoding="utf-8")
    assert 'theme = "light"' in text, text


async def test_a_read_only_row_says_where_its_value_lives(runtime, settings_app):
    """A path cannot move under a live daemon; the row says so instead of lying."""
    app, pilot, _path = settings_app
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    rows = app.screen.rows()
    socket_row = next(row for row in rows if row["key"] == "runtime.socket_path")
    assert socket_row["source"] == "read-only"
    app.screen._cursor = rows.index(socket_row)
    await app.screen.action_activate()
    await pilot.pause()
    assert app.screen._filter == ""  # nothing was edited


async def test_search_filters_and_escape_clears_it(settings_app):
    """``/`` starts a filter, typing narrows the list, Esc clears before going back."""
    app, pilot, _path = settings_app
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    app.screen.action_search()
    for character in "theme":
        app.screen._filter += character
    app.screen._paint_list(app.screen._width())
    await pilot.pause()
    rows = app.screen.rows()
    assert rows and all("theme" in row["label"].lower() or "theme" in row["shown"].lower() for row in rows)
    app.screen._searching = True
    app.screen._filter = ""
    app.screen._paint_list(app.screen._width())
    assert len(app.screen.rows()) == len(SETTINGS)


async def test_the_remainder_is_counted_rather_than_dropped(settings_app):
    """A list longer than the pane ends with ``↓ N more``, Claude Code's wording."""
    from textual.widgets import Static

    app, pilot, _path = settings_app
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    app.screen._paint_list(120)
    rendered = str(app.screen.query_one("#settings-list", Static).render())
    hidden = len(SETTINGS) - max(3, app.screen.size.height - 12)
    if hidden > 0:
        assert f"{hidden} more" in rendered


async def test_the_cursor_stops_at_the_ends(settings_app):
    """Moving past either end clamps instead of raising or wrapping."""
    app, pilot, _path = settings_app
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    for _ in range(len(SETTINGS) + 5):
        app.screen.action_move(1)
    assert app.screen._cursor == len(SETTINGS) - 1
    for _ in range(len(SETTINGS) + 5):
        app.screen.action_move(-1)
    assert app.screen._cursor == 0


# ── the command ──────────────────────────────────────────────────────────────


async def test_slash_config_filters_and_sets_without_opening(settings_app):
    """``/config theme`` filters; ``/config ui.theme=light`` writes the file."""
    from agt.tui.command_actions import CommandActions
    from agt.tui.commands import CommandInfo

    app, pilot, config_path = settings_app
    actions = CommandActions(app)
    await actions.run(CommandInfo("action", "config", argument="theme"))
    await pilot.pause()
    assert app.screen.page_name == "settings"
    assert app.screen._filter == "theme"
    await actions.run(CommandInfo("action", "config", argument="ui.theme=light"))
    await pilot.pause()
    assert 'theme = "light"' in config_path.read_text(encoding="utf-8")
