"""Session page: header, plan row, sticky prompt, follow pill, queue and tools.

The page is the largest surface in the TUI, so these tests drive one behaviour
at a time against a real session: what the title says, whether the planning row
appears, whether scrolling pauses following and draws the pill, how a queued
prompt is taken back, and how tool events become rows. Turn submission is
stubbed at the ``_deliver`` seam where a test only cares about the page's own
bookkeeping, so no model is ever called.
"""

from __future__ import annotations

import pytest


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


async def _session(runtime, name="session-page", workspace_path=None) -> str:
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        payload = {"name": name}
        if workspace_path is not None:
            payload["workspace_path"] = str(workspace_path)
        created = await client.request("session.create", payload)
        return created["session"]["id"]
    finally:
        await client.close()


async def _open(app, pilot, session_id: str):
    await app.navigator.navigate("session", session_id=session_id)
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()


def _static_text(widget) -> str:
    rendered = widget.render()
    return rendered.plain if hasattr(rendered, "plain") else str(rendered)


# ── header ──────────────────────────────────────────────────────────────


async def test_the_title_names_the_session_model_and_workspace(tui, runtime, tmp_path):
    from textual.widgets import Static

    app, pilot = tui
    session_id = await _session(runtime, "named session")
    await _open(app, pilot, session_id)
    page = app.screen
    page._workspace_path = "/srv/code/project"
    page.agt_app.set_session_model(None, {"model": "gpt-6-luna"})
    page.store.runtime_status = {"provider": "anthropic"}
    page._redraw_title()
    await pilot.pause()
    title = _static_text(page.query_one("#page-title", Static))
    assert "named session" in title
    assert "anthropic:gpt-6-luna" in title
    assert "/srv/code/project" in title
    assert "\n" in title


async def test_a_long_title_is_cut_instead_of_wrapping(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "x" * 300)
    await _open(app, pilot, session_id)
    page = app.screen
    rows = page.title_row().plain.splitlines()
    # One header row (plus the workspace row when there is one): never a wrap.
    assert len(rows) == 1
    # The name is cut with the theme's ellipsis instead of running on.
    from agt.tui.theme import glyphs

    assert glyphs().ellipsis in rows[0]


async def test_the_planning_row_appears_only_while_plan_mode_is_active(tui, runtime):
    from agt.tui.plan_prompt import PlanState

    app, pilot = tui
    session_id = await _session(runtime, "planning")
    await _open(app, pilot, session_id)
    page = app.screen
    page._plan = PlanState(active=True, path="/tmp/plan.md")
    page._redraw_plan_header()
    await pilot.pause()
    assert "Planning: /tmp/plan.md" in _static_text(page.query_one("#plan-header"))
    page._plan = PlanState(active=False, path="/tmp/plan.md")
    page._redraw_plan_header()
    await pilot.pause()
    assert _static_text(page.query_one("#plan-header")) == ""


# ── modes, goal and workspace publishing ────────────────────────────────


async def test_refresh_publishes_the_mode_workspace_and_definitions(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    await runtime.trust.trust(str(repo))
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request(
            "session.create", {"name": "published", "workspace_path": str(repo)}
        )
        session_id = created["session"]["id"]
    finally:
        await client.close()
    await app.navigator.navigate("session", session_id=session_id)
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()
    page = app.screen
    assert app.permission_mode
    assert page._workspace_path == str(repo)
    # The title names the workspace once it is resolved.
    assert str(repo) in _static_text(page.query_one("#page-title"))


async def test_a_goal_is_published_to_the_footer_and_cleared_on_failure(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "goal")
    await _open(app, pilot, session_id)
    page = app.screen
    await runtime.goals.set(session_id=session_id, condition="ship it")
    await page._publish_goal()
    assert app.session_goal.get("condition") == "ship it"

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await page._publish_goal()
    assert app.session_goal == {}


async def test_a_mode_read_failure_publishes_an_empty_mode(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "mode failure")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._publish_mode()
    assert app.permission_mode == ""


async def test_background_counts_come_from_the_daemon(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "background")
    await _open(app, pilot, session_id)
    await app.screen._publish_background()
    assert app.screen.store.runtime_status is not None


# ── transcript toggles and clearing ─────────────────────────────────────


async def test_focus_view_toggles_and_is_reported(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "focus")
    await _open(app, pilot, session_id)
    page = app.screen
    assert page.focus_view is False
    assert page.toggle_focus_view() is True
    assert page.focus_view is True
    assert page.toggle_focus_view() is False


async def test_ctrl_o_detail_level_reaches_the_transcript(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "detail")
    await _open(app, pilot, session_id)
    page = app.screen
    app.detailed_transcript = True
    page.refresh_transcript()
    assert page._transcript.collapse_tools is False
    app.detailed_transcript = False
    page.refresh_transcript()
    assert page._transcript.collapse_tools is True


async def test_clear_transcript_hides_the_history_and_resets_the_signature(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "clear")
    await _open(app, pilot, session_id)
    page = app.screen
    page._seen_messages = 4
    page._last_signature = (4, "item_4")
    page._live_calls.add("tool_1")
    page.clear_transcript()
    assert page._hidden_messages == 4
    assert page._last_signature is None
    assert page._live_calls == set()
    assert page._transcript.render(80) == []


async def test_the_item_signature_skips_an_unchanged_log(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "signature")
    await _open(app, pilot, session_id)
    page = app.screen
    await page._update_transcript()
    signature = page._last_signature
    await page._update_transcript()
    assert page._last_signature == signature


# ── the running line ────────────────────────────────────────────────────


async def test_a_turn_starts_and_ends_the_running_line(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    session_id = await _session(runtime, "turn line")
    await _open(app, pilot, session_id)
    page = app.screen
    assert page._running_rows(100) == []

    page._start_turn(seed="hello")
    assert app.state.turn_running is True
    assert page._running_rows(100)
    page._paint_running_line(100)
    await pilot.pause()
    assert _static_text(page.query_one("#running-line", Static))

    page._end_turn()
    assert app.state.turn_running is False
    assert page._running_rows(100) == []
    page._paint_running_line(100)
    await pilot.pause()
    assert _static_text(page.query_one("#running-line", Static)) == ""


async def test_starting_a_turn_twice_keeps_the_first_clock(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "first clock")
    await _open(app, pilot, session_id)
    page = app.screen
    page._start_turn(seed="first")
    started = page._turn_started
    seed = page._turn_seed
    page._start_turn(seed="second")
    assert page._turn_started == started
    assert page._turn_seed == seed


async def test_the_turn_state_reports_thinking_then_thought(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "thinking")
    await _open(app, pilot, session_id)
    page = app.screen
    page._turn_thinking = True
    page._turn_thinking_since = None
    assert page._turn_state() == "thinking"
    page._live_calls = {"a"}
    assert page._turn_state().startswith("thinking")
    page._turn_thinking = False
    page._live_calls = set()
    page._turn_thought_seconds = 7.0
    assert page._turn_state() == "thought for 7s"
    page._turn_thought_seconds = 0.0
    page._live_calls = {"a"}
    assert page._turn_state() == "running 1 shell command"
    page._live_calls = {"a", "b"}
    assert page._turn_state() == "running 2 shell commands"
    page._live_calls = set()
    assert page._turn_state() == ""


async def test_the_turn_verb_is_stable_for_a_seed(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "verb")
    await _open(app, pilot, session_id)
    page = app.screen
    page._turn_seed = "a seed"
    first = page._turn_verb()
    assert first
    assert page._turn_verb() == first


async def test_repainting_the_animation_redraws_the_line(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "animation")
    await _open(app, pilot, session_id)
    page = app.screen
    page._start_turn(seed="animate me")
    page.repaint_animation()
    await pilot.pause()
    page._end_turn()


# ── the queue ──────────────────────────────────────────────────────────


async def test_the_queued_block_draws_the_users_prompts(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    session_id = await _session(runtime, "queued")
    await _open(app, pilot, session_id)
    page = app.screen
    page._queued = [{"prompt": "do it next"}]
    page._paint_queued_line(100)
    await pilot.pause()
    text = _static_text(page.query_one("#queued-line", Static))
    assert "do it next" in text
    page._queued = []
    page._paint_queued_line(100)
    assert _static_text(page.query_one("#queued-line", Static)) == ""


async def test_refreshing_the_queue_reaches_the_composer(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "queue refresh")
    await _open(app, pilot, session_id)
    await app.screen.refresh_queue()
    assert app.screen.composer is not None
    assert app.screen.composer.queued_count == 0


async def test_taking_back_queued_prompts_puts_them_above_the_draft(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "take back")
    await _open(app, pilot, session_id)
    page = app.screen
    composer = page.composer
    composer.set_text("my draft")
    # ``turn.take_back`` pops the newest row first, so the replies come back
    # newest-last and the block is re-ordered oldest-first above the draft.
    replies = [{"prompt": "newer"}, {"prompt": "older"}, {"prompt": ""}]

    async def request(request_type, payload=None, **kwargs):
        if request_type == "turn.take_back":
            return replies.pop(0)
        if request_type == "turn.queue":
            return {"queued": []}
        raise AssertionError(request_type)

    page.agt_app.runtime.request = request
    await page._take_back_queued()
    # Taken newest-last, inserted oldest-first above the draft.
    assert composer.text == "older\nnewer\nmy draft"


async def test_taking_back_into_an_empty_draft_needs_no_newline(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "take back empty")
    await _open(app, pilot, session_id)
    page = app.screen
    page.composer.set_text("")
    replies = [{"prompt": "only"}, {"prompt": ""}]

    async def request(request_type, payload=None, **kwargs):
        if request_type == "turn.take_back":
            return replies.pop(0)
        if request_type == "turn.queue":
            return {"queued": []}
        raise AssertionError(request_type)

    page.agt_app.runtime.request = request
    await page._take_back_queued()
    assert page.composer.text == "only"


async def test_a_failed_take_back_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "take back fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._take_back_queued()
    assert "take back failed" in app.state.notice.message


async def test_the_take_back_and_send_now_events_run_their_workers(tui, runtime):
    from agt.tui.components.composer import Composer

    app, pilot = tui
    session_id = await _session(runtime, "queue events")
    await _open(app, pilot, session_id)
    page = app.screen
    ran: list[str] = []

    async def take_back() -> None:
        ran.append("take-back")

    async def send_now() -> None:
        ran.append("send-now")

    page._take_back_queued = take_back  # type: ignore[method-assign]
    page._send_queued_now = send_now  # type: ignore[method-assign]
    page.on_composer_take_back_queued(Composer.TakeBackQueued())
    page.on_composer_send_queued_now(Composer.SendQueuedNow())
    for _ in range(4):
        await pilot.pause()
    assert ran == ["take-back", "send-now"]


async def test_a_failed_send_now_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "send now fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._send_queued_now()
    assert "send now failed" in app.state.notice.message


# ── sticky prompt and follow pill ───────────────────────────────────────


async def test_the_sticky_prompt_appears_only_when_the_prompt_scrolled_away(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    session_id = await _session(runtime, "sticky")
    await _open(app, pilot, session_id)
    page = app.screen
    sticky = page.query_one("#sticky-prompt", Static)

    page._update_sticky_prompt(None, 100)
    assert _static_text(sticky) == ""
    page._update_sticky_prompt((0, "   "), 100)
    assert _static_text(sticky) == ""

    # Fill the transcript so the viewport can scroll, then read from far down.
    for index in range(120):
        page._transcript.add_user(f"line {index}")
    page._redraw_transcript()
    await pilot.pause()
    view = page.query_one("#conversation")
    view.scroll_to(y=1000, animate=False)
    await pilot.pause()
    page._last_prompt = (0, "the first prompt")
    page._refresh_sticky_prompt()
    await pilot.pause()
    assert "the first prompt" in _static_text(sticky)


async def test_scrolling_up_pauses_following_and_draws_the_pill(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    session_id = await _session(runtime, "follow")
    await _open(app, pilot, session_id)
    page = app.screen
    for index in range(120):
        page._transcript.add_user(f"line {index}")
    page._redraw_transcript()
    await pilot.pause()
    assert page._following is True

    view = page.query_one("#conversation")
    view.scroll_to(y=0, animate=False)
    await pilot.pause()
    event = type("Event", (), {"stop": lambda self: None})()
    await page.on_conversation_scroll_scrolled(event)
    assert page._following is False

    pill = _static_text(page.query_one("#conversation-text", Static))
    assert "to jump to bottom" in pill or "jump" in pill.lower()

    page.action_jump_to_bottom()
    await pilot.pause()
    assert page._following is True
    assert page._new_since_pause == 0


async def test_a_scroll_to_the_bottom_clears_the_pause_counter(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "bottom")
    await _open(app, pilot, session_id)
    page = app.screen
    page._following = False
    page._new_since_pause = 3
    page._is_at_bottom = lambda: True  # type: ignore[method-assign]
    page._draw_follow_pill = lambda: None  # type: ignore[method-assign]
    page._refresh_sticky_prompt = lambda: None  # type: ignore[method-assign]
    event = type("Event", (), {"stop": lambda self: None})()
    await page.on_conversation_scroll_scrolled(event)
    assert page._new_since_pause == 0
    assert page._following is True


async def test_a_pill_too_wide_for_the_row_replaces_it(tui, runtime):
    from textual.widgets import Static

    app, pilot = tui
    session_id = await _session(runtime, "narrow")
    await _open(app, pilot, session_id)
    page = app.screen
    page._following = False
    page._paint_transcript([__import__("rich.text", fromlist=["Text"]).Text("row")], 1)
    await pilot.pause()
    assert _static_text(page.query_one("#conversation-text", Static))


# ── sending and shell mode ─────────────────────────────────────────────


async def test_a_submitted_prompt_is_delivered_and_echoed(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "send")
    await _open(app, pilot, session_id)
    page = app.screen
    delivered: list[tuple] = []

    async def deliver(agent_id, content, files=None):
        delivered.append((agent_id, content, files))
        return False

    page._deliver = deliver  # type: ignore[method-assign]
    await page._send_message("hello world")
    assert delivered and delivered[0][1] == "hello world"
    assert "hello world" in "\n".join(row.plain for row in page._transcript.render(100))


async def test_a_slash_command_is_settled_by_the_app(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "command")
    await _open(app, pilot, session_id)
    page = app.screen
    seen: list[str] = []

    async def record(text: str) -> None:
        seen.append(text)

    app.run_slash_command = record
    await page._send_message("/help")
    assert seen == ["/help"]


async def test_an_unknown_mention_names_nobody_and_sends_nothing(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "unknown mention")
    await _open(app, pilot, session_id)
    page = app.screen
    page._definitions = []
    delivered: list[tuple] = []

    async def deliver(agent_id, content, files=None):
        delivered.append((agent_id, content))
        return False

    page._deliver = deliver  # type: ignore[method-assign]
    await page._send_message("@nobody hello")
    assert delivered == []
    assert "no agent or definition named" in app.state.notice.message


async def test_a_mention_that_names_a_definition_spawns_it(tui, runtime, tmp_path):
    from tests.fixtures.conftest import make_git_workspace

    app, pilot = tui
    repo = make_git_workspace(tmp_path)
    definitions = repo / ".agt" / "agents"
    definitions.mkdir(parents=True)
    (definitions / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Reviews code\n---\nYou review.\n",
        encoding="utf-8",
    )
    await runtime.trust.trust(str(repo))
    session_id = await _session(runtime, "spawn mention", workspace_path=repo)
    await _open(app, pilot, session_id)
    page = app.screen
    assert any(row.get("name") == "reviewer" for row in page._definitions)
    delivered: list[tuple] = []

    async def deliver(agent_id, content, files=None):
        delivered.append((agent_id, content))
        return False

    page._deliver = deliver  # type: ignore[method-assign]
    await page._send_message("@reviewer look at this")
    assert delivered and delivered[0][1] == "look at this"
    assert app.state.notice.message.startswith("spawned reviewer")


async def test_a_failed_message_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "message fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._send_message("hello")
    assert "message failed" in app.state.notice.message


async def test_a_queued_prompt_is_not_echoed(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "queued prompt")
    await _open(app, pilot, session_id)
    page = app.screen

    async def deliver(agent_id, content, files=None):
        return True

    page._deliver = deliver  # type: ignore[method-assign]
    page.refresh_queue = _noop  # type: ignore[method-assign]
    await page._send_message("queued words")
    assert "queued words" not in "\n".join(row.plain for row in page._transcript.render(100))


async def _noop(*_args, **_kwargs):
    return None


async def test_delivering_a_prompt_starts_the_turn_and_records_the_suggestion(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "deliver")
    await _open(app, pilot, session_id)
    page = app.screen
    sent: list[dict] = []
    original = app.runtime.request

    async def request(request_type, payload=None, **kwargs):
        if request_type == "turn.submit":
            sent.append(payload)
            return {"turn": {"id": "turn_1", "queued": False}}
        return await original(request_type, payload, **kwargs)

    page.agt_app.runtime.request = request
    queued = await page._deliver("agent_1", "a prompt")
    assert queued is False
    assert sent[0]["prompt"] == "a prompt"
    assert page.composer.last_prompt == "a prompt"
    assert page._turn_started is not None
    page._end_turn()


async def test_a_queued_delivery_refreshes_the_queue(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "deliver queued")
    await _open(app, pilot, session_id)
    page = app.screen
    refreshed: list[bool] = []

    async def refresh() -> None:
        refreshed.append(True)

    page.refresh_queue = refresh  # type: ignore[method-assign]

    async def request(request_type, payload=None, **kwargs):
        if request_type == "turn.submit":
            return {"turn": {"id": "turn_1", "queued": True}}
        raise AssertionError(request_type)

    page.agt_app.runtime.request = request
    assert await page._deliver("agent_1", "queued prompt") is True
    assert refreshed == [True]
    page._end_turn()


async def test_an_empty_delivery_is_not_sent(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "deliver empty")
    await _open(app, pilot, session_id)
    assert await app.screen._deliver("agent_1", "   ") is False


async def test_a_shell_command_is_drawn_as_a_tool_row(tui, runtime, tmp_path):
    app, pilot = tui
    session_id = await _session(runtime, "shell")
    await _open(app, pilot, session_id)
    page = app.screen
    await page._run_shell("echo hello")
    text = "\n".join(row.plain for row in page._transcript.render(120))
    assert "echo hello" in text


async def test_an_empty_shell_command_does_nothing(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "shell empty")
    await _open(app, pilot, session_id)
    page = app.screen
    before = [row.plain for row in page._transcript.render(100)]
    await page._run_shell("   ")
    assert [row.plain for row in page._transcript.render(100)] == before


async def test_a_failed_shell_command_is_drawn_as_a_failed_row(tui, runtime, monkeypatch):
    app, pilot = tui
    session_id = await _session(runtime, "shell fails")
    await _open(app, pilot, session_id)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    app.detailed_transcript = True
    await app.screen._run_shell("false")
    text = "\n".join(row.plain for row in app.screen._transcript.render(120))
    assert "false" in text and "socket gone" in text


async def test_a_shell_submission_runs_the_shell_path(tui, runtime):
    from agt.tui.components.composer import Composer

    app, pilot = tui
    session_id = await _session(runtime, "shell submit")
    await _open(app, pilot, session_id)
    page = app.screen
    seen: list[str] = []

    async def record(command: str) -> None:
        seen.append(command)

    page._run_shell = record  # type: ignore[method-assign]
    page.on_composer_submitted(Composer.Submitted("ls", shell=True))
    for _ in range(4):
        await pilot.pause()
    assert seen == ["ls"]


# ── tool events ─────────────────────────────────────────────────────────


async def test_a_tool_start_then_completion_becomes_one_settled_row(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "tools")
    await _open(app, pilot, session_id)
    page = app.screen
    started = {
        "event_type": "tool.execution.started",
        "session_id": session_id,
        "payload": {"tool": "Read", "args": {"path": "src/x.py"}, "execution_id": "ex_1"},
    }
    assert page._absorb_tool_event(started) is True
    assert "ex_1" in page._live_calls
    # A retried start must not draw the call twice.
    assert page._absorb_tool_event(started) is False

    completed = {
        "event_type": "tool.execution.completed",
        "session_id": session_id,
        "payload": {
            "tool": "Read",
            "execution_id": "ex_1",
            "duration_ms": 12,
            "output_lines": ["one", "two"],
        },
    }
    assert page._absorb_tool_event(completed) is True
    assert "ex_1" not in page._live_calls


async def test_a_completion_without_a_start_still_draws_a_row(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "late completion")
    await _open(app, pilot, session_id)
    completed = {
        "event_type": "tool.execution.completed",
        "session_id": session_id,
        "payload": {"tool": "Bash", "args": {"command": "ls"}, "execution_id": "ex_late"},
    }
    assert app.screen._absorb_tool_event(completed) is True
    app.detailed_transcript = True
    app.screen._redraw_transcript()
    text = "\n".join(row.plain for row in app.screen._transcript.render(120))
    assert "Bash" in text


async def test_a_failed_tool_carries_its_error(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "failed tool")
    await _open(app, pilot, session_id)
    failed = {
        "event_type": "tool.execution.failed",
        "session_id": session_id,
        "payload": {"tool": "Bash", "args": "not a dict", "error": "boom", "execution_id": "ex_2"},
    }
    assert app.screen._absorb_tool_event(failed) is True
    app.detailed_transcript = True
    app.screen._redraw_transcript()
    text = "\n".join(row.plain for row in app.screen._transcript.render(120))
    assert "boom" in text


async def test_a_non_tool_event_is_not_absorbed(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "not a tool")
    await _open(app, pilot, session_id)
    assert app.screen._absorb_tool_event({"event_type": "agent.message", "payload": {}}) is False


# ── the permission prompt ──────────────────────────────────────────────


async def test_a_pending_request_takes_the_composers_place_then_gives_it_back(tui, runtime):
    from agt.tui.components.composer import Composer
    from agt.tui.permission_prompt_widget import PermissionPrompt

    app, pilot = tui
    session_id = await _session(runtime, "prompt")
    await _open(app, pilot, session_id)
    page = app.screen
    request = {
        "id": "perm_live",
        "session_id": session_id,
        "agent_id": "agent-main",
        "category": "shell",
        "operation": "Bash",
        "args": {"command": "make test"},
        "reason": "Bash requested",
    }
    page.store.approvals["perm_live"] = request
    page._sync_permission_prompt({"event_type": "permission.requested"})
    await pilot.pause()
    prompt = page.query_one("#permission-prompt", PermissionPrompt)
    composer = page.query_one("#session-composer", Composer)
    assert prompt.visible
    assert composer.has_class("hidden-by-prompt")

    page.store.approvals.pop("perm_live")
    page._sync_permission_prompt({"event_type": "permission.approved"})
    await pilot.pause()
    assert not prompt.visible
    assert not composer.has_class("hidden-by-prompt")


async def test_a_cancelled_prompt_restores_the_composer(tui, runtime):
    from agt.tui.components.composer import Composer

    app, pilot = tui
    session_id = await _session(runtime, "prompt cancel")
    await _open(app, pilot, session_id)
    page = app.screen
    page._sync_composer_visibility(False)
    page.on_permission_prompt_cancelled(None)
    assert not page.query_one("#session-composer", Composer).has_class("hidden-by-prompt")


# ── plan events ────────────────────────────────────────────────────────


async def test_a_proposed_plan_opens_the_dialog_once(tui, runtime):
    from agt.tui.components.plan_dialog import PlanDialog

    app, pilot = tui
    session_id = await _session(runtime, "plan dialog")
    await _open(app, pilot, session_id)
    page = app.screen
    envelope = {
        "event_type": "session.plan_proposed",
        "session_id": session_id,
        "payload": {"plan": "1. do the thing", "request_id": "req_1"},
    }
    page._sync_plan(envelope)
    await pilot.pause()
    assert isinstance(app.screen, PlanDialog)
    assert page._plan_dialog_request == "req_1"
    # A second event for the same request must not stack a second dialog.
    page._sync_plan(envelope)
    await pilot.pause()
    assert isinstance(app.screen, PlanDialog)
    app.pop_screen()
    await pilot.pause()


async def test_editing_a_plan_uses_the_apps_editor_hook(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "plan edit")
    await _open(app, pilot, session_id)
    page = app.screen
    seen: list[str] = []

    async def edit(session_id_: str) -> None:
        seen.append(session_id_)

    app.edit_session_plan = edit
    page._edit_plan()
    for _ in range(4):
        await pilot.pause()
    assert seen == [session_id]


async def test_editing_a_plan_without_an_editor_hook_is_reported(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "plan no editor")
    await _open(app, pilot, session_id)
    app.edit_session_plan = None
    app.screen._edit_plan()
    assert "no editor available" in app.state.notice.message


# ── navigation and the interrupt ───────────────────────────────────────


async def test_the_page_keys_navigate_to_agents_tasks_and_approvals(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "navigate")
    await _open(app, pilot, session_id)

    app.screen.action_goto_agents()
    for _ in range(5):
        await pilot.pause()
    assert app.screen.page_name == "agents"

    await _open(app, pilot, session_id)
    app.screen.action_goto_tasks()
    for _ in range(5):
        await pilot.pause()
    assert app.screen.page_name == "tasks"

    await _open(app, pilot, session_id)
    app.screen.action_goto_approvals()
    for _ in range(5):
        await pilot.pause()
    assert app.screen.page_name == "approvals"


async def test_the_interrupt_action_reaches_the_root_agent(tui, runtime):
    app, pilot = tui
    session_id = await _session(runtime, "interrupt")
    await _open(app, pilot, session_id)
    app.screen.action_interrupt()
    for _ in range(6):
        await pilot.pause()
    notice = app.state.notice
    assert notice is not None
    assert "interrupt" in notice.message
