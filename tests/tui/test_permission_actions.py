"""PERM-01..09: the prompt decides, and the decision reaches the daemon.

Two halves:

* :mod:`agt.tui.permission_actions` — the pure decision model. Which option is
  which, what ``Tab`` may amend, what a digit does, and what a decision carries
  (a grant rule, a mode change, an amend comment). These are ordinary unit
  tests.
* :class:`agt.tui.permission_prompt_widget.PermissionPrompt` and the session
  page's wiring — the prompt takes the composer's place, a keystroke resolves a
  parked request, and the transcript is untouched while it is up. These use
  Textual's ``run_test``.

The wording is Claude Code's, from
``claude-code-parity/docs/cc-parity/captures/``: ``tui/15-permission-bash-manual``
(the shell prompt), ``tui/13-permission-edit-diff`` (the edit prompt),
``tui/19-deny-with-comment`` (the amend row) and ``tui/33-subagent-permission-prompt``
(the child attribution).
"""

from __future__ import annotations

import pytest

from agt.tui.permission_actions import (
    MAX_OPTIONS,
    amend_target,
    decision_for,
    grant_pattern,
    move_focus,
    prompt_actions,
)
from agt.tui.permission_prompt import prompt_options

BASH = {
    "id": "perm_1",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "shell",
    "operation": "Bash",
    "args": {"command": "make test", "description": "Run project tests"},
    "reason": "Bash requested by main",
}

EDIT = {
    "id": "perm_2",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "file_write",
    "operation": "Edit",
    "args": {"file_path": "calc.py", "diff": "@@ -1 +1 @@\n-a\n+b\n"},
    "reason": "Edit requested by main",
}

CREATE = {
    "id": "perm_3",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "file_write",
    "operation": "Write",
    "args": {"file_path": "scratch.txt", "content": "hi\n"},
}

TOOL = {
    "id": "perm_4",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "tool",
    "operation": "Task",
    "args": {"description": "Launch a new agent"},
}


# ── the labels and the actions agree ─────────────────────────────────────────


@pytest.mark.parametrize("subject", [BASH, EDIT, CREATE, TOOL], ids=["bash", "edit", "create", "tool"])
def test_actions_line_up_with_the_drawn_labels(subject):
    """Every drawn option is exactly one carried-out action, in order."""
    actions = prompt_actions(subject)
    labels = prompt_options(subject)
    assert [action.label for action in actions] == labels


def test_option_count_is_small_enough_for_the_digits():
    assert len(prompt_actions(BASH)) <= MAX_OPTIONS


# ── what each option does ────────────────────────────────────────────────────


def test_a_shell_prompt_offers_a_remembered_rule():
    """``2. Yes, and don't ask again for: make test *`` records a grant."""
    actions = prompt_actions(BASH)
    assert [action.approve for action in actions] == [True, True, False]
    assert actions[0].grant is None
    assert actions[1].grant == "make test *"
    assert actions[2].grant is None


def test_an_edit_prompt_switches_mode_instead_of_remembering_a_file():
    """Claude Code does not remember per-file edits; the second option is a mode."""
    actions = prompt_actions(EDIT)
    assert actions[1].mode == "acceptEdits"
    assert actions[1].grant is None
    assert "shift+tab" in actions[1].label


def test_a_create_prompt_also_switches_mode():
    actions = prompt_actions(CREATE)
    assert actions[1].mode == "acceptEdits"


def test_a_generic_tool_prompt_is_yes_or_no():
    actions = prompt_actions(TOOL)
    assert [action.approve for action in actions] == [True, False]
    assert all(action.grant is None and action.mode is None for action in actions)


def test_no_option_offers_auto_mode():
    """agt has no classifier, so the capture's ``switch to auto mode`` is absent."""
    for subject in (BASH, EDIT, CREATE, TOOL):
        assert not any("auto mode" in action.label for action in prompt_actions(subject))


# ── the remembered rule ──────────────────────────────────────────────────────


def test_grant_pattern_wildcards_the_command():
    assert grant_pattern(BASH) == "make test *"


def test_grant_pattern_is_one_line():
    """A multi-line script is not a rule anyone can read back."""
    subject = {**BASH, "args": {"command": "make test\nrm -rf /\n"}}
    assert grant_pattern(subject) == "make test *"


def test_grant_pattern_is_empty_without_a_command():
    assert grant_pattern({**BASH, "args": {}}) == ""
    assert grant_pattern({**BASH, "args": {"command": "   "}}) == ""


def test_grant_pattern_is_sanitised():
    subject = {**BASH, "args": {"command": "echo \x1b]0;pwned\x07 hi"}}
    pattern = grant_pattern(subject)
    assert "\x1b" not in pattern
    assert "\x07" not in pattern


# ── focus and amend ──────────────────────────────────────────────────────────


def test_focus_wraps_both_ways():
    assert move_focus(0, -1, 3) == 2
    assert move_focus(2, 1, 3) == 0
    assert move_focus(1, 1, 3) == 2
    assert move_focus(0, 1, 0) == 0


def test_tab_amends_only_a_rejection():
    actions = prompt_actions(BASH)
    assert amend_target(actions, 0) is None
    assert amend_target(actions, 1) is None
    assert amend_target(actions, 2) == 2


def test_a_generic_no_is_amendable():
    actions = prompt_actions(TOOL)
    assert amend_target(actions, 1) == 1


# ── the decision ─────────────────────────────────────────────────────────────


def test_a_plain_yes_sends_nothing_else():
    actions = prompt_actions(BASH)
    decision = decision_for(BASH, actions, 0)
    assert decision.request_id == "perm_1"
    assert decision.approve is True
    assert decision.note is None and decision.grant is None and decision.mode is None


def test_a_grant_decision_carries_the_rule_and_its_category():
    decision = decision_for(BASH, prompt_actions(BASH), 1)
    assert decision.approve is True
    assert decision.grant == "make test *"
    assert decision.category == "shell"


def test_a_mode_decision_carries_the_mode():
    decision = decision_for(EDIT, prompt_actions(EDIT), 1)
    assert decision.approve is True
    assert decision.mode == "acceptEdits"
    assert decision.grant is None


def test_a_rejection_carries_the_amended_comment():
    """``No, keep the file, just say ok`` — the comment is the decision's note."""
    decision = decision_for(BASH, prompt_actions(BASH), 2, note="keep the file, just say ok")
    assert decision.approve is False
    assert decision.note == "keep the file, just say ok"


def test_a_yes_never_carries_a_note():
    """A comment attached to a yes is a comment nobody reads."""
    decision = decision_for(BASH, prompt_actions(BASH), 0, note="please")
    assert decision.note is None


def test_an_empty_comment_is_no_note():
    decision = decision_for(BASH, prompt_actions(BASH), 2, note="   \n  ")
    assert decision.note is None


def test_the_comment_is_one_line_and_sanitised():
    decision = decision_for(BASH, prompt_actions(BASH), 2, note="  keep\tit \x1b[31mred\x07  ")
    # Colour escapes are removed outright; a lone control character is shown
    # as caret notation, because deleting it would silently change the text.
    assert decision.note == "keep it red^G"


def test_an_out_of_range_index_rejects():
    decision = decision_for(BASH, prompt_actions(BASH), 99)
    assert decision.approve is False


def test_an_empty_action_list_still_decides():
    decision = decision_for(BASH, [], 0)
    assert decision.approve is False
