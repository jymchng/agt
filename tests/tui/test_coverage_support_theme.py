"""Coverage of the theme machinery's fallbacks (``agt.tui.theme``).

The theme is process-wide, so every test that switches it restores the one it
found: a leaked palette would restyle the rest of the run.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from rich.style import Style

from agt.tui import theme as theme_mod
from agt.tui.theme import (
    Theme,
    available_themes,
    contrast_ratio,
    current_theme,
    load_theme,
    on_theme_change,
    palette,
    rich_style,
    style,
    terminal_has_truecolor,
    use_theme,
)


@pytest.fixture()
def restore_theme():
    original = current_theme()
    yield
    use_theme(original)


def test_a_token_can_be_asked_for_as_a_background():
    assert load_theme("dark").palette.on("accent") == "on #7aa2f7"
    assert load_theme("no-color").palette.on("text") == "none"


def test_a_token_rich_cannot_parse_falls_back_to_a_concrete_colour(restore_theme):
    """A caller-supplied theme may hold a CSS variable; Rich cannot parse it."""
    dark = load_theme("dark")
    use_theme(Theme("custom", replace(dark.palette, accent="var(--accent)"), "monokai"))
    assert theme_mod._concrete("accent") == "default", "no fallback for accent: default"

    light = load_theme("light")
    use_theme(Theme("custom-light", replace(light.palette, muted="var(--muted)"), "friendly", light=True))
    assert theme_mod._concrete("muted") == "#5c6370", "the light fallback table is used"


def test_an_unknown_token_is_still_an_error(restore_theme):
    with pytest.raises(KeyError):
        theme_mod._concrete("no-such-token")


def test_strike_is_carried_as_an_attribute():
    struck = style("text", strike=True)
    assert struck.strike is True
    assert style("text") == Style.null()


def test_rich_style_is_the_markup_form_of_a_token(restore_theme):
    dark = load_theme("dark")
    use_theme(dark)
    assert rich_style("accent") == dark.palette.accent
    assert rich_style("muted", bold=True) == f"bold {dark.palette.muted}"


def test_a_broken_listener_does_not_stop_the_switch_or_the_other_listeners(restore_theme):
    seen: list[Theme] = []

    def broken(_theme: Theme) -> None:
        raise RuntimeError("a listener must never break a theme switch")

    unsubscribe_broken = on_theme_change(broken)
    unsubscribe_good = on_theme_change(seen.append)
    try:
        use_theme(load_theme("light"))
    finally:
        unsubscribe_broken()
        unsubscribe_good()
    assert [theme.name for theme in seen] == ["light"]


def test_unsubscribing_twice_is_safe():
    unsubscribe = on_theme_change(lambda _theme: None)
    unsubscribe()
    unsubscribe()  # the listener is already gone; this must not raise


def test_contrast_ratio_is_the_wcag_number_and_is_symmetric():
    assert contrast_ratio((0, 0, 0), (255, 255, 255)) == pytest.approx(21.0, abs=0.01)
    assert contrast_ratio((255, 255, 255), (0, 0, 0)) == pytest.approx(21.0, abs=0.01)
    mid = contrast_ratio((119, 119, 119), (255, 255, 255))
    assert 0 < mid < 21


def test_truecolor_detection_follows_the_environment():
    # With no TERM and no COLORTERM there is no positive evidence, so this
    # says no -- the implementation's answer, even though its docstring
    # claims "absent evidence, this says yes" (reported as a doc/behaviour
    # mismatch, not changed here).
    assert terminal_has_truecolor({}) is False
    assert terminal_has_truecolor({"NO_COLOR": "1"}) is False
    assert terminal_has_truecolor({"COLORTERM": "truecolor"}) is True
    assert terminal_has_truecolor({"COLORTERM": "24bit"}) is True
    assert terminal_has_truecolor({"TERM": "xterm-256color"}) is False
    assert terminal_has_truecolor({"TERM": "screen-direct"}) is True


def test_a_named_ansi_token_has_no_hex_value():
    ansi = load_theme("ansi")
    assert theme_mod._hex_or("accent", "#7aa2f7", theme=ansi) == "#7aa2f7"
    assert theme_mod._hex_or("accent", "#7aa2f7", theme=load_theme("no-color")) == "ansi_default"


def test_the_palette_helper_reads_the_active_theme(restore_theme):
    use_theme(load_theme("light"))
    assert palette() is load_theme("light").palette
    assert palette().accent == load_theme("light").palette.accent
    assert "dark" in available_themes()
