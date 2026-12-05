"""Completing a command shows what argument it wants (COMP-16).

Claude Code's slash menu hints the shape of the argument (`/model [name]`), so a
user who has just completed a command knows it is not finished. The hint lives
*after* the prompt, describes only what comes next, and disappears the moment the
prompt is no longer exactly one command name.
"""

from __future__ import annotations

import pytest

from agt.tui.commands import ACTIONS, ARGUMENT_HINTS, argument_hint


def test_an_argument_taking_command_has_a_hint() -> None:
    assert argument_hint("model") == "[name]"
    assert argument_hint("/model") == "[name]", "a leading slash is optional"


def test_an_alias_keeps_the_targets_hint() -> None:
    assert argument_hint("new") == argument_hint("clear")


def test_a_command_with_no_argument_has_no_hint() -> None:
    assert argument_hint("status") == ""
    assert argument_hint("exit") == ""


def test_a_hint_that_lies_is_worse_than_none() -> None:
    """Every hinted name is a real command — a stale table is a bug."""
    assert not [name for name in ARGUMENT_HINTS if name not in ACTIONS]


def test_an_unknown_command_has_no_hint() -> None:
    assert argument_hint("not-a-command") == ""


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("/model", "[name]"),
        ("/mod", ""),        # still filtering: no hint while the menu decides
        ("/model so", ""),   # already has an argument
        ("hi /model", ""),   # not a command line at all
        ("/", ""),
    ],
)
def test_the_prompt_state_decides_the_hint(typed: str, expected: str) -> None:
    """The rule the composer applies, expressed against the pure helper."""
    from agt.tui.components.composer import composer_argument_hint

    assert composer_argument_hint(typed) == expected
