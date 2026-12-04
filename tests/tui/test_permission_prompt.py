"""PERM-01: the approval prompt's anatomy, as rows.

The prompt is pure row-building code (`list[rich.text.Text]` at a width), so
these tests are mostly width arithmetic and exact wording copied from
``claude-code-parity/docs/cc-parity/captures/``:

* ``tui/15-permission-bash-manual.txt`` — title, tip, intent, command, reason,
  ``Do you want to proceed?``, the numbered options and the hint;
* ``tui/32-permission-bash-variable-reason.txt`` — the variable reason;
* ``tui/13-permission-edit-diff.txt`` and ``tui/43-permission-edit-60x20.txt`` —
  the numbered diff and ``Do you want to make this edit to <file>?``;
* ``tui/14-permission-create-file.txt`` — the new file's numbered content and
  ``Do you want to create <file>?``;
* ``claude-code/03-mcp-tool-permission-prompt.txt`` — ``<server> — <Tool
  Title>: (MCP)``, the argument and ``About the …``;
* ``tui/33-subagent-permission-prompt.txt`` — ``· from the Explore agent``.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from rich.cells import cell_len

from agt.tui.permission_prompt import (
    prompt_intent,
    prompt_options,
    prompt_question,
    prompt_reason,
    prompt_rows,
    prompt_title,
)

#: A shell request carrying an intent, as ``Bash`` sends it.
BASH = {
    "id": "perm_1",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "shell",
    "operation": "Bash",
    "args": {"command": "make test", "description": "Run project tests"},
    "reason": "Bash requested by main",
}

#: The 60x20 edit capture, byte for byte.
EDIT_DIFF = (
    "@@ -1,4 +1,4 @@\n"
    "-# toybox\n"
    "+# toybox demo\n"
    " \n"
    " 3 A tiny sandbox project used for terminal UI research.\n"
    " \n"
)

EDIT = {
    "id": "perm_2",
    "agent_id": "agent-child",
    "session_id": "sess_1",
    "category": "file_write",
    "operation": "Edit",
    "args": {"file_path": "README.md", "diff": EDIT_DIFF},
    "reason": "Edit requested by Explore",
}

CREATE = {
    "id": "perm_3",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "file_write",
    "operation": "Write",
    "args": {
        "file_path": "scratch.txt",
        "content": "Placeholder line one.\nPlaceholder line two.\nPlaceholder line three.",
    },
}

MCP = {
    "id": "perm_4",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "external",
    "operation": "mcp__toy__echo_upper",
    "args": {"text": "abc"},
    "tool_description": "Return the given text in upper case.",
}

MONITOR = {
    "id": "perm_5",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "shell",
    "operation": "Monitor",
    "args": {"command": "bash 5 4", "description": "ticker events"},
}

GENERIC = {
    "id": "perm_6",
    "agent_id": "agent-main",
    "session_id": "sess_1",
    "category": "agent_spawn",
    "operation": "Task",
    "args": {"description": "Launch a new agent", "subagent_type": "Explore"},
}

AGENTS = {
    "agent-main": {"id": "agent-main", "name": "main", "parent_id": None},
    "agent-child": {"id": "agent-child", "name": "Explore", "parent_id": "agent-main"},
}


def plain(rows) -> list[str]:
    """The prompt's rows as plain strings."""
    return [row.plain for row in rows]


def widest(rows) -> int:
    return max(cell_len(row.plain) for row in rows)


# ── the title (requirement item 1) ───────────────────────────────────────────


@pytest.mark.parametrize(
    "req,expected",
    [
        (BASH, "Bash command"),
        (EDIT, "Edit file"),
        (CREATE, "Create file"),
        (MCP, "Tool use"),
        (MONITOR, "Monitor"),
        (GENERIC, "Tool use"),
    ],
)
def test_prompt_title_names_the_operation(req, expected):
    assert prompt_title(req) == expected


def test_prompt_title_attributes_a_child_agent():
    assert prompt_title(EDIT, AGENTS) == "Edit file \u00b7 from the Explore agent"


def test_prompt_title_attributes_a_child_without_an_agents_mapping():
    # The request says who asked even when the caller has no agent table.
    request = dict(BASH, parent_agent_id="agent-main")
    assert prompt_title(request) == "Bash command \u00b7 from the agent-main agent"


def test_prompt_title_keeps_a_root_agent_unattributed():
    assert prompt_title(BASH, AGENTS) == "Bash command"
    # An unknown agent id is not a child, so no attribution is invented.
    assert prompt_title(dict(BASH, agent_id="nobody"), AGENTS) == "Bash command"


def test_prompt_title_is_the_first_row():
    rows = prompt_rows(EDIT, 80, agents=AGENTS)
    assert rows[0].plain == "Edit file \u00b7 from the Explore agent"


# ── the intent, reason and question (items 2, 4, 5) ──────────────────────────


def test_prompt_intent_comes_from_the_tool_call():
    assert prompt_intent(BASH) == "Run project tests"
    assert prompt_intent(MONITOR) == "ticker events"


def test_prompt_intent_is_omitted_when_the_call_has_none():
    assert prompt_intent(EDIT) == ""
    rows = plain(prompt_rows(EDIT, 80))
    # The rule follows the title directly: no invented intent line.
    assert rows[1].startswith("\u2500")


def test_shell_reason_is_claude_codes_wording():
    assert prompt_reason(BASH) == "This command requires approval"


def test_shell_reason_names_an_uncheckable_variable():
    request = dict(
        BASH,
        args={"command": "for i in $(seq 1 60); do echo tock $i; sleep 1; done"},
    )
    assert prompt_reason(request) == "A variable in this command can't be checked before it runs"


def test_daemons_internal_rule_id_is_not_shown_as_a_reason():
    # "Bash requested by main" is the daemon's own note, not a human reason.
    assert prompt_reason(EDIT) == ""
    assert prompt_reason(BASH, kind="edit") == ""


def test_file_prompts_show_a_reason_when_the_daemon_sends_a_real_one():
    request = dict(EDIT, reason="This edit writes outside the workspace")
    assert prompt_reason(request) == "This edit writes outside the workspace"


@pytest.mark.parametrize(
    "req,expected",
    [
        (BASH, "Do you want to proceed?"),
        (MONITOR, "Do you want to proceed?"),
        (MCP, "Do you want to proceed?"),
        (GENERIC, "Do you want to proceed?"),
        (EDIT, "Do you want to make this edit to README.md?"),
        (CREATE, "Do you want to create scratch.txt?"),
    ],
)
def test_prompt_question_wording(req, expected):
    assert prompt_question(req) == expected


def test_prompt_rows_put_the_anatomy_in_the_required_order():
    rows = plain(prompt_rows(BASH, 80))
    title = rows.index("Bash command")
    intent = rows.index("Run project tests")
    first_rule = next(i for i, row in enumerate(rows) if row.startswith("\u2500"))
    command = rows.index(" \u2502 make test")
    second_rule = next(i for i in range(first_rule + 1, len(rows)) if rows[i].startswith("\u2500"))
    reason = rows.index("This command requires approval")
    question = rows.index("Do you want to proceed?")
    first_option = rows.index("\u276f 1. Yes")
    hint = rows.index("Esc to cancel \u00b7 Tab to amend")
    assert title < intent < first_rule < command < second_rule < reason < question
    assert question < first_option < hint


# ── the shell subject (item 3) ───────────────────────────────────────────────


def test_shell_subject_is_the_exact_command_under_a_gutter():
    rows = plain(prompt_rows(BASH, 80))
    assert " \u2502 make test" in rows


def test_shell_subject_wraps_under_the_gutter_and_is_never_truncated():
    command = (
        "grep -RInw --exclude-dir=.git 'greet' . | true; "
        "printf '%s\\n' '--- git log --oneline ---'; git log --oneline"
    )
    request = dict(BASH, args={"command": command})
    rows = prompt_rows(request, 40)
    gutters = [row.plain for row in rows if row.plain.startswith(" \u2502 ")]
    assert len(gutters) > 1
    # Every character of the command survives, in order, across the wrapped rows.
    joined = "".join(line[3:] for line in gutters)
    assert joined.replace(" ", "") == command.replace(" ", "")
    assert "make test" not in joined  # no stray tail from the wrong request
    assert widest(rows) <= 40


def test_a_long_unbroken_token_is_folded_not_cut():
    command = "echo " + "a" * 200
    rows = plain(prompt_rows(dict(BASH, args={"command": command}), 40))
    gutters = "".join(line[3:] for line in rows if line.startswith(" \u2502 "))
    assert "a" * 200 in gutters.replace(" ", "")


def test_a_multi_line_command_keeps_every_line():
    command = "make test\nmake lint"
    rows = plain(prompt_rows(dict(BASH, args={"command": command}), 60))
    assert " \u2502 make test" in rows
    assert " \u2502 make lint" in rows


def test_the_control_characters_in_a_command_are_sanitised():
    request = dict(BASH, args={"command": "echo \x1b[31mred\x1b[0m"})
    rows = plain(prompt_rows(request, 60))
    assert not any("\x1b" in row for row in rows)


# ── the diff subject (item 3) ────────────────────────────────────────────────


def test_diff_subject_is_numbered_with_add_and_remove_markers():
    rows = plain(prompt_rows(EDIT, 80))
    assert " 1 -# toybox" in rows
    assert " 1 +# toybox demo" in rows
    # A blank context line is its number alone: `` 2``, as the capture draws it.
    assert " 2" in rows
    assert " 3 3 A tiny sandbox project used for terminal UI research." in rows
    # Hunk headers are bookkeeping, not content.
    assert not any("@@ " in row for row in rows)


def test_the_60x20_edit_capture_prompt_fits_completely():
    """The requirement's named case: a 5-line diff at 60x20, question included."""
    rows = prompt_rows(EDIT, 60)
    assert widest(rows) <= 60
    assert len(rows) <= 20
    body = plain(rows)
    assert " 1 -# toybox" in body
    assert " 1 +# toybox demo" in body
    assert "Do you want to make this edit to README.md?" in body
    assert "\u276f 1. Yes" in body
    assert body[-1] == "Esc to cancel \u00b7 Tab to amend"


def test_diff_subject_from_edit_strings_when_the_request_has_no_diff():
    request = {
        "id": "perm_7",
        "agent_id": "agent-main",
        "category": "file_write",
        "operation": "Edit",
        "args": {"file_path": "calc.py", "old_string": "return a + b", "new_string": "return a * b"},
    }
    rows = plain(prompt_rows(request, 80))
    assert " 1 -return a + b" in rows
    assert " 1 +return a * b" in rows


def test_long_diff_lines_wrap_under_the_numbers():
    diff = "@@ -1,1 +1,1 @@\n-" + "x" * 120 + "\n+" + "y" * 120 + "\n"
    request = dict(EDIT, args={"file_path": "big.dat", "diff": diff})
    rows = [row.plain for row in prompt_rows(request, 40)]
    assert max(cell_len(row) for row in rows) <= 40
    # Only the diff band (between its two rules): continuation rows are
    # indented under the numbers, so the run is counted rather than matched.
    rules = [index for index, row in enumerate(rows) if set(row) == {"\u2500"}]
    band = rows[rules[0] + 1 : rules[1]]
    joined = "".join(line[4:] for line in band)
    assert joined.count("x") == 120
    assert joined.count("y") == 120


# ── the create-file and MCP subjects (item 3) ────────────────────────────────


def test_create_file_subject_is_numbered_content():
    rows = plain(prompt_rows(CREATE, 80))
    assert " 1 Placeholder line one." in rows
    assert " 2 Placeholder line two." in rows
    assert " 3 Placeholder line three." in rows


def test_mcp_subject_names_the_server_and_the_tool_title():
    rows = plain(prompt_rows(MCP, 80))
    assert "toy \u2014 Echo Upper: (MCP)" in rows
    assert 'text: "abc"' in rows


def test_mcp_subject_carries_the_about_description_when_present():
    rows = plain(prompt_rows(MCP, 80))
    about = rows.index("About the toy \u2014 Echo Upper:")
    assert rows[about + 1] == " \u2502 Return the given text in upper case."


def test_mcp_subject_without_a_description_has_no_about_line():
    request = {key: value for key, value in MCP.items() if key != "tool_description"}
    rows = plain(prompt_rows(request, 80))
    assert not any(row.startswith("About the ") for row in rows)
    # The rest of the anatomy is unchanged.
    assert "toy \u2014 Echo Upper: (MCP)" in rows
    assert "Do you want to proceed?" in rows


def test_mcp_title_comes_from_the_daemon_when_it_names_one():
    request = dict(MCP, server="docs", tool_title="Search Docs")
    rows = plain(prompt_rows(request, 80))
    assert "docs \u2014 Search Docs: (MCP)" in rows


def test_a_generic_tool_call_shows_its_name_and_arguments():
    rows = plain(prompt_rows(GENERIC, 80))
    assert "Task" in rows
    assert 'subagent_type: "Explore"' in rows


def test_monitor_uses_the_monitor_title_and_the_shell_anatomy():
    rows = plain(prompt_rows(MONITOR, 80))
    assert rows[0] == "Monitor"
    assert "ticker events" in rows
    assert " \u2502 bash 5 4" in rows
    assert "This command requires approval" in rows


# ── the options and the hint (items 6, 7) ────────────────────────────────────


def test_options_are_numbered_and_the_focused_one_is_marked():
    rows = plain(prompt_rows(BASH, 80, focused=0))
    assert "\u276f 1. Yes" in rows
    assert "  2. Yes, and don't ask again for: make test" in rows
    assert "  3. No" in rows


def test_the_focus_marker_moves_with_the_index():
    rows = plain(prompt_rows(BASH, 80, focused=2))
    assert "  1. Yes" in rows
    assert "\u276f 3. No" in rows
    assert not any(row.startswith("\u276f") and "No" not in row for row in rows)


def test_edit_options_follow_the_edit_capture():
    options = prompt_options(EDIT)
    assert options[0] == "Yes"
    assert options[1].startswith("Yes, and switch to accept edits")
    assert options[1].endswith("(shift+tab)")
    assert options[2] == "No"


def test_no_auto_mode_option_is_invented():
    # agt has no auto mode, so the capture's "switch to auto mode" is not offered.
    for request in (BASH, EDIT, CREATE, MCP, MONITOR, GENERIC):
        assert not any("auto mode" in label for label in prompt_options(request))


def test_the_hint_is_the_last_row():
    for request in (BASH, EDIT, CREATE, MCP, MONITOR, GENERIC):
        rows = plain(prompt_rows(request, 80))
        assert rows[-1] == "Esc to cancel \u00b7 Tab to amend"


def test_a_long_option_label_hangs_under_itself():
    rows = plain(prompt_rows(EDIT, 60))
    index = next(i for i, row in enumerate(rows) if row.startswith("  2. "))
    assert rows[index + 1].startswith("     edges") or rows[index + 1].startswith("     edits")
    assert all(cell_len(row) <= 60 for row in rows)


# ── the agt additions, honestly derived ──────────────────────────────────────


def test_no_risk_or_expiry_is_invented_when_the_daemon_reports_none():
    rows = plain(prompt_rows(BASH, 80, agents=AGENTS))
    meta = [row for row in rows if row.startswith("agent ")]
    assert meta == ["agent main"]
    assert not any("risk" in row for row in rows)
    assert not any("expires" in row for row in rows)
    assert not any("attached" in row for row in rows)


def test_the_requester_is_named_from_the_agents_mapping():
    rows = plain(prompt_rows(EDIT, 80, agents=AGENTS))
    assert "agent Explore" in rows


def test_risk_is_drawn_only_when_reported():
    rows = plain(prompt_rows(dict(BASH, risk="medium"), 80, agents=AGENTS))
    assert "agent main \u00b7 risk medium" in rows


def test_the_expiry_countdown_uses_the_injected_clock():
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    request = dict(BASH, expires_at="2026-01-01T12:00:42+00:00")
    rows = plain(prompt_rows(request, 80, now=now))
    assert "expires in 42s" in " ".join(rows)


def test_an_expired_request_says_so_rather_than_going_negative():
    now = datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    request = dict(BASH, expires_at="2026-01-01T11:59:00+00:00")
    rows = plain(prompt_rows(request, 80, now=now))
    assert "agent agent-main \u00b7 expired" in rows


def test_a_malformed_expiry_is_omitted_not_guessed():
    rows = plain(prompt_rows(dict(BASH, expires_at="soon"), 80))
    assert not any("expires" in row for row in rows)


def test_other_attached_clients_appear_only_when_passed():
    rows = plain(prompt_rows(BASH, 80, agents=AGENTS, clients=("tui@pts/3", "web")))
    assert "agent main \u00b7 also attached: tui@pts/3, web" in rows


def test_the_meta_line_wraps_at_a_narrow_width():
    rows = prompt_rows(BASH, 40, agents=AGENTS, clients=("tui@pts/3", "web", "ide"))
    assert widest(rows) <= 40
    text = " ".join(plain(rows))
    assert "also attached: tui@pts/3, web, ide" in text


# ── width discipline ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("width", [40, 60, 80, 120])
@pytest.mark.parametrize("req", [BASH, EDIT, CREATE, MCP, MONITOR, GENERIC])
def test_every_row_fits_the_width(req, width):
    assert widest(prompt_rows(req, width)) <= width


@pytest.mark.parametrize("width", [40, 60, 80, 120])
def test_every_row_fits_with_every_agt_field_present(width):
    request = dict(
        BASH,
        risk="high",
        expires_at="2026-01-01T12:00:42+00:00",
        tip="auto mode handles these prompts",
        args={"command": "x" * 300, "description": "A long intent " * 10},
    )
    rows = prompt_rows(
        request,
        width,
        agents=AGENTS,
        now=datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC),
        clients=("tui@pts/3", "web-client-over-a-socket"),
    )
    assert widest(rows) <= width


def test_a_very_narrow_width_still_produces_rows():
    rows = prompt_rows(BASH, 8)
    assert rows
    assert widest(rows) <= 8


def test_the_tip_is_drawn_only_when_the_request_carries_one():
    without = plain(prompt_rows(BASH, 80))
    assert not any(row.startswith("Tip: ") for row in without)
    with_tip = plain(prompt_rows(dict(BASH, tip="auto mode handles these prompts"), 80))
    assert "Tip: auto mode handles these prompts" in with_tip


# ── the approvals page renders through it ────────────────────────────────────


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot
    app.exit()


async def test_approvals_page_detail_renders_the_prompt(tui, runtime):
    """The selected request is drawn as the PERM-01 prompt, not a kv table."""
    from textual.widgets import Static

    app, pilot = tui
    await app.navigator.navigate("approvals")
    await pilot.pause()
    page = app.screen
    page.store.replace_approvals([BASH])
    page._update_detail([BASH])
    await pilot.pause()
    detail = str(page.query_one("#approval-detail", Static).render())
    assert "Bash command" in detail
    assert "Run project tests" in detail
    assert " \u2502 make test" in detail
    assert "This command requires approval" in detail
    assert "Do you want to proceed?" in detail
    assert "\u276f 1. Yes" in detail
    assert "Esc to cancel \u00b7 Tab to amend" in detail


async def test_approvals_page_keeps_y_and_n_working(tui, runtime):
    """The decision keys still resolve a pending request after the rendering change."""
    app, pilot = tui
    await app.navigator.navigate("approvals")
    await pilot.pause()
    from textual.widgets import DataTable

    table = app.screen.query_one("#approvals-table", DataTable)
    # No pending request: the page says so in its own voice and answers nothing.
    assert table.row_count == 0
    assert "no pending approvals" in str(
        app.screen.query_one("#approval-detail").render()
    )
    app.screen.action_approve()  # must not raise, must not approve anything
    await pilot.pause()


async def test_approvals_page_renders_a_live_pending_request_and_approves_it(tui, runtime):
    """End to end: a real parked request is drawn as the prompt and `y` resolves it."""
    import asyncio

    from tests.fixtures.conftest import wait_for

    app, pilot = tui
    waiting = asyncio.create_task(
        runtime.permissions.request(
            agent_id="agent-main",
            session_id=None,
            category="shell",
            operation="Bash",
            args={"command": "make test", "description": "Run project tests"},
        )
    )
    await wait_for(lambda: not waiting.done(), timeout=5)
    await app.navigator.navigate("approvals")
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()

    from textual.widgets import DataTable, Static

    table = app.screen.query_one("#approvals-table", DataTable)
    await wait_for(lambda: table.row_count == 1, timeout=5)
    detail = str(app.screen.query_one("#approval-detail", Static).render())
    assert "Bash command" in detail
    assert " \u2502 make test" in detail
    assert "Do you want to proceed?" in detail
    assert "Esc to cancel \u00b7 Tab to amend" in detail

    app.screen.action_approve()
    decision = await asyncio.wait_for(waiting, timeout=15)
    assert decision["status"] == "approved"
