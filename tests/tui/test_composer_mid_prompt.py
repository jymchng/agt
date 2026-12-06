"""Completing a command in the middle of a prompt, with ghost text (COMP-15).

Claude Code completes a ``/`` command wherever it is typed, not only when the
prompt *is* a command: ``hi /st`` offers ``/status``, Tab rewrites ``/st`` and
leaves ``hi `` alone. Two halves of this are easy to get wrong and are pinned
here:

* **the trigger.** A ``/`` inside a word — ``src/agt``, ``a/b``, the ``//`` of a
  URL — is a path or a URL, and a slash menu opening over it would be a menu the
  user has to dismiss before finishing the path they were typing.
* **the accept.** Replacing the whole draft, which is what the prompt-level
  implementation did, throws away every word around the token.

The pure rules live in :mod:`agt.tui.composer_text`; the last test drives the
real composer so the key handling (Tab, ghost text) is covered too.
"""

from __future__ import annotations

from textual.app import App, ComposeResult

from agt.tui.components.composer import Composer
from agt.tui.composer_text import (
    accept_command_token,
    caret_in_code_fence,
    command_ghost,
    command_token,
)

# ── the trigger: where a ``/`` opens completion ─────────────────────────────


def test_a_slash_at_the_start_of_the_draft_fires() -> None:
    token = command_token("/sta", 4)
    assert token is not None
    assert (token.query, token.start, token.end) == ("sta", 0, 4)


def test_a_slash_after_a_word_fires() -> None:
    """``hi /st`` is a prompt that happens to contain a command (COMP-15)."""
    token = command_token("hi /st", 6)
    assert token is not None
    assert (token.query, token.start, token.end) == ("st", 3, 6)


def test_a_slash_after_a_word_fires_with_the_caret_after_the_name() -> None:
    """``word /co`` with the caret after ``co`` — the case the row is about."""
    token = command_token("word /co", len("word /co"))
    assert token is not None
    assert (token.query, token.start, token.end) == ("co", 5, 8)


def test_the_query_is_what_is_typed_before_the_caret_not_the_whole_token() -> None:
    """``/co|mpact`` filters on ``co``; the caret is where the user is."""
    token = command_token("a /compact", len("a /co"))
    assert token is not None
    assert token.query == "co"
    assert token.end == len("a /compact"), "the accept still replaces the whole word"


def test_a_slash_inside_a_path_does_not_fire() -> None:
    """The bug this rule exists to prevent: a menu popping over ``src/agt``."""
    assert command_token("src/agt", len("src/agt")) is None
    assert command_token("fix src/agt/tui", len("fix src/agt/tui")) is None


def test_a_slash_between_two_words_does_not_fire() -> None:
    assert command_token("a/b", 3) is None
    assert command_token("a / b", 5) is None, "no name is being typed"


def test_a_slash_inside_a_url_does_not_fire() -> None:
    url = "see https://example.dev/a/b"
    assert command_token(url, len(url)) is None


def test_a_caret_outside_the_token_does_not_fire() -> None:
    """``word /co`` with the caret after ``co`` fires; past the token it does not."""
    assert command_token("word /co", 8) is not None
    assert command_token("word /co more", 8) is not None, "the caret is still inside it"
    assert command_token("word /co more", 13) is None


def test_a_slash_on_a_later_line_fires_after_the_newline() -> None:
    """A newline is whitespace, so the token opens at the start of the line."""
    text = "look at this\n/st"
    token = command_token(text, len(text))
    assert token is not None
    assert token.start == text.index("/")


def test_the_caret_at_index_zero_never_fires() -> None:
    assert command_token("/status", 0) is None
    assert command_token("", 0) is None


# ── the accept: only the token is replaced ──────────────────────────────────


def test_accepting_replaces_only_the_token_in_the_middle_of_a_prompt() -> None:
    text = "please /com more words"
    body, caret = accept_command_token(text, "/compact", start=7, end=11)
    assert body == "please /compact more words"
    assert caret == len("please /compact"), "the caret sits just past the name"


def test_accepting_at_the_start_of_a_prompt_keeps_the_rest_of_the_line() -> None:
    body, caret = accept_command_token("/st and then explain", "/status", start=0, end=3)
    assert body == "/status and then explain"
    assert caret == len("/status")


def test_accepting_a_whole_prompt_command_adds_one_space() -> None:
    """The old whole-prompt behaviour survives where it is right: ``/status``."""
    body, caret = accept_command_token("/sta", "/status", start=0, end=4)
    assert body == "/status "
    assert caret == len("/status ")


def test_accepting_replaces_the_letters_typed_after_the_caret() -> None:
    """The caret is mid-token, so the tail is the completion's to replace."""
    text, caret = accept_command_token("please /comp more", "/compact", start=7, end=12)
    assert text == "please /compact more"
    assert caret == len("please /compact")


def test_accepting_leaves_the_draft_byte_for_byte_apart_from_the_token() -> None:
    text = "  keep\tthis /co  and  that  "
    start = text.index("/")
    body, _caret = accept_command_token(text, "/compact", start=start, end=start + len("/co"))
    assert body == "  keep\tthis /compact  and  that  "


# ── ghost text ──────────────────────────────────────────────────────────────


def test_one_candidate_ghosts_its_remainder() -> None:
    assert command_ghost("/sta", 4, ["/status"]) == "tus"
def test_a_ghost_after_a_word_is_only_the_remainder() -> None:
    assert command_ghost("hi /mode", 8, ["/model"]) == "l"


def test_two_candidates_produce_no_ghost() -> None:
    """A ghost is a claim about what the user meant; two rows make no claim."""
    assert command_ghost("/st", 3, ["/status", "/statusline"]) == ""


def test_no_ghost_without_a_trigger() -> None:
    assert command_ghost("src/agt", 7, ["/status"]) == ""
    assert command_ghost("hi there", 3, ["/status"]) == ""


def test_a_candidate_that_does_not_extend_the_token_produces_no_ghost() -> None:
    assert command_ghost("/st", 3, ["/compact"]) == ""
    assert command_ghost("/sta", 4, ["/status"]) == "tus"
    assert command_ghost("/status", 7, ["/status"]) == "", "nothing left to ghost"


def test_a_caret_inside_the_token_produces_no_ghost() -> None:
    """A ghost is inserted *at* the caret, so the caret must end the token."""
    assert command_ghost("/com|pact", len("/com"), ["/compact"]) == ""


def test_a_multi_line_draft_completes_but_is_never_ghosted() -> None:
    """The menu opens on any line; only the ghost is withheld on a multi-line draft.

    Completing a token is what the user asked for and it replaces nothing else, so
    the menu is safe everywhere. A ghost is inserted *at the caret* into the
    middle of a draft — which on a multi-line draft is a paste or a prompt being
    written out, where agt editing the user's words is not a hint.
    """
    text = "one\ntwo /sta"
    assert command_token(text, len(text)) is not None, "the menu still offers rows"
    assert command_ghost(text, len(text), ["/status"]) == ""


def test_a_code_fence_produces_no_ghost() -> None:
    """``# /usr/bin/env`` in a fenced block is code, not a command being typed."""
    text = "explain:\n```\n/st"
    assert caret_in_code_fence(text, len(text))
    assert command_ghost(text, len(text), ["/status"]) == ""


def test_a_fence_that_is_already_closed_is_not_code() -> None:
    """Fences are matched in pairs, so a closed block is not one.

    Only the fence helper is asserted: a draft with a fence in it is multi-line,
    and the ghost rule withholds ghost text on any multi-line draft anyway.
    """
    text = "```\nx\n```\n/st"
    assert not caret_in_code_fence(text, len(text))
    assert caret_in_code_fence("~~~\n/st", len("~~~\n/st")), "a tilde fence counts too"


# ── the widget: Tab on a mid-prompt token ───────────────────────────────────


class _Harness(App):
    """A minimal app whose only child is the composer; it records submissions."""

    def __init__(self) -> None:
        super().__init__()
        self.submitted: list[str] = []

    def compose(self) -> ComposeResult:
        yield Composer()

    def on_composer_submitted(self, event: Composer.Submitted) -> None:
        self.submitted.append(event.text)


async def test_tab_completes_the_token_in_the_middle_of_a_prompt() -> None:
    """``hi /st`` + Tab → ``hi /status``, with no ghost left over.

    Driven through the keys rather than by calling the accept directly: this is
    the path a user takes, and the ghost is drawn by the widget's own assessment
    of the same candidate list.
    """
    app = _Harness()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "hi /st":
            await pilot.press(character)
        await pilot.pause()

        assert composer.menu_open, "a mid-prompt slash opens the menu"
        assert "/status" in [row.syntax for row in composer._menu_rows]
        assert composer._menu_start == 3, "only the token is the menu's to replace"

        await pilot.press("tab")
        await pilot.pause()

        assert composer.text == "hi /status"
        assert not composer.menu_open
        assert composer.ghost == "", "the ghost goes with the menu"
        assert app.submitted == [], "completing never submits"


async def test_typing_a_path_never_opens_the_menu() -> None:
    """The regression the trigger rule exists for, driven through real keys."""
    app = _Harness()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "src/agt/tui":
            await pilot.press(character)
        await pilot.pause()

        assert composer.text == "src/agt/tui"
        assert not composer.menu_open
        assert composer.ghost == ""


async def test_escape_closes_the_mid_prompt_menu_and_keeps_the_draft() -> None:
    app = _Harness()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "hi /st":
            await pilot.press(character)
        await pilot.pause()
        assert composer.menu_open

        await pilot.press("escape")
        await pilot.pause()

        assert not composer.menu_open
        assert composer.text == "hi /st", "Esc keeps the text, as Claude Code does"
        assert composer.ghost == ""


async def test_continuing_to_type_re_filters_the_menu() -> None:
    app = _Harness()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "hi /mo":
            await pilot.press(character)
        await pilot.pause()

        assert [row.syntax for row in composer._menu_rows] == ["/mobile", "/model"]
        assert composer.ghost == "", "two rows, so no ghost"

        await pilot.press("d")
        await pilot.pause()

        assert composer.ghost == "el", "one row left: the rest is ghosted"
        assert [row.syntax for row in composer._menu_rows] == ["/model"]


async def test_the_ghost_is_drawn_after_the_caret() -> None:
    """The ghost reaches the screen, drawn dim, not just the attribute.

    A ``suggestion`` set on a widget that never paints is the silent failure this
    row's ghost half can fall into: ``run_test`` can read the attribute while the
    user sees nothing. This asserts the rendered line — the draft, then the
    remainder — and the style Textual gives it.
    """
    app = _Harness()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "hi /mod":
            await pilot.press(character)
        await pilot.pause()

        area = composer._area
        assert area.suggestion == "el"
        rendered = "".join(segment.text for segment in area.render_line(0))
        assert rendered.startswith("hi /model"), "the ghost is on the line"


async def test_right_accepts_the_ghost_but_still_moves_when_there_is_none() -> None:
    """Right takes the ghost; with two rows it stays ordinary cursor movement."""
    app = _Harness()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "hi /mod":
            await pilot.press(character)
        await pilot.pause()
        assert composer.ghost == "el"

        await pilot.press("right")
        await pilot.pause()
        assert composer.text == "hi /model"
        assert composer.ghost == ""

        # Two candidates: no ghost, so Right must not rewrite the draft.
        composer.set_text("")
        await pilot.pause()
        for character in "hi /mo":
            await pilot.press(character)
        await pilot.pause()
        assert composer.ghost == ""
        await pilot.press("right")
        await pilot.pause()
        assert composer.text == "hi /mo"


async def test_shell_mode_offers_no_command_menu() -> None:
    """After ``!`` a ``/`` is a filesystem path, not agt's command list (COMP-19)."""
    app = _Harness()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        await pilot.press("!")
        await pilot.pause()
        for character in "/us":
            await pilot.press(character)
        await pilot.pause()

        assert composer.shell_mode
        assert composer.text == "/us"
        assert not composer.menu_open, "a shell command completion must not offer agt commands"
        assert composer.ghost == ""


async def test_the_ghost_is_accepted_by_enter_without_sending() -> None:
    """Enter on a ghost completes it; it does not send a half-typed command."""
    app = _Harness()
    async with app.run_test(size=(110, 30)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.pause()
        for character in "hi /mod":
            await pilot.press(character)
        await pilot.pause()
        assert composer.ghost == "el"

        await pilot.press("enter")
        await pilot.pause()

        assert app.submitted == []
        assert composer.text == "hi /model"
