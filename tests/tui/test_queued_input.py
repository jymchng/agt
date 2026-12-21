"""The queued-prompt UI (COMP-28): rows, placeholder, take-back, send-now.

A prompt submitted while a turn runs is queued in the daemon. Claude Code shows
it above the spinner with ``⎿ Queued · ctrl+x ctrl+s to send now`` and turns the
empty prompt's placeholder into ``Press up to edit queued messages``. These
tests pin each half against the real app and the real runtime.
"""

from __future__ import annotations

from agt.tui.components.composer import Composer
from agt.tui.items import fill_transcript
from agt.tui.transcript import QUEUE_HINT, Transcript, queued_rows
from tests.fixtures.conftest import wait_for


def test_queued_rows_echo_the_prompts_and_one_hint() -> None:
    rows = [row.plain for row in queued_rows([{"prompt": "first"}, {"prompt": "second line"}], 60)]
    assert rows[0].startswith("❯ first")
    assert rows[1].startswith("  second line")
    assert rows[2].strip() == f"⎿ {QUEUE_HINT}"
    assert len(rows) == 3, "one hint for the whole block"


def test_queued_rows_wrap_long_prompts_under_the_pointer() -> None:
    rows = [row.plain for row in queued_rows([{"prompt": "word " * 40}], 30)]
    assert all(len(row) <= 30 for row in rows)
    assert rows[0].startswith("❯ ")
    assert all(row.startswith("  ") for row in rows[1:-1])
    assert rows[-1].strip().startswith("⎿")


def test_an_empty_queue_draws_nothing() -> None:
    assert queued_rows([], 80) == []


def test_daemon_delivered_input_is_not_drawn_as_a_user_prompt() -> None:
    """Only the user's own prompts enter the transcript (COMP-28)."""
    items = [
        {"id": "1", "kind": "user", "role": "user", "content": "typed", "payload": {"source": "user"}, "seq": 1},
        {"id": "2", "kind": "assistant", "role": "assistant", "content": "answer", "payload": {}, "seq": 2},
        {"id": "3", "kind": "user", "role": "user", "content": "notice", "payload": {"queued_command": True}, "seq": 3},
        {"id": "4", "kind": "user", "role": "user", "content": "steered", "payload": {"source": "steer"}, "seq": 4},
        {"id": "5", "kind": "user", "role": "user", "content": "plain", "payload": {}, "seq": 5},
    ]
    transcript = Transcript()
    fill_transcript(transcript, items, agents={})
    said = [entry.text for entry in transcript.entries if entry.kind == "user"]
    assert said == ["typed", "plain"]


async def _open_session(app, pilot, runtime, name: str = "queued"):
    created = await runtime.sessions.create(name)
    await app.navigator.navigate("session", session_id=created["id"])
    for _ in range(6):
        await pilot.pause()
    return created["id"], app.screen


async def _queue(runtime, page, prompt: str = "queued prompt") -> None:
    await runtime.turn_store.enqueue(session_id=page.session_id, prompt=prompt)
    await page.refresh_queue()


async def test_a_queued_prompt_is_drawn_and_changes_the_placeholder(tui_app, runtime):
    app, pilot = tui_app
    _session_id, page = await _open_session(app, pilot, runtime)
    composer = page.query_one("#session-composer", Composer)
    area = composer.query_one("#composer-input")
    assert area.placeholder != "Press up to edit queued messages"

    await _queue(runtime, page, "when finished, print the branch name")
    for _ in range(4):
        await pilot.pause()

    drawn = str(page.query_one("#queued-line").render())
    assert "❯ when finished, print the branch name" in drawn
    assert "Queued · ctrl+x ctrl+s to send now" in drawn
    assert area.placeholder == "Press up to edit queued messages"


async def test_up_takes_the_queued_prompt_back_into_the_draft(tui_app, runtime):
    app, pilot = tui_app
    _session_id, page = await _open_session(app, pilot, runtime)
    composer = page.query_one("#session-composer", Composer)
    await _queue(runtime, page, "edit me")
    composer.focus_input()
    await pilot.press("up")
    for _ in range(8):
        await pilot.pause()
    assert composer.text == "edit me"
    assert str(page.query_one("#queued-line").render()) == ""
    assert await runtime.turn_store.queued_count(page.session_id, source="user") == 0


async def test_up_does_not_take_back_a_daemons_own_queued_input(tui_app, runtime):
    app, pilot = tui_app
    _session_id, page = await _open_session(app, pilot, runtime)
    composer = page.query_one("#session-composer", Composer)
    await runtime.turn_store.enqueue(
        session_id=page.session_id, prompt="a monitor notice", source="monitor"
    )
    await page.refresh_queue()
    composer.focus_input()
    await pilot.press("up")
    for _ in range(6):
        await pilot.pause()
    assert composer.text == ""
    assert await runtime.turn_store.queued_count(page.session_id) == 1


async def test_ctrl_x_ctrl_s_sends_the_queue_now(tui_app, runtime, monkeypatch):
    app, pilot = tui_app
    _session_id, page = await _open_session(app, pilot, runtime)
    await _queue(runtime, page, "send me now")
    monkeypatch.setattr(runtime.turn_engine, "is_running", lambda _session_id: True)
    composer = page.query_one("#session-composer", Composer)
    composer.focus_input()
    await pilot.press("ctrl+x")
    await pilot.press("ctrl+s")

    async def one_pending() -> bool:
        rows = await runtime.db.fetch_all(
            "SELECT id FROM pending_inputs WHERE session_id = ? AND delivered_at IS NULL",
            (page.session_id,),
        )
        return len(rows) == 1

    await wait_for(one_pending, timeout=10)
    left = await runtime.turn_store.queued(page.session_id)
    assert left == [], "the sent prompt left the queue"


async def test_up_moves_every_queued_prompt_above_the_draft(tui_app, runtime):
    """COMP-29: all of them, oldest first, above what was already typed."""
    app, pilot = tui_app
    _session_id, page = await _open_session(app, pilot, runtime)
    composer = page.query_one("#session-composer", Composer)
    await _queue(runtime, page, "older")
    await _queue(runtime, page, "newer")
    composer.set_text("my draft")
    composer.focus_input()
    await pilot.press("up")
    for _ in range(10):
        await pilot.pause()
    assert composer.text == "older\nnewer\nmy draft"
    assert await runtime.turn_store.queued_count(page.session_id, source="user") == 0


async def test_ctrl_enter_sends_the_queue_when_the_draft_is_empty(tui_app, runtime, monkeypatch):
    """COMP-30: Ctrl+Enter on an empty draft is send-now, not an empty submit."""
    app, pilot = tui_app
    _session_id, page = await _open_session(app, pilot, runtime)
    await _queue(runtime, page, "send with enter")
    monkeypatch.setattr(runtime.turn_engine, "is_running", lambda _session_id: True)
    composer = page.query_one("#session-composer", Composer)
    composer.focus_input()
    await pilot.press("ctrl+enter")

    async def one_pending() -> bool:
        rows = await runtime.db.fetch_all(
            "SELECT id FROM pending_inputs WHERE session_id = ? AND delivered_at IS NULL",
            (page.session_id,),
        )
        return len(rows) == 1

    await wait_for(one_pending, timeout=10)
    assert await runtime.turn_store.queued(page.session_id) == []
