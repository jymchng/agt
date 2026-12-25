"""PLAN-02's header and PLAN-04's ``Ready to code?`` dialog, as pure rows.

Both surfaces are functions returning ``list[rich.text.Text]`` at a width, so
they are testable without a terminal — which is what makes the narrow sizes
(40, 60) provable rather than hopeful. The expected strings come from
``claude-code-parity/docs/cc-parity/captures/tui/47-plan-approval-dialog.txt``
and ``captures/claude-code/27-plan-mode-ask-user-question.txt``.
"""

from __future__ import annotations

from rich.cells import cell_len

from agt.tui.plan_prompt import (
    DIALOG_INDENT,
    OPTION_ACCEPT_EDITS,
    OPTION_ACCEPT_MANUAL,
    OPTION_CLEAR_CONTEXT,
    OPTION_FEEDBACK,
    PlanState,
    assistant_name,
    closing_question,
    decision_for,
    dialog_title,
    editor_name,
    editor_row,
    options_for,
    plan_dialog_rows,
    plan_text,
    planning_header,
    planning_state,
    reject_decision,
    rejected_plan_rows,
)
from agt.tui.theme import glyphs

PLAN = """# Plan: Add power operation

## Context

calc.py has basic arithmetic helpers but no exponentiation.

- Add `pow(a, b)` to calc.py, returning a ** b.
- Add a unit test asserting pow(2, 3) == 8.
"""

PLAN_PATH = "/home/u/.local/share/agt/plans/session_01HXQ.md"


def _plain(rows) -> list[str]:
    return [row.plain for row in rows]


# ── PLAN-02: the planning header ─────────────────────────────────────────────


def test_the_header_is_absent_when_the_session_is_not_planning() -> None:
    assert planning_header(PlanState(active=False, path=PLAN_PATH), "s", width=80) == []


def test_the_header_is_present_with_a_real_plan_path() -> None:
    rows = _plain(planning_header(PlanState(active=True, path=PLAN_PATH), "s", width=80))
    assert len(rows) == 3, "the capture fences the row with a rule above and below"
    assert rows[1] == f"{DIALOG_INDENT}Planning: {PLAN_PATH}"
    assert set(rows[0]) == {glyphs().rule}
    assert set(rows[2]) == {glyphs().rule}
    assert len(rows[0]) == 80


def test_the_header_says_planning_alone_when_the_daemon_names_no_file() -> None:
    rows = _plain(planning_header(PlanState(active=True, path=""), "s", width=80))
    assert rows[1] == f"{DIALOG_INDENT}Planning"
    assert PLAN_PATH not in rows[1]


def test_the_header_reads_the_daemon_payload_and_the_mode() -> None:
    payload = {"plan": {"content": "x", "approved": False, "path": PLAN_PATH}, "mode": "plan"}
    rows = _plain(planning_header(payload, "s", width=100))
    assert rows[1].endswith(PLAN_PATH)
    # The same payload with another mode draws nothing: a stored plan is not a
    # planning session.
    assert planning_header(payload, "s", width=100, mode="acceptEdits") == [
        row for row in planning_header(payload, "s", width=100)
    ]
    other = {"plan": {"content": "x", "approved": False, "path": PLAN_PATH}, "mode": "acceptEdits"}
    assert planning_header(other, "s", width=100) == []


def test_a_long_plan_path_is_cut_from_the_middle_and_stays_inside_the_width() -> None:
    for width in (40, 60, 80, 120):
        rows = planning_header(PlanState(active=True, path=PLAN_PATH), "s", width=width)
        for row in rows:
            assert cell_len(row.plain) <= width
        assert "session_01HXQ.md" in rows[1].plain, "the file name is the readable part"


def test_planning_state_tolerates_every_payload_shape() -> None:
    assert planning_state(None, mode="plan").active is True
    assert planning_state(None).active is False
    assert planning_state({"plan": None, "mode": "plan"}).active is True
    assert planning_state({"plan": "1. read\n2. write", "mode": "plan"}).content == "1. read\n2. write"
    assert planning_state("plain plan", mode="plan").content == "plain plan"
    assert planning_state({"plan": {"content": "c", "approved": True}, "mode": "plan"}).approved is True


# ── PLAN-04: the dialog's anatomy ────────────────────────────────────────────


def test_the_dialog_opens_with_the_captures_title_and_plan_header() -> None:
    rows = _plain(plan_dialog_rows({"args": {"plan": PLAN}}, 80))
    assert rows[0] == glyphs().rule * 80
    assert rows[1] == f"{DIALOG_INDENT}{dialog_title()}"
    assert rows[1].strip() == "Ready to code?"
    assert rows[3] == f"{DIALOG_INDENT}Here is Claude's plan:"


def test_the_plan_is_markdown_between_two_dashed_rules() -> None:
    rows = _plain(plan_dialog_rows({"args": {"plan": PLAN}}, 80))
    dashed = [index for index, row in enumerate(rows) if row and set(row) == {glyphs().dashed}]
    assert len(dashed) == 2, "the capture fences the plan with two dashed rules"
    top, bottom = dashed
    inside = rows[top + 1 : bottom]
    assert any("Plan: Add power operation" in row for row in inside)
    # Markdown was rendered, not printed: the heading hashes are gone and the
    # bullet became the theme's bullet.
    assert not any(row.lstrip().startswith("#") for row in inside)
    # ``markdown_rows`` draws a bullet list item with its own bullet glyph, not
    # with the theme's round bullet (the model's list is Markdown, not chrome).
    assert any(row.lstrip().startswith("\u2022 ") for row in inside)
    for row in rows[top:bottom + 1]:
        assert cell_len(row) <= 80


def test_the_closing_question_is_verbatim() -> None:
    assert (
        closing_question("Claude")
        == "Claude has written up a plan and is ready to execute. Would you like to proceed?"
    )
    rows = _plain(plan_dialog_rows({"args": {"plan": PLAN}}, 120))
    assert (
        f"{DIALOG_INDENT}Claude has written up a plan and is ready to execute. "
        "Would you like to proceed?"
    ) in rows


def test_the_options_are_numbered_with_the_focus_marker_on_option_one() -> None:
    rows = _plain(plan_dialog_rows({"args": {"plan": PLAN}}, 80))
    prompt = glyphs().prompt
    assert f"{DIALOG_INDENT}{prompt} 1. {OPTION_ACCEPT_EDITS}" in rows
    assert f"{DIALOG_INDENT}  2. {OPTION_ACCEPT_MANUAL}" in rows
    assert f"{DIALOG_INDENT}  3. Tell Claude what to change" in rows
    # The hint sits under the option's text: indent + the ``"  "`` marker column
    # + ``"3. "``, exactly as the capture indents ``shift+tab`` under ``Tell``.
    assert f"{DIALOG_INDENT}{' ' * 5}shift+tab to approve with this feedback" in rows
    assert OPTION_ACCEPT_EDITS == "Yes, and accept edits"


def test_the_focus_marker_moves_and_only_one_row_carries_it() -> None:
    rows = _plain(plan_dialog_rows({"args": {"plan": PLAN}}, 80, focused=2))
    marked = [row for row in rows if row.startswith(f"{DIALOG_INDENT}{glyphs().prompt} ")]
    assert len(marked) == 1
    assert marked[0].startswith(f"{DIALOG_INDENT}{glyphs().prompt} 3. ")


def test_the_clear_context_option_is_opt_in() -> None:
    without = _plain(plan_dialog_rows({"args": {"plan": PLAN}}, 80))
    assert not any(OPTION_CLEAR_CONTEXT in row for row in without)
    with_clear = _plain(plan_dialog_rows({"args": {"plan": PLAN}}, 80, clear_context=True))
    assert any(f"4. {OPTION_CLEAR_CONTEXT}" in row for row in with_clear)


def test_the_last_row_names_the_editor_and_the_plan_path() -> None:
    rows = plan_dialog_rows({"args": {"plan": PLAN}}, 100, editor="nvim", plan_path=PLAN_PATH)
    last = rows[-1].plain
    assert last == f"{DIALOG_INDENT}ctrl+g to edit in nvim {glyphs().sep} {PLAN_PATH}"


def test_the_editor_row_keeps_the_start_and_the_file_when_the_path_is_long() -> None:
    long_path = "/very/long/path/to/the/data/directory/plans/session_01HXQABCDEF.md"
    (row,) = editor_row("vim", long_path, width=40)
    assert cell_len(row.plain) <= 40
    assert row.plain.startswith(f"{DIALOG_INDENT}ctrl+g to edit in vim")
    assert row.plain.endswith("01HXQABCDEF.md")


def test_the_assistant_name_comes_from_the_caller_never_from_the_daemon() -> None:
    rows = _plain(plan_dialog_rows({"args": {"plan": PLAN}}, 100, assistant="agt"))
    assert f"{DIALOG_INDENT}Here is agt's plan:" in rows
    assert any("agt has written up a plan and is ready to execute." in row for row in rows)
    assert any("Tell agt what to change" in row for row in rows)
    assert assistant_name("") == "Claude"
    assert assistant_name(None, default="Claude") == "Claude"


def test_the_dialog_stays_readable_at_sixty_by_twenty() -> None:
    rows = plan_dialog_rows({"args": {"plan": PLAN}}, 60, plan_path=PLAN_PATH)
    plain = _plain(rows)
    for row in rows:
        assert cell_len(row.plain) <= 60, row.plain
    assert plain[0] == glyphs().rule * 60
    assert f"{DIALOG_INDENT}{glyphs().prompt} 1. {OPTION_ACCEPT_EDITS}" in plain
    assert any("Would" in row for row in plain)
    assert plain[-1].startswith(f"{DIALOG_INDENT}ctrl+g to edit in vi")


def test_every_row_fits_the_width_at_every_supported_size() -> None:
    for width in (40, 60, 80, 120):
        for rows in (
            plan_dialog_rows({"args": {"plan": PLAN}}, width, plan_path=PLAN_PATH),
            plan_dialog_rows({"args": {"plan": "x" * 500}}, width, clear_context=True),
            rejected_plan_rows(PLAN, width),
        ):
            for row in rows:
                assert cell_len(row.plain) <= width, (width, row.plain)


def test_a_plan_with_no_markdown_still_gets_its_rules_and_options() -> None:
    rows = _plain(plan_dialog_rows({"plan": "just do it"}, 60))
    dashed = [row for row in rows if row and set(row) == {glyphs().dashed}]
    assert len(dashed) == 2
    assert f"{DIALOG_INDENT}just do it" in rows


def test_an_empty_plan_draws_an_empty_fence_rather_than_nothing() -> None:
    rows = _plain(plan_dialog_rows({}, 60))
    dashed = [row for row in rows if row and set(row) == {glyphs().dashed}]
    assert len(dashed) == 2
    assert f"{DIALOG_INDENT}{glyphs().prompt} 1. {OPTION_ACCEPT_EDITS}" in rows


def test_plan_text_reads_whichever_object_the_caller_holds() -> None:
    assert plan_text({"args": {"plan": "# p"}}) == "# p"
    assert plan_text({"plan": "# p"}) == "# p"
    assert plan_text({"content": "# p"}) == "# p"
    assert plan_text("# p") == "# p"
    assert plan_text(None) == ""
    assert plan_text({"args": {}}) == ""


# ── the decision mapping (no widget needed) ─────────────────────────────────


def test_option_one_approves_and_switches_to_accept_edits() -> None:
    decision = decision_for(0)
    assert decision.approve is True
    assert decision.mode == "acceptEdits"
    assert decision.label == OPTION_ACCEPT_EDITS


def test_option_two_approves_but_keeps_manual_approval() -> None:
    decision = decision_for(1)
    assert decision.approve is True
    assert decision.mode == "default"
    assert decision.label == OPTION_ACCEPT_MANUAL


def test_option_three_keeps_planning_with_the_feedback() -> None:
    decision = decision_for(2, feedback="  also update the README  ")
    assert decision.approve is False
    assert decision.mode == "plan"
    assert decision.feedback == "also update the README"
    assert decision.rejects is True


def test_the_clear_context_option_approves_into_a_fresh_context() -> None:
    decision = decision_for(3, clear_context=True)
    assert decision.approve is True
    assert decision.clear_context is True
    assert decision.mode == "acceptEdits"


def test_escape_rejects_and_stays_in_plan_mode() -> None:
    decision = reject_decision()
    assert decision.approve is False
    assert decision.mode == "plan"
    assert decision.key == "reject"
    assert decision.rejects is True


def test_an_out_of_range_focus_maps_to_option_one() -> None:
    assert decision_for(9).key == decision_for(0).key
    assert decision_for(-1).key == decision_for(0).key


def test_the_option_list_matches_the_capture_and_ends_with_the_feedback_hint() -> None:
    options = options_for("Claude")
    assert [option.key for option in options] == ["accept_edits", "accept_manual", "feedback"]
    assert OPTION_FEEDBACK.format(assistant="Claude") == options[2].label
    assert options[2].hint == "shift+tab to approve with this feedback"


def test_the_editor_name_is_the_commands_basename() -> None:
    assert editor_name("/usr/bin/nvim") == "nvim"
    assert editor_name("vim") == "vim"
    assert editor_name("") == "vi"
    assert editor_name(None, default="vi") == "vi"


# ── the rejected plan, in a rounded box ─────────────────────────────────────


def test_a_rejected_plan_stays_in_the_transcript_in_a_rounded_box() -> None:
    rows = rejected_plan_rows(PLAN, 80)
    box = glyphs().box
    assert rows[0].plain.startswith(box[0]) and rows[0].plain.endswith(box[1])
    body_last = max(index for index, row in enumerate(rows) if row.plain.startswith(box[5]))
    assert rows[body_last].plain.endswith(box[5])
    assert rows[body_last + 1].plain.startswith(box[2]) and rows[body_last + 1].plain.endswith(box[3])
    assert "Plan: Add power operation" in " ".join(row.plain for row in rows)
    assert rows[-1].plain == f"{glyphs().elbow} Plan rejected"


def test_the_box_is_drawable_in_ascii() -> None:
    from agt.tui.theme import ASCII_GLYPHS

    rows = rejected_plan_rows("1. do it", 40)
    # The ASCII set is a theme swap away; the box seams come from glyphs().box,
    # so the shape holds with '+' and '|' too. This asserts the contract: the
    # cornsers are the theme's, not literals.
    assert rows[0].plain[0] == glyphs().box[0]
    assert ASCII_GLYPHS.box[0] == "+"


# ── the widget (cheap run_test gate) ────────────────────────────────────────


async def test_the_dialog_screen_draws_the_rows_moves_focus_and_answers() -> None:
    from textual.app import App

    from agt.tui.components.plan_dialog import PlanDialog

    decisions = []
    app = App()

    async with app.run_test(size=(80, 30)) as pilot:
        dialog = PlanDialog(
            {"args": {"plan": PLAN}},
            decide=decisions.append,
            plan_path=PLAN_PATH,
        )
        app.push_screen(dialog)
        await pilot.pause()
        body = dialog.query_one("#plan-dialog-text").render()
        plain = body.plain if hasattr(body, "plain") else str(body)
        assert "Ready to code?" in plain
        assert "Here is Claude's plan:" in plain
        assert f"{glyphs().prompt} 1. {OPTION_ACCEPT_EDITS}" in plain
        assert PLAN_PATH in plain

        await pilot.press("down")
        await pilot.pause()
        body = dialog.query_one("#plan-dialog-text").render()
        plain = body.plain if hasattr(body, "plain") else str(body)
        assert f"{glyphs().prompt} 2. {OPTION_ACCEPT_MANUAL}" in plain

        await pilot.press("enter")
        await pilot.pause()

    assert decisions and decisions[0].key == "accept_manual"
    assert decisions[0].mode == "default"


async def test_escape_on_the_dialog_rejects_it() -> None:
    from textual.app import App

    from agt.tui.components.plan_dialog import PlanDialog

    decisions = []
    app = App()

    async with app.run_test(size=(80, 30)) as pilot:
        dialog = PlanDialog({"args": {"plan": PLAN}}, decide=decisions.append)
        app.push_screen(dialog)
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()

    assert decisions and decisions[0].approve is False
    assert decisions[0].mode == "plan"


# ── the page's wiring: the header and the dialog (PLAN-02/04) ────────────────


class _PlanClient:
    """Answers the routes a session page reads, and records the rest."""

    def __init__(self, plan: dict | None = None) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.plan = plan or {"plan": None, "mode": "plan"}

    async def request(self, request_type: str, payload=None, timeout: float = 30.0):
        _ = timeout
        self.requests.append((request_type, dict(payload or {})))
        if request_type == "session.get":
            return {
                "session": {"id": "sess_1", "name": "plan", "status": "idle",
                            "root_agent_id": "a"},
                "agents": [{"id": "a", "name": "main"}],
            }
        if request_type == "items.list":
            return {"items": []}
        if request_type == "session.plan":
            return self.plan
        return {}


class _PlanState:
    def __init__(self) -> None:
        self.agents: dict[str, dict] = {"a": {"id": "a", "name": "main"}}
        self.approvals: dict[str, dict] = {}
        self.sessions: dict[str, dict] = {"sess_1": {"root_agent_id": "a"}}
        self.mode = "plan"
        self.runtime_status = {}
        self.frame = 0


class _PlanApp:
    working_directory = ""
    version = "test"
    permission_mode = "plan"
    current_session_id = None
    clear_context_on_plan = False
    edit_session_plan = None

    def __init__(self, client) -> None:
        self.runtime = client
        self.state = _PlanState()
        self.pushed: list = []

    def run_worker(self, *args, **kwargs):
        # No worker pool in this harness: close a coroutine handed over so it is
        # not left unawaited (the real app runs it).
        for argument in args:
            close = getattr(argument, "close", None)
            if close is not None:
                close()
        return None

    def status_state(self):
        from agt.tui.statusline import StatusState

        return StatusState()

    def set_session_title(self, _title: str) -> None:
        return None

    def set_session_model(self, _session_id, _choice):
        return None

    def set_goal(self, _goal) -> None:
        """The footer's goal segment (BG-26); this harness draws no footer."""
        return None

    def push_screen(self, screen) -> None:
        self.pushed.append(screen)


async def test_the_planning_row_names_the_path_the_daemon_reported():
    from agt.tui.pages.session import SessionPage

    client = _PlanClient(
        {"plan": {"path": "/data/plans/sess_1.md", "content": "# Plan\n"}, "mode": "plan"}
    )
    page = SessionPage(_PlanApp(client), {"session_id": "sess_1"})
    await page._publish_plan()
    assert page._plan.active
    assert page._plan.header_text() == "Planning: /data/plans/sess_1.md"


async def test_the_planning_row_says_planning_alone_when_the_daemon_names_no_file():
    from agt.tui.pages.session import SessionPage

    client = _PlanClient({"plan": {"path": None, "content": "# Plan\n"}, "mode": "plan"})
    page = SessionPage(_PlanApp(client), {"session_id": "sess_1"})
    await page._publish_plan()
    assert page._plan.header_text() == "Planning"


async def test_a_session_outside_plan_mode_has_no_planning_row():
    from agt.tui.pages.session import SessionPage

    client = _PlanClient({"plan": {"path": "/p.md", "content": "x"}, "mode": "default"})
    app = _PlanApp(client)
    app.state.mode = "default"
    page = SessionPage(app, {"session_id": "sess_1"})
    await page._publish_plan()
    assert not page._plan.active
    assert planning_header(page._plan, "sess_1", width=60, mode="default") == []


async def test_a_proposed_plan_opens_the_dialog_once():
    from agt.tui.pages.session import SessionPage

    app = _PlanApp(_PlanClient())
    page = SessionPage(app, {"session_id": "sess_1"})
    envelope = {
        "event_type": "session.plan_proposed",
        "session_id": "sess_1",
        "payload": {"plan": "# Plan: add pow", "request_id": "req_1"},
    }
    page._sync_plan(envelope)
    page._sync_plan(envelope)  # a repeat must not stack a second dialog
    assert len(app.pushed) == 1
    from agt.tui.components.plan_dialog import PlanDialog

    assert isinstance(app.pushed[0], PlanDialog)


async def test_a_plan_decision_goes_through_the_decide_route():
    from agt.tui.pages.session import SessionPage
    from agt.tui.plan_prompt import decision_for

    client = _PlanClient()
    app = _PlanApp(client)
    page = SessionPage(app, {"session_id": "sess_1"})
    page._sync_plan(
        {
            "event_type": "session.plan_proposed",
            "session_id": "sess_1",
            "payload": {"plan": "# Plan", "request_id": "req_1"},
        }
    )
    await page._decide_plan(decision_for(0))
    kinds = [request_type for request_type, _ in client.requests]
    assert "session.plan.decide" in kinds
    payload = next(body for kind, body in client.requests if kind == "session.plan.decide")
    assert payload["choice"] == "accept_edits"
    assert payload["approve"] is True
    assert payload["request_id"] == "req_1"


async def test_a_plan_is_drawn_in_a_box_with_its_decision_underneath():
    """Both plans stay on screen, each under the decision the daemon recorded.

    The capture (``07-modes-agt.txt``) shows the *approved* plan in the box
    followed by ``⎿ Plan approved · accept edits on``: an approved plan is the
    plan that became the work, so hiding it would hide what was agreed to.
    """
    from agt.tui.items import fill_transcript
    from agt.tui.transcript import Transcript

    items = [
        {"kind": "user", "content": "add pow", "role": "user", "turn_id": "t1"},
        {
            "kind": "plan",
            "content": "# Plan: add pow",
            "turn_id": "t1",
            "agent_id": "a",
            "payload": {"approved": False, "decision": "reject", "awaiting_approval": False},
        },
        {"kind": "assistant", "content": "Here is the plan.", "role": "assistant",
         "turn_id": "t1", "agent_id": "a"},
        {
            "kind": "plan",
            "content": "# Plan: already done",
            "turn_id": "t2",
            "agent_id": "a",
            "payload": {"approved": True, "decision": "acceptEdits", "awaiting_approval": False},
        },
    ]
    transcript = Transcript()
    fill_transcript(transcript, items, agents={"a": {"name": "main"}})
    rows = [row.plain for row in transcript.render(60)]
    assert any("Plan: add pow" in row for row in rows)
    assert any("Plan: already done" in row for row in rows)
    assert any(row.startswith("╭") or row.startswith("+") for row in rows)
    blob = "\n".join(rows)
    assert f"{glyphs().elbow} Plan rejected" in blob
    assert f"{glyphs().elbow} Plan approved · accept edits on" in blob


async def test_an_awaiting_plan_is_not_drawn_as_a_rejection():
    """The bug the first live run showed: a pending plan read as rejected.

    The dialog is on screen, the user has not answered, and the transcript said
    ``Plan rejected`` — a claim about a decision nobody had made.
    """
    from agt.tui.items import fill_transcript
    from agt.tui.transcript import Transcript

    items = [
        {
            "kind": "plan",
            "content": "# Plan: add pow",
            "turn_id": "t1",
            "agent_id": "a",
            "payload": {"awaiting_approval": True, "path": "/p.md"},
        },
        {"kind": "assistant", "content": "Here is the plan.", "role": "assistant",
         "turn_id": "t1", "agent_id": "a"},
    ]
    transcript = Transcript()
    fill_transcript(transcript, items, agents={"a": {"name": "main"}})
    entry = next(entry for entry in transcript.entries if entry.kind == "plan")
    assert entry.awaiting is True
    blob = "\n".join(row.plain for row in transcript.render(60))
    assert "Plan: add pow" in blob
    assert "Plan rejected" not in blob
    assert "Plan approved" not in blob
