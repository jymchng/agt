"""Claude Code's composer editing rules: paste hygiene, collapse, kill ring, stash.

Four behaviours that share one theme — the composer remembers things the draft
does not show:

* COMP-11 — invisible and bidi characters never survive a paste;
* COMP-09 — a large paste becomes one atomic token, expanded on submit;
* COMP-03 — every kill is on a ring, and ``Alt+Y`` walks it;
* COMP-07 — ``Ctrl+S`` stashes the draft and ``Ctrl+S`` restores it.

The pure rules are in ``agt.tui.composer_text``; these tests drive them through
the real composer widget so the key handling is covered too.
"""

from __future__ import annotations

import pytest

from agt.tui.components.composer import (
    KILL_HINT,
    PASTE_HINT,
    STASH_HINT,
    Composer,
)
from agt.tui.composer_text import (
    PASTE_CHAR_THRESHOLD,
    KillRing,
    PasteCache,
    Stash,
    StashedDraft,
    collapse_pasted,
    sanitize_pasted,
    stripped_note,
)
from agt.tui.statusline import StatusLine, StatusState

# ── COMP-11: paste hygiene ───────────────────────────────────────────────────


def test_zero_width_and_joiners_are_stripped():
    clean, removed = sanitize_pasted("a\u200bb\u200dc\ufeffd")
    assert clean == "abcd"
    assert removed == 3


def test_bidi_overrides_are_stripped():
    """A bidi override can make source code read backwards in a terminal."""
    clean, removed = sanitize_pasted("gi\u202etupmoc\u202c")
    assert clean == "gitupmoc"
    assert removed == 2


def test_tag_characters_are_stripped():
    """The tag block is the invisible-ASCII smuggling channel; it never survives."""
    clean, removed = sanitize_pasted("hi\U000e0041\U000e0042")
    assert clean == "hi"
    assert removed == 2


def test_ordinary_text_is_untouched():
    text = "def f(x):\n    return x + 1\n"
    assert sanitize_pasted(text) == (text, 0)


def test_the_notice_counts_what_was_removed():
    assert stripped_note(0) == ""
    assert stripped_note(1) == "removed 1 invisible character"
    assert stripped_note(3) == "removed 3 invisible characters"


# ── COMP-09: paste collapse ──────────────────────────────────────────────────


def test_a_large_paste_collapses_to_one_token():
    pasted = collapse_pasted("\n".join(f"line {n}" for n in range(30)), 1)
    assert pasted is not None
    assert pasted.token == "[Pasted text #1 +30 lines]"


def test_a_two_line_paste_is_inserted_verbatim():
    """Observed: a two-line paste did not collapse."""
    assert collapse_pasted("one\ntwo", 1) is None


def test_three_lines_still_do_not_collapse_but_four_do():
    """The threshold is *more than* three lines, not at them."""
    assert collapse_pasted("a\nb\nc", 1) is None
    assert collapse_pasted("a\nb\nc\nd", 1) is not None


def test_more_than_eight_hundred_characters_collapses():
    assert collapse_pasted("x" * PASTE_CHAR_THRESHOLD, 1) is None
    assert collapse_pasted("x" * (PASTE_CHAR_THRESHOLD + 1), 1) is not None


def test_the_token_says_one_line_in_the_singular():
    pasted = collapse_pasted("x" * 900, 2)
    assert pasted.token == "[Pasted text #2 +1 line]"


def test_a_collapsed_paste_expands_back_to_the_original_text():
    cache = PasteCache()
    body = "\n".join(f"line {n}" for n in range(30))
    token = cache.add(collapse_pasted(body, cache.next_number()))
    assert cache.expand_all(f"explain {token} please") == f"explain {body} please"


def test_numbers_are_not_reused():
    cache = PasteCache()
    first = cache.add(collapse_pasted("a\nb\nc\nd", cache.next_number()))
    cache.expand(first)
    second = cache.add(collapse_pasted("e\nf\ng\nh", cache.next_number()))
    assert "[Pasted text #1" in first
    assert "[Pasted text #2" in second


def test_a_trailing_newline_is_restored_on_expansion():
    cache = PasteCache()
    token = cache.add(collapse_pasted("a\nb\nc\nd\n", cache.next_number()))
    assert cache.expand_all(token).endswith("\n")


# ── COMP-03: the kill ring ───────────────────────────────────────────────────


def test_yank_returns_the_newest_kill():
    ring = KillRing()
    ring.push("old")
    ring.push("new")
    assert ring.yank() == "new"


def test_yank_pop_walks_back_through_older_kills():
    ring = KillRing()
    for item in ("one", "two", "three"):
        ring.push(item)
    assert ring.yank() == "three"
    assert ring.yank_pop() == "two"
    assert ring.yank_pop() == "one"


def test_yank_pop_without_a_yank_returns_nothing():
    """``Alt+Y`` after an unrelated edit is not a yank-pop."""
    ring = KillRing()
    ring.push("something")
    assert ring.yank_pop() == ""


def test_a_repeated_kill_of_the_same_text_is_one_entry():
    ring = KillRing()
    ring.push("same")
    ring.push("same")
    assert ring.kills == ["same"]


def test_the_ring_is_bounded():
    ring = KillRing(capacity=3)
    for n in range(5):
        ring.push(f"k{n}")
    assert ring.kills == ["k2", "k3", "k4"]


# ── COMP-07: the stash ───────────────────────────────────────────────────────


def test_the_stash_holds_one_draft():
    stash = Stash()
    assert not stash.filled
    stash.put(StashedDraft(text="draft", cursor=(0, 5)))
    assert stash.filled
    assert stash.take().text == "draft"
    assert not stash.filled


# ── the widget: keys end to end ──────────────────────────────────────────────


@pytest.fixture()
async def composer_app():
    """A minimal app with one composer, so keys can be pressed for real."""
    from textual.app import App, ComposeResult

    class _App(App):
        def __init__(self) -> None:
            super().__init__()
            self.toasts: list[str] = []
            #: What the composer submitted, exactly as the page would receive it.
            self.submitted: list[str] = []

        def compose(self) -> ComposeResult:
            yield Composer(id="composer")

        def show_toast(self, text: str, *, seconds=None) -> None:
            _ = seconds
            self.toasts.append(text)

        def clear_toast(self) -> None:
            return

        def on_composer_submitted(self, event: Composer.Submitted) -> None:
            self.submitted.append(event.text)

    app = _App()
    async with app.run_test(size=(100, 30)) as pilot:
        yield app, pilot


async def test_ctrl_u_kills_to_the_start_and_shows_the_hint(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    composer._area.text = "hello world"
    composer._area.move_cursor((0, 5))
    await pilot.pause()
    await pilot.press("ctrl+u")
    await pilot.pause()
    assert composer.text == " world"
    assert KILL_HINT in app.toasts
    assert composer.kill_ring.kills == ["hello"]


async def test_ctrl_y_yanks_the_kill_back(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    composer._area.text = "hello world"
    composer._area.move_cursor((0, 5))
    await pilot.pause()
    await pilot.press("ctrl+u")
    await pilot.pause()
    await pilot.press("ctrl+y")
    await pilot.pause()
    assert composer.text == "hello world"


async def test_ctrl_k_kills_to_the_end_of_the_line(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    composer._area.text = "keep this"
    composer._area.move_cursor((0, 4))
    await pilot.pause()
    await pilot.press("ctrl+k")
    await pilot.pause()
    assert composer.text == "keep"
    assert composer.kill_ring.kills == [" this"]


async def test_ctrl_w_kills_the_previous_word(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    composer._area.text = "one two three"
    composer._area.move_cursor((0, len("one two three")))
    await pilot.pause()
    await pilot.press("ctrl+w")
    await pilot.pause()
    assert composer.text == "one two "
    assert composer.kill_ring.kills == ["three"]


async def test_ctrl_s_stashes_and_restores_the_draft(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    composer._area.text = "half-written prompt"
    await pilot.pause()
    await pilot.press("ctrl+s")
    await pilot.pause()
    assert composer.text == ""
    assert STASH_HINT in app.toasts
    assert composer.stash.filled
    await pilot.press("ctrl+s")
    await pilot.pause()
    assert composer.text == "half-written prompt"
    assert not composer.stash.filled


async def test_a_small_paste_is_inserted_verbatim(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    composer.paste("one\ntwo")
    await pilot.pause()
    assert composer.text == "one\ntwo"
    assert composer.pastes.entries == {}


async def test_a_large_paste_becomes_a_token_with_the_hint(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    body = "\n".join(f"line {n}" for n in range(30))
    composer.paste(body)
    await pilot.pause()
    assert composer.text.strip() == "[Pasted text #1 +30 lines]"
    assert PASTE_HINT in app.toasts
    assert len(composer.pastes) == 1


async def test_pasting_the_same_text_again_expands_the_token(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    body = "\n".join(f"line {n}" for n in range(30))
    composer.paste(body)
    await pilot.pause()
    composer.paste(body)
    await pilot.pause()
    assert "line 29" in composer.text
    assert "[Pasted text" not in composer.text
    assert len(composer.pastes) == 0


async def test_submitting_sends_the_pasted_text_not_the_token(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    body = "\n".join(f"line {n}" for n in range(30))
    composer.paste(body)
    await pilot.pause()
    composer.submit()
    await pilot.pause()
    assert app.submitted, "the composer posted nothing"
    assert "line 29" in app.submitted[0]
    assert "[Pasted text" not in app.submitted[0]


async def test_an_invisible_character_paste_is_noticed(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    composer.paste("safe\u200btext")
    await pilot.pause()
    assert composer.text == "safetext"
    assert any("invisible" in toast for toast in app.toasts)


# ── COMP-01 / TERM-19: the newline keys ──────────────────────────────────────


async def test_enter_submits(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    await pilot.press("h", "i")
    await pilot.press("enter")
    await pilot.pause()
    assert app.submitted == ["hi"]
    assert composer.text == ""


@pytest.mark.parametrize("key", ["ctrl+j", "alt+enter"])
async def test_the_newline_keys_insert_a_break_instead_of_submitting(composer_app, key):
    """Claude Code: Ctrl+J and Alt+Enter are newlines, not submits."""
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    await pilot.press("h", "i")
    await pilot.press(key)
    await pilot.press("y", "o")
    await pilot.pause()
    assert app.submitted == [], "a newline key must not submit the prompt"
    assert composer.text == "hi\nyo"


async def test_a_trailing_backslash_turns_enter_into_a_newline(composer_app):
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    await pilot.press("h", "i", "backslash")
    await pilot.press("enter")
    await pilot.press("y", "o")
    await pilot.pause()
    assert app.submitted == []
    # The backslash is editor punctuation, not part of the prompt.
    assert composer.text == "hi\nyo"


async def test_an_escaped_backslash_still_submits(composer_app):
    """`\\\\`+Enter is a literal backslash followed by a submit."""
    app, pilot = composer_app
    composer = app.query_one("#composer", Composer)
    composer.focus_input()
    await pilot.press("h", "i", "backslash", "backslash")
    await pilot.press("enter")
    await pilot.pause()
    assert app.submitted == ["hi" + "\\" * 2]


def test_the_continuation_helper_is_silent_when_the_widget_is_not_mounted():
    composer = Composer()
    assert composer.take_continuation_backslash() is False


# ── the footer carries the toast on the right ────────────────────────────────


def test_a_toast_goes_on_the_right_side_of_the_footer():
    line = StatusLine(StatusState(mode="default", toast="draft stashed"))
    row = line.render(120)
    right = row.plain.index("draft stashed")
    assert right > 60, "the toast belongs at the right edge, not beside the pill"


def test_a_toast_replaces_the_status_fields():
    """A toast is news; the model name is wallpaper while it is up."""
    line = StatusLine(StatusState(mode="default", model="gpt-6-luna", toast=KILL_HINT))
    row = line.render(120)
    assert KILL_HINT in row.plain
    assert "gpt-6-luna" not in row.plain


def test_no_toast_leaves_the_status_fields_alone():
    line = StatusLine(StatusState(mode="default", model="gpt-6-luna"))
    assert "gpt-6-luna" in line.render(120).plain
