"""Prompt suggestions: the greyed example and the ghost continuation (COMP-24).

Claude Code offers two suggestions that look alike and accept differently, so
every test here states which one it is about:

* the **placeholder** at session start, which is not text and cannot be accepted;
* the **ghost** after a turn, which Tab or Right turns into the draft.

The negatives matter as much as the positives: a ghost over a ``/`` command, an
empty prompt or a prompt that already ends with the suggestion would make Tab a
no-op that reads as a broken key.
"""

from __future__ import annotations

import pytest

from agt.tui.prompt_suggestions import (
    EXAMPLES,
    GHOST_MAX,
    GHOST_STARTERS,
    SHELL_PLACEHOLDER,
    accept_ghost,
    example_placeholder,
    ghost_for,
    placeholder_for,
)

# ── the placeholder ──────────────────────────────────────────────────────────


def test_the_placeholder_quotes_an_example_like_the_reference() -> None:
    assert example_placeholder(0) == 'Ask anything… "Fix broken tests"'


def test_the_example_rotates_so_sessions_do_not_copy_each_other() -> None:
    seen = {example_placeholder(index) for index in range(len(EXAMPLES))}
    assert len(seen) == len(EXAMPLES)


def test_the_rotation_wraps_and_accepts_any_seed() -> None:
    """The seed is a session id's hash: any integer, including a negative one."""
    assert example_placeholder(0) == example_placeholder(len(EXAMPLES))
    # A negative seed is its magnitude: ``hash`` may return one, and the only
    # contract is that every seed picks a real example and picks it the same
    # way twice.
    assert example_placeholder(-1) == example_placeholder(1)
    assert all(example_placeholder(seed) in {example_placeholder(i) for i in range(len(EXAMPLES))}
               for seed in range(-10, 10))


def test_shell_mode_does_not_quote_a_prompt() -> None:
    """The next thing typed is a command, so an example message is the wrong hint."""
    assert placeholder_for(shell_mode=True) == SHELL_PLACEHOLDER
    assert "Ask anything" not in placeholder_for(shell_mode=True)


def test_turning_suggestions_off_keeps_the_action_and_drops_the_example() -> None:
    assert placeholder_for(enabled=False) == "Ask anything…"
    assert '"' not in placeholder_for(enabled=False)


def test_every_example_is_a_whole_prompt() -> None:
    """A fragment would read as nonsense when shown on its own."""
    for example in EXAMPLES:
        assert example.strip() == example
        assert example[:1].isupper()


# ── the ghost ────────────────────────────────────────────────────────────────


def test_a_ghost_continues_a_draft_after_a_turn() -> None:
    assert ghost_for("fix the parser", last_prompt="hi") == GHOST_STARTERS[0]


def test_there_is_no_ghost_without_a_previous_turn() -> None:
    """The placeholder is the only suggestion before the first answer."""
    assert ghost_for("fix the parser", last_prompt="") == ""


def test_there_is_no_ghost_for_an_empty_or_blank_draft() -> None:
    assert ghost_for("", last_prompt="hi") == ""
    assert ghost_for("   ", last_prompt="hi") == ""


@pytest.mark.parametrize("draft", ["/mod", "!ls", "@src/a.py"])
def test_there_is_no_ghost_over_a_menu(draft: str) -> None:
    """A command, a shell line and a mention have their own completion menus."""
    assert ghost_for(draft, last_prompt="hi") == ""


def test_a_ghost_is_not_offered_twice() -> None:
    """A draft that already ends with it: Tab must not be a silent no-op."""
    accepted = accept_ghost("fix it", GHOST_STARTERS[0])
    assert ghost_for(accepted, last_prompt="hi") != GHOST_STARTERS[0]
    assert ghost_for(accepted.strip(), last_prompt="hi") != GHOST_STARTERS[0]


def test_a_ghost_is_not_offered_when_suggestions_are_off() -> None:
    assert ghost_for("fix the parser", last_prompt="hi", enabled=False) == ""


def test_a_ghost_never_makes_the_prompt_absurdly_long() -> None:
    """A suggestion that fills the prompt is a command the user did not ask for."""
    draft = "x" * (GHOST_MAX - 5)
    ghost = ghost_for(draft, last_prompt="hi")
    assert ghost == ""


def test_accepting_only_ever_appends() -> None:
    """The user keeps every character they typed."""
    draft = "fix the parser"
    accepted = accept_ghost(draft, ghost_for(draft, last_prompt="hi"))
    assert accepted.startswith(draft)
    assert len(accepted) > len(draft)


def test_accepting_nothing_leaves_the_draft_alone() -> None:
    assert accept_ghost("draft", "") == "draft"
    assert accept_ghost("", "") == ""


def test_the_starter_ghosts_read_as_continuations() -> None:
    """Each one begins with a space and continues a sentence, not starts one."""
    for suggestion in GHOST_STARTERS:
        assert suggestion.startswith(" ")
        assert suggestion.strip() == suggestion[1:]


# ── the composer's own behaviour ─────────────────────────────────────────────


async def _session_page(app, pilot):
    """Land on a session page: the composer exists only there."""
    await app.navigator.navigate("session")
    for _ in range(12):
        await pilot.pause()
    return app.screen


async def test_tab_accepts_the_ghost_and_keeps_focus(tui_app) -> None:
    """The real key path: Tab adopts the suggestion and the caret stays put."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    composer = page.composer
    composer.last_prompt = "write a test"
    composer.set_text("fix the parser")
    composer.refresh_menu()
    await pilot.pause()
    ghost = composer.ghost
    assert ghost, "no ghost was offered after a previous turn"
    await pilot.press("tab")
    await pilot.pause()
    assert composer.text == f"fix the parser{ghost}"
    assert composer.has_focus or composer._area.has_focus
    # The caret is still in the prompt: typing appends, it does not go nowhere.
    await pilot.press("x")
    await pilot.pause()
    assert composer.text.endswith("x")


async def test_no_ghost_is_offered_before_a_turn(tui_app) -> None:
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    composer = page.composer
    composer.suggestions_enabled = True
    composer.set_text("fix the parser")
    composer.refresh_menu()
    await pilot.pause()
    assert composer.ghost == ""


async def test_typing_replaces_the_visible_placeholder(tui_app) -> None:
    """The example is only a hint; the first keystroke must become the draft."""
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    composer = page.composer
    composer.set_text("")
    composer.focus_input()
    placeholder = composer._area.placeholder
    assert placeholder

    await pilot.press("h", "i")
    await pilot.pause()

    assert composer.text == "hi"
    # TextArea must switch from its placeholder painter to the actual buffer.
    assert "hi" in composer._area._render_line(0).text
    assert placeholder not in composer._area._render_line(0).text


async def test_the_placeholder_is_the_example_when_suggestions_are_on(tui_app) -> None:
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    composer = page.composer
    composer.suggestions_enabled = True
    assert '"' in composer.placeholder()


async def test_the_placeholder_drops_the_example_when_suggestions_are_off(tui_app) -> None:
    app, pilot = tui_app
    page = await _session_page(app, pilot)
    composer = page.composer
    composer.suggestions_enabled = False
    assert composer.placeholder() == "Ask anything…"
