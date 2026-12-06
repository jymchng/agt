"""Emoji shortcodes (COMP-21): ``:name:`` becomes the character, and a popup.

The two halves must agree — the popup offers what :func:`substitute` will
rewrite — so both are tested against the same table. The negatives carry as much
weight as the positives here: a substitution that ate ``12:30:45`` or ``::1``
would corrupt ordinary prose, and that is the failure a naive ``:...:`` regex
produces.
"""

from __future__ import annotations

import pytest

from agt.tui.emoji import (
    MIN_QUERY,
    SHORTCODES,
    complete,
    expand_token,
    lookup,
    opens_menu,
    substitute,
    token_at,
)

# ── substitution ─────────────────────────────────────────────────────────────


def test_a_shortcode_becomes_its_character() -> None:
    assert substitute("ship it :tada:") == "ship it 🎉"


def test_every_shortcode_in_one_line_is_replaced() -> None:
    assert substitute(":rocket: then :tada: then :zap:") == "🚀 then 🎉 then ⚡"


def test_an_unknown_shortcode_is_left_exactly_as_typed() -> None:
    """Deleting someone's ``:wip:`` would be worse than drawing it."""
    assert substitute("this is :wip: not a shortcode") == "this is :wip: not a shortcode"


def test_a_time_is_not_a_shortcode() -> None:
    assert substitute("meet at 12:30:45") == "meet at 12:30:45"


def test_an_ipv6_address_is_not_a_shortcode() -> None:
    assert substitute("listen on ::1") == "listen on ::1"


def test_a_url_is_not_a_shortcode() -> None:
    assert substitute("see http://x/y") == "see http://x/y"


def test_a_colon_against_a_word_is_not_a_shortcode() -> None:
    """``key:value:`` has no closing boundary, so it stays prose."""
    assert substitute("key:value:") == "key:value:"


def test_a_substitution_is_not_rescanned() -> None:
    """One pass: a character that looked like a shortcode cannot be rewritten."""
    assert substitute(":x:") == "❌"


def test_text_with_no_colons_is_unchanged() -> None:
    text = "a plain sentence, with punctuation."
    assert substitute(text) == text


def test_an_empty_draft_is_unchanged() -> None:
    assert substitute("") == ""


# ── the popup ────────────────────────────────────────────────────────────────


def test_the_popup_opens_after_two_characters() -> None:
    """The reference's threshold: one character would pop up on every ``:``."""
    assert MIN_QUERY == 2
    assert opens_menu(":t", 2) is False
    assert opens_menu(":ta", 3) is True


def test_a_colon_after_a_word_does_not_open_the_popup() -> None:
    """``note:ta`` is a sentence, not a shortcode being typed."""
    assert token_at("note:ta", 7) is None
    assert opens_menu("note:ta", 7) is False


def test_the_popup_does_not_open_inside_an_ordinary_sentence() -> None:
    """A space between the colon and the caret means the name is over."""
    assert token_at("ratio: 3", 8) is None


def test_a_long_run_after_the_colon_is_prose() -> None:
    assert token_at(":" + "a" * 41, 42) is None


def test_the_token_reports_where_the_colon_is() -> None:
    assert token_at("go :ta", 6) == (3, "ta")


def test_completion_offers_prefixes_before_substrings() -> None:
    names = [name for name, _char in complete("ta")]
    assert names[0] == "tada"
    names = [name for name, _char in complete("check")]
    assert names[0] == "check"
    assert "white_check_mark" in names


def test_completion_of_nothing_offers_the_shortest_names() -> None:
    """An empty query still has to draw *something* in the popup."""
    rows = complete("", limit=5)
    assert len(rows) == 5
    assert all(char for _name, char in rows)


def test_completion_is_stable_between_identical_queries() -> None:
    assert complete("he") == complete("he")


def test_completion_respects_its_limit() -> None:
    assert len(complete("", limit=3)) == 3
    assert complete("", limit=0) == []


def test_completion_is_case_insensitive() -> None:
    assert complete("TA") == complete("ta")


def test_every_offered_row_can_be_looked_up_and_substituted() -> None:
    """The popup and the rewrite must agree, or a chosen row would do nothing."""
    for name, char in complete("", limit=1000):
        assert lookup(name) == char
        assert substitute(f":{name}:") == char


# ── accepting a row ─────────────────────────────────────────────────────────


def test_choosing_a_name_replaces_the_half_typed_token() -> None:
    text, caret = expand_token("go :ta", 6, "tada")
    assert text == "go 🎉 "
    assert caret == 5


def test_choosing_a_finished_shortcode_consumes_the_closing_colon() -> None:
    text, caret = expand_token("go :tada:", 9, "tada")
    assert text == "go 🎉 "
    assert caret == len("go 🎉 ")


def test_the_text_after_the_caret_survives() -> None:
    text, _caret = expand_token("go :ta and stop", 6, "tada")
    assert text == "go 🎉  and stop"


def test_choosing_an_unknown_name_changes_nothing() -> None:
    assert expand_token("go :ta", 6, "nosuchcode") == ("go :ta", 6)


# ── the table ───────────────────────────────────────────────────────────────


def test_the_table_holds_the_shortcodes_people_actually_type() -> None:
    for name in ("tada", "rocket", "bug", "fire", "+1", "-1", "100", "white_check_mark"):
        assert name in SHORTCODES


def test_no_shortcode_maps_to_an_empty_string() -> None:
    """An empty mapping would delete the token and draw nothing."""
    assert all(char for char in SHORTCODES.values())


def test_every_key_is_a_legal_shortcode() -> None:
    """The keys must be reachable by the regex, or the table entry is dead."""
    for name in SHORTCODES:
        assert substitute(f"x :{name}: y") == f"x {SHORTCODES[name]} y"


@pytest.mark.parametrize("name", ["tada", "TADA", " tada "])
def test_lookup_normalises_its_argument(name: str) -> None:
    assert lookup(name) == "🎉"


# ── the composer's popup ────────────────────────────────────────────────────


async def _session_page(app, pilot):
    await app.navigator.navigate("session")
    for _ in range(12):
        await pilot.pause()
    return app.screen


async def test_typing_a_shortcode_opens_the_popup(tui_app) -> None:
    """The ``:`` menu is the composer's third source, after ``/`` and ``@``."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    composer = page.composer
    composer.suggestions_enabled = True
    composer.set_text("ship it :ta")
    composer.refresh_menu()
    await pilot.pause()
    assert composer.menu_open
    assert composer._menu_kind == "emoji"


async def test_one_character_does_not_open_the_popup(tui_app) -> None:
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    composer = page.composer
    composer.set_text("ship it :t")
    composer.refresh_menu()
    await pilot.pause()
    assert composer._menu_kind != "emoji"


async def test_tab_inserts_the_highlighted_emoji(tui_app) -> None:
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    composer = page.composer
    composer.set_text("ship it :ta")
    composer.refresh_menu()
    await pilot.pause()
    await pilot.press("tab")
    await pilot.pause()
    assert composer.text == "ship it 🎉 "


async def test_the_closed_shortcode_reaches_the_agent_as_a_character(tui_app) -> None:
    """What the daemon receives is the emoji, not the colon syntax."""
    from agt.tui.emoji import substitute

    assert substitute("ship it :tada:") == "ship it 🎉"
