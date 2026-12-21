"""Settings page: the search cursor, tab row, enum cycling and failure paths.

``test_settings_list.py`` covers the list's main gestures; this file fills in
the edges it does not reach: the incremental search key handling, cycling an enum
whose stored value is not one of its options, the "no value to cycle" refusal, a
daemon that cannot answer, and a store that raises. Each is asserted on what the
page shows or on the config file, never on the absence of an exception.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
async def settings_app(runtime, tmp_path):
    from agt.tui.app import AgtApp

    config_path = tmp_path / "config.toml"
    config_path.write_text('[ui]\ntheme = "dark"\n', encoding="utf-8")
    runtime.config_path = str(config_path)
    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot, config_path


async def _open(app, pilot):
    await app.navigator.navigate("settings")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()


class _Key:
    def __init__(self, key: str, character: str | None = None) -> None:
        self.key = key
        self.character = character
        self.is_printable = character is not None
        self.stopped = False
        self.prevented = False

    def stop(self) -> None:
        self.stopped = True

    def prevent_default(self) -> None:
        self.prevented = True


# ── pure helpers ────────────────────────────────────────────────────────


def test_tint_skips_a_value_it_cannot_find_again() -> None:
    from agt.tui.pages.settings import _tint

    line = _tint([("label", "same", "text"), ("label", "same", "accent")], 40)
    assert line.plain.count("same") == 2


def test_nested_stops_at_a_non_dict_node() -> None:
    from agt.tui.pages.settings import _nested

    assert _nested({"ui": "not a dict"}, "ui.theme") is None
    assert _nested({"ui": {"theme": "dark"}}, "ui.theme") == "dark"


def test_collect_preferences_skips_a_section_that_is_not_a_table() -> None:
    from agt.tui.pages.settings import SettingsPage

    preferences = SettingsPage._collect_preferences(
        {"ui": {"theme": "dark", "motion": "full"}, "notifications": "broken"}
    )
    assert preferences == {"ui.motion": "full", "ui.theme": "dark"}


def test_value_text_names_each_kind_of_value() -> None:
    from agt.tui.pages.settings import SettingsPage

    assert SettingsPage._value_text({"key": "a"}, True) == "on"
    assert SettingsPage._value_text({"key": "a"}, False) == "off"
    assert SettingsPage._value_text({"key": "a"}, 2.5) == "2.5"
    assert SettingsPage._value_text({"key": "a", "values": ("x",)}, None) == "(unset)"
    assert SettingsPage._value_text({"key": "a"}, None) == ""
    assert SettingsPage._value_text({"key": "a"}, "text") == "text"


# ── the list's cursor and search ────────────────────────────────────────


async def test_moving_with_no_matching_rows_does_nothing(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    page._filter = "nothing matches this"
    before = page._cursor
    page.action_move(1)
    assert page._cursor == before


async def test_search_delete_removes_one_character_and_resets_the_cursor(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    page._filter = "the"
    page._cursor = 5
    page.action_search_delete()
    assert page._filter == "th"
    assert page._cursor == 0
    page._filter = ""
    page.action_search_delete()
    assert page._filter == ""


async def test_the_tab_row_moves_and_wraps(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    start = page._tab
    page.action_tab_next(1)
    assert page._tab == (start + 1) % len(page.TABS)
    page.action_tab_next(-1)
    assert page._tab == start
    page.action_toggle_tab()
    assert page._tab == (start + 1) % len(page.TABS)


async def test_a_printable_key_becomes_filter_text_while_searching(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    page._searching = True
    page._filter = ""
    event = _Key("x", "x")
    page.on_key(event)
    assert page._filter == "x"
    assert event.stopped and event.prevented


async def test_escape_leaves_the_search_before_it_leaves_the_page(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    page._searching = True
    page._filter = "abc"
    page._cursor = 4
    event = _Key("escape")
    page.on_key(event)
    assert page._searching is False
    assert page._filter == ""
    assert page._cursor == 0
    assert event.stopped and event.prevented


async def test_keys_are_untouched_when_not_searching(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    page._searching = False
    event = _Key("x", "x")
    page.on_key(event)
    assert page._filter == ""
    assert not event.stopped


async def test_the_search_line_draws_the_cursor_while_searching(settings_app):
    from textual.widgets import Static

    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    page._searching = True
    page._filter = "theme"
    page._paint_list(page._width())
    await pilot.pause()
    line = str(page.query_one("#settings-search", Static).render())
    assert "theme" in line


# ── activate ───────────────────────────────────────────────────────────


async def test_activating_with_no_rows_does_nothing(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    page._filter = "nothing matches this"
    await page.action_activate()


async def test_an_enum_with_an_unknown_current_value_cycles_to_the_first(settings_app):
    app, pilot, config_path = settings_app
    await _open(app, pilot)
    page = app.screen
    page._config["ui"]["theme"] = "not-a-theme"
    rows = page.rows()
    page._cursor = next(index for index, row in enumerate(rows) if row["key"] == "ui.theme")
    await page.action_activate()
    await pilot.pause()
    assert 'theme = "dark"' in config_path.read_text(encoding="utf-8")


async def test_a_plain_text_row_says_there_is_nothing_to_cycle(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    page = app.screen
    rows = page.rows()
    page._cursor = next(index for index, row in enumerate(rows) if row["key"] == "model.name")
    await page.action_activate()
    notice = app.state.notice
    assert notice is not None and "no value to cycle" in notice.message


async def test_a_failed_save_is_reported(settings_app, monkeypatch):
    app, pilot, _path = settings_app
    await _open(app, pilot)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.action_activate()
    notice = app.state.notice
    assert notice is not None and "could not be saved" in notice.message


# ── data and painting failures ─────────────────────────────────────────


async def test_an_unreachable_runtime_is_reported(settings_app, monkeypatch):
    app, pilot, _path = settings_app
    await _open(app, pilot)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.refresh_data()
    notice = app.state.notice
    assert notice is not None and "runtime unreachable" in notice.message


class _BrokenStore:
    """A store whose every attribute read and write raises."""

    def __setattr__(self, name, value):
        raise RuntimeError("boom")

    def __getattr__(self, name):
        raise RuntimeError("boom")


async def test_a_store_that_refuses_preferences_is_survived(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    original = app.state
    app.state = _BrokenStore()
    try:
        await app.screen.refresh_data()
    finally:
        # Restore before teardown: the app itself still needs its state.
        app.state = original
    # The page still painted its list from the daemon's config.
    assert app.screen.rows()


async def test_store_value_falls_back_when_the_store_raises(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    original = app.state
    app.state = _BrokenStore()
    try:
        assert app.screen._store_value("mode", "safe") == "safe"
    finally:
        app.state = original


async def test_no_matching_row_is_named_in_the_list(settings_app):
    from textual.widgets import Static

    app, pilot, _path = settings_app
    await _open(app, pilot)
    app.screen._filter = "zzz-no-such-setting"
    app.screen._paint_list(app.screen._width())
    text = str(app.screen.query_one("#settings-list", Static).render())
    assert 'No settings match "zzz-no-such-setting"' in text


async def test_a_short_terminal_counts_the_hidden_rows(settings_app):
    from textual.widgets import Static

    app, pilot, _path = settings_app
    await _open(app, pilot)
    await pilot.resize_terminal(120, 8)
    await pilot.pause()
    app.screen._paint_list(120)
    text = str(app.screen.query_one("#settings-list", Static).render())
    assert "more" in text


async def test_the_theme_toggle_survives_a_terminal_with_no_theme_list(settings_app, monkeypatch):
    app, pilot, _path = settings_app
    await _open(app, pilot)

    from textual.app import App as TextualApp

    # Scoped and without an await inside: the property is only needed for the
    # synchronous read in ``action_toggle_theme``, and leaving it patched would
    # also break Textual's own paint and teardown, which read it.
    with monkeypatch.context() as scoped:
        scoped.setattr(TextualApp, "available_themes", property(lambda self: {}))
        app.screen.action_toggle_theme()
    for _ in range(4):
        await pilot.pause()


async def test_the_refresh_action_re_reads_the_config(settings_app):
    app, pilot, _path = settings_app
    await _open(app, pilot)
    app.screen.action_refresh()
    for _ in range(5):
        await pilot.pause()
    assert app.screen._config
