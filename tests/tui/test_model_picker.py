"""``/model``'s picker rows as pure data (CMD-06).

The expected strings come from
``claude-code-parity/docs/cc-parity/captures/tui/24-model-picker.txt`` and from
``requirements.md`` REND-23 (``◉ <Level> effort ←/→ to adjust``). Every case is
tested at a width, and the missing-facts cases assert an *absence*, because
inventing a price or a context window is the failure mode this file exists to
catch.
"""

from __future__ import annotations

from rich.cells import cell_len

from agt.tui.model_picker import (
    FOOTER,
    PICKER_SUBTITLE,
    PICKER_TITLE,
    apply_choice,
    catalogue_rows,
    context_label,
    detail_of,
    effort_bar,
    effort_index,
    model_picker_rows,
    price_label,
    switch_warning,
)
from agt.tui.theme import ASCII_GLYPHS, current_theme, load_theme, use_theme

STATE = {
    "models": [
        {
            "name": "gpt-6-luna",
            "provider": "localhost:4000",
            "source": "config",
            "context_window": 200_000,
            "input_price": 4.0,
            "output_price": 20.0,
        },
        {"name": "opus-lite", "provider": "localhost:4000", "source": "available"},
        {"name": "haiku-mini", "provider": "localhost:4000", "source": "agent"},
    ],
    "current": {"model": "gpt-6-luna", "effort": "xhigh", "source": {"model": "session"}},
    "levels": ["low", "medium", "high", "xhigh", "max"],
    "auto": "auto",
    "conversation": {"items": 3, "input_tokens": 12_400, "cached_tokens": 8_000, "model": "gpt-6-luna"},
}


def _plain(rows) -> list[str]:
    return [row.plain for row in rows]


# ── facts the daemon knows vs does not ──────────────────────────────────────
def test_prices_are_drawn_when_both_are_known():
    assert price_label(STATE["models"][0]) == "$4/$20 per Mtok"


def test_prices_are_omitted_unless_both_sides_are_known():
    assert price_label({"input_price": 4.0}) == ""
    assert price_label({}) == ""


def test_context_window_is_drawn_when_known():
    assert context_label({"context_window": 200_000}) == "200k context"
    assert context_label({}) == ""


def test_details_keep_their_order_and_drop_the_unknowns():
    assert detail_of(STATE["models"][0]) == ["localhost:4000", "200k context", "$4/$20 per Mtok"]
    # A model the [model] block does not describe still names its provider.
    assert detail_of(STATE["models"][1]) == ["localhost:4000"]


def test_an_unknown_model_row_invents_nothing():
    row = catalogue_rows({"models": [{"name": "m"}], "current": {"model": "m"}})[0].plain
    assert "context" not in row and "$" not in row


# ── the catalogue ───────────────────────────────────────────────────────────
def test_every_model_gets_a_numbered_row():
    rows = _plain(catalogue_rows(STATE, cursor=2))
    assert len(rows) == 3
    assert rows[0].startswith("  1. gpt-6-luna")
    assert rows[1].startswith("  2. opus-lite")
    assert rows[2].startswith(f"{current_theme().glyphs.prompt} 3. haiku-mini")


def test_the_current_model_is_marked_and_the_others_are_not():
    rows = _plain(catalogue_rows(STATE))
    mark = current_theme().glyphs.ok
    assert f"gpt-6-luna {mark}" in rows[0]
    assert mark not in rows[1] and mark not in rows[2]


def test_the_mark_follows_the_session_choice_not_the_configured_default():
    state = {**STATE, "current": {"model": "opus-lite", "effort": "auto"}}
    rows = _plain(catalogue_rows(state))
    assert current_theme().glyphs.ok in rows[1]
    assert current_theme().glyphs.ok not in rows[0]


def test_the_cursor_row_carries_the_prompt_glyph():
    rows = _plain(catalogue_rows(STATE, cursor=1))
    prompt = current_theme().glyphs.prompt
    assert rows[1].startswith(f"{prompt} 2. opus-lite")
    assert not rows[0].startswith(prompt)


def test_rows_never_exceed_the_width():
    for width in (24, 40, 60, 100):
        for row in model_picker_rows(STATE, width=width):
            assert cell_len(row.plain) <= width, (width, row.plain)


# ── the effort bar ──────────────────────────────────────────────────────────
def test_effort_index_finds_the_level_and_reports_auto_as_unarmed():
    assert effort_index(STATE["levels"], "high") == 2
    # ``auto`` is not a slot on the bar: nothing is armed, and the bar says Auto.
    assert effort_index(STATE["levels"], "auto") is None
    assert effort_index(STATE["levels"], "") is None


def test_the_bar_reads_auto_when_the_session_follows_the_default():
    auto_state = {**STATE, "current": {"model": "gpt-6-luna", "effort": "auto"}}
    assert "Auto effort" in effort_bar(auto_state).plain


def test_the_effort_bar_names_the_applied_level_in_the_pickers_capitalisation():
    bar = effort_bar(STATE).plain
    assert "xHigh effort" in bar
    mark = current_theme().glyphs.effort_mark
    assert mark in bar
    assert "to adjust" in bar


def test_the_effort_bar_follows_the_armed_index():
    assert "Medium effort" in effort_bar(STATE, index=1).plain


# ── the panel ───────────────────────────────────────────────────────────────
def test_the_panel_opens_with_the_title_and_claude_codes_sentence():
    rows = _plain(model_picker_rows(STATE))
    assert PICKER_TITLE in rows[0]
    assert rows[1].strip() == PICKER_SUBTITLE


def test_the_footer_names_both_scopes_in_the_references_order():
    rows = _plain(model_picker_rows(STATE))
    assert FOOTER == "s to use this session only · Enter to save · Esc to cancel"
    footer = rows[-1]
    assert "s to use this session only" in footer
    assert "Enter to save" in footer
    assert "Esc to cancel" in footer


def test_the_cache_warning_is_drawn_only_when_there_is_a_conversation():
    with_history = _plain(model_picker_rows(STATE))
    assert any("re-read" in row for row in with_history)
    empty = {**STATE, "conversation": {"items": 0, "input_tokens": 0, "cached_tokens": 0}}
    assert switch_warning(empty) is None
    assert not any("re-read" in row for row in _plain(model_picker_rows(empty)))


def test_the_warning_uses_the_daemons_token_count():
    warning = switch_warning(STATE)
    assert warning is not None
    assert "12.4k tokens" in warning


def test_an_empty_catalogue_draws_no_model_rows_but_keeps_the_chrome():
    rows = _plain(model_picker_rows({"models": [], "current": {}, "levels": []}))
    assert PICKER_TITLE in "\n".join(rows)
    assert FOOTER.split(" · ")[0] in rows[-1]
    assert not any(row.strip().startswith("1.") for row in rows)


def test_the_ascii_theme_draws_no_wide_glyphs():
    original = current_theme()
    try:
        use_theme(load_theme("dark").with_glyphs(ASCII_GLYPHS))
        rows = _plain(model_picker_rows(STATE))
        text = "\n".join(rows)
        assert all(ord(char) < 128 for char in text), text
        assert "xHigh effort" in text
    finally:
        use_theme(original)


# ── the daemon calls ────────────────────────────────────────────────────────
class _Client:
    def __init__(self) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.answer: dict = {"current": {"model": "m2", "effort": "high"}, "changed": {"model": True}}

    async def request(self, kind: str, payload: dict) -> dict:
        self.requests.append((kind, payload))
        if kind == "model.get":
            return {**STATE, "session_id": payload.get("session_id")}
        return self.answer


async def test_load_state_asks_the_daemon_for_the_session():
    from agt.tui.model_picker import load_state

    client = _Client()
    state = await load_state(client, "ses_1")
    assert client.requests == [("model.get", {"session_id": "ses_1"})]
    assert state["current"]["model"] == "gpt-6-luna"


async def test_apply_choice_sends_the_scope_the_picker_chose():
    client = _Client()
    answer = await apply_choice(client, "ses_1", model="m2", effort="high", scope="session")
    assert client.requests[-1] == (
        "model.set",
        {"scope": "session", "session_id": "ses_1", "model": "m2", "effort": "high"},
    )
    assert answer["current"]["model"] == "m2"


async def test_apply_choice_omits_fields_the_caller_did_not_choose():
    client = _Client()
    await apply_choice(client, None, model="m2")
    assert client.requests[-1] == ("model.set", {"scope": "session", "model": "m2"})
