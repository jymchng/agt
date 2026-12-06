"""A11Y-02: the glyph set is derived from the terminal, not assumed.

The Unicode box-drawing set is what the captures show, and it is what a modern
terminal draws. It is *not* what every terminal draws: a serial console, a
``TERM=dumb`` pipe pretending to be a terminal, or a host whose locale is not
UTF-8 turns the frame into mojibake. ``resolve_theme`` was written to decide
this and was never called, so those terminals got the Unicode set anyway.

Now the app resolves its theme at startup, and ``glyphs = "auto"`` derives the
set from ``TERM`` and the locale chain; ``unicode``/``ascii`` force one, and
``AGT_TUI_GLYPHS=ascii`` forces ASCII for one shell.
"""

from __future__ import annotations

import pytest

from agt.tui.theme import (
    ASCII_GLYPHS,
    GLYPH_ENV,
    UNICODE_GLYPHS,
    current_theme,
    resolve_theme,
    terminal_is_unicode,
    use_theme,
)


@pytest.fixture(autouse=True)
def _restore_theme():
    """The palette is process-wide; a test that switches it must put it back.

    ``AgtApp`` installs the resolved theme on construction, so a test that
    builds one would otherwise leave the ASCII set installed for every test
    that runs after it in the same process.
    """
    before = current_theme()
    yield
    use_theme(before)


def test_a_utf8_locale_can_draw_the_unicode_set() -> None:
    env = {"TERM": "xterm-256color", "LANG": "en_GB.UTF-8"}
    assert terminal_is_unicode(env) is True
    theme, notices = resolve_theme("dark", "auto", env=env)
    assert theme.glyphs is UNICODE_GLYPHS
    assert notices == ()


def test_a_dumb_terminal_gets_the_ascii_set_with_a_notice() -> None:
    env = {"TERM": "dumb", "LANG": "en_GB.UTF-8"}
    assert terminal_is_unicode(env) is False
    theme, notices = resolve_theme("dark", "auto", env=env)
    assert theme.glyphs is ASCII_GLYPHS
    assert len(notices) == 1 and "ASCII" in notices[0]


def test_a_locale_without_utf8_gets_the_ascii_set() -> None:
    env = {"TERM": "xterm", "LANG": "de_DE.ISO-8859-1"}
    assert terminal_is_unicode(env) is False
    theme, _ = resolve_theme("dark", "auto", env=env)
    assert theme.glyphs is ASCII_GLYPHS


def test_the_first_set_locale_variable_is_the_one_that_decides() -> None:
    """``LC_ALL`` overrides ``LANG``, exactly as the C library honours it."""
    env = {"TERM": "xterm", "LC_ALL": "C", "LANG": "en_GB.UTF-8"}
    assert terminal_is_unicode(env) is False
    env = {"TERM": "xterm", "LC_ALL": "en_US.UTF-8", "LANG": "C"}
    assert terminal_is_unicode(env) is True


def test_no_locale_at_all_is_assumed_utf8() -> None:
    """A terminal that says nothing is not evidence *against* the Unicode set."""
    assert terminal_is_unicode({"TERM": "xterm-256color"}) is True


def test_the_environment_can_force_ascii() -> None:
    env = {GLYPH_ENV: "ascii", "TERM": "xterm-256color", "LANG": "en_GB.UTF-8"}
    assert terminal_is_unicode(env) is False


@pytest.mark.parametrize("setting", ["unicode", "ascii"])
def test_an_explicit_setting_wins_over_the_terminal(setting: str) -> None:
    env = {"TERM": "dumb", "LANG": "C"}
    theme, notices = resolve_theme("dark", setting, env=env)
    assert theme.glyphs is (ASCII_GLYPHS if setting == "ascii" else UNICODE_GLYPHS)
    assert notices == (), "a setting the user chose is not a fallback to announce"


def test_no_color_still_wins() -> None:
    theme, _ = resolve_theme("dark", "auto", env={"NO_COLOR": "1", "LANG": "en_GB.UTF-8"})
    assert theme.name == "no-color"


def test_an_unknown_theme_falls_back_and_says_so() -> None:
    theme, notices = resolve_theme("no-such-theme", "auto", env={"LANG": "en_GB.UTF-8"})
    assert theme.name == "dark"
    assert notices and "no-such-theme" in notices[0]


async def test_the_app_resolves_its_glyphs_at_startup(tmp_path) -> None:
    """The startup path calls the resolver, which is the whole of A11Y-02."""
    from agt.tui.app import AgtApp

    use_theme(resolve_theme("dark", "unicode", env={})[0])
    assert current_theme().glyphs is UNICODE_GLYPHS
    AgtApp(str(tmp_path / "agt.sock"), glyphs_setting="ascii")
    assert current_theme().glyphs is ASCII_GLYPHS


async def test_the_app_says_when_the_terminal_forced_ascii(tmp_path, monkeypatch) -> None:
    from agt.tui.app import AgtApp

    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.delenv(GLYPH_ENV, raising=False)
    monkeypatch.setenv("LANG", "en_GB.UTF-8")
    app = AgtApp(str(tmp_path / "agt.sock"), glyphs_setting="auto")
    assert app._launch_notices, "the user must be told the set fell back"
    assert "ASCII" in app._launch_notices[0]
