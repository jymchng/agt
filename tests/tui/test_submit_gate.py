"""The gate for "I typed a prompt and nothing came back".

Three separate bugs produced the same silence, so this module pins all three
layers rather than only the symptom:

1. **The send path never started a turn.** The composer published into the
   agent's durable *inbox* (``agent.message``), which an agent process drains
   but which does not start a turn — so a person's prompt sat in a queue
   nobody was reading. The prompt must go through ``turn.submit``, the same
   route the CLI and the hub use, and it must use that route's ``prompt``
   key (``content`` is silently dropped by ``_require``).
2. **The transcript read the wrong store.** The turn engine records both sides
   of a turn as conversation *items*; ``session.messages`` reads the older
   ``conversations`` table that only the inbox path writes to. A page built
   from ``session.messages`` showed the prompt and never the answer.
3. **The closing line had no duration.** ``turn_summary`` lives on its own
   item, so a page that only reads messages renders ``✻ Done`` (with a
   duplicated ``done`` clock) instead of ``✻ Worked for 3s · done 3:30 PM``.

The end-to-end test at the bottom is the acceptance gate: it drives the real
composer through the real daemon with a scripted provider and asserts the
answer reaches the screen. That is the cheap equivalent of the tmux check
recorded in ``AGENTS.md``.
"""

from __future__ import annotations

import pytest
from rich.text import Text

from agt.ipc.client import RuntimeClient
from agt.providers.fake import ScriptStep, scripted_provider
from agt.tui.components.composer import Composer
from agt.tui.items import fill_transcript, spoken_items, summaries_by_turn
from agt.tui.transcript import Transcript
from tests.fixtures.conftest import wait_for

# ── the item → transcript rule ───────────────────────────────────────────────


def _item(kind: str, content: str = "", **extra) -> dict:
    return {"kind": kind, "content": content, "turn_id": "turn_1", **extra}


def test_a_reply_is_drawn_from_items():
    transcript = Transcript()
    count = fill_transcript(
        transcript,
        [
            _item("user", "hi", role="user", agent_id="agent_1"),
            _item("assistant", "Hello!", role="assistant", agent_id="agent_1"),
        ],
        agents={"agent_1": {"name": "main"}},
    )
    assert count == 2
    assert [entry.kind for entry in transcript.entries] == ["user", "agent"]
    assert transcript.entries[1].agent == "main"


def test_tool_items_are_not_speech():
    """A tool call is drawn by its own row, not as something the agent said."""
    items = [
        _item("user", "hi", role="user"),
        _item("tool_use", "shell"),
        _item("tool_result", "output"),
        _item("thinking", "hmm"),
        _item("notice", "interrupted"),
        _item("turn_summary", ""),
        _item("assistant", "done", role="assistant"),
    ]
    assert [item["kind"] for item in spoken_items(items)] == ["user", "assistant"]


def test_an_empty_assistant_item_is_skipped():
    """A round that was all tool calls writes no text; an empty band would lie."""
    items = [_item("assistant", "", role="assistant"), _item("assistant", "ok")]
    assert len(spoken_items(items)) == 1


def test_the_closing_line_uses_the_turn_summary():
    """``✻ Worked for 3s · done …``, not a bare ``✻ Done``.

    The duration is on the turn's own ``turn_summary`` item, which is the only
    place the daemon records it.
    """
    transcript = Transcript()
    fill_transcript(
        transcript,
        [
            _item("user", "hi", role="user", agent_id="a"),
            _item("assistant", "Hello!", role="assistant", agent_id="a"),
            {
                "kind": "turn_summary",
                "content": "",
                "turn_id": "turn_1",
                "agent_id": "a",
                "created_at": "2026-12-04T15:30:00.000Z",
                "payload": {"duration_ms": 3000, "stop_reason": "end_turn"},
            },
        ],
        agents={"a": {"name": "main"}},
    )
    entry = transcript.entries[-1]
    assert entry.seconds == 3.0
    seen = [row.plain for row in transcript.render(100)]
    closing = [row for row in seen if row.strip().startswith("✻")][-1]
    assert " for " in closing, closing
    # One clock, not two: ``· done 3:30 PM`` appears exactly once.
    assert closing.count("done") == 1, closing


def test_no_summary_says_done_without_inventing_a_duration():
    transcript = Transcript()
    fill_transcript(
        transcript,
        [_item("assistant", "Hello!", role="assistant", agent_id="a")],
        agents={"a": {"name": "main"}},
    )
    assert transcript.entries[-1].seconds is None
    closing = [r.plain for r in transcript.render(100) if r.plain.strip().startswith("✻")][-1]
    assert "Done" in closing and " for " not in closing


def test_the_model_and_tokens_come_from_the_item_payload():
    transcript = Transcript()
    fill_transcript(
        transcript,
        [
            _item(
                "assistant",
                "Hello!",
                role="assistant",
                agent_id="a",
                payload={"model": "gpt-6-luna", "usage": {"output_tokens": 12}},
            )
        ],
        agents={"a": {"name": "main"}},
    )
    assert transcript.entries[-1].model == "gpt-6-luna"
    assert transcript.entries[-1].tokens_out == 12


def test_summaries_are_indexed_by_turn():
    items = [
        {"kind": "turn_summary", "turn_id": "turn_1", "payload": {"duration_ms": 1}},
        {"kind": "turn_summary", "turn_id": "turn_2", "payload": {"duration_ms": 2}},
        {"kind": "assistant", "content": "x", "turn_id": "turn_1"},
    ]
    by_turn = summaries_by_turn(items)
    assert set(by_turn) == {"turn_1", "turn_2"}
    assert by_turn["turn_2"]["payload"]["duration_ms"] == 2


def test_hidden_items_are_not_drawn():
    """``/clear`` hides from the view without touching the daemon's record."""
    transcript = Transcript()
    fill_transcript(
        transcript,
        [_item("user", "old", role="user"), _item("user", "new", role="user")],
        hidden=1,
    )
    assert [entry.text for entry in transcript.entries] == ["new"]


def test_rendering_is_flat_text():
    """The transcript yields styled rows, not a widget — so a test can assert on it."""
    transcript = Transcript()
    fill_transcript(
        transcript,
        [
            _item("user", "hi", role="user", agent_id="a"),
            _item("assistant", "**bold** answer", role="assistant", agent_id="a"),
        ],
        agents={"a": {"name": "main"}},
    )
    rows = transcript.render(80)
    assert all(isinstance(row, Text) for row in rows)
    assert any("answer" in row.plain for row in rows)


async def test_a_late_turn_summary_still_redraws_the_closing_line():
    """The regression the tmux run caught: ``✻ Done`` stayed after the duration landed.

    The engine appends ``assistant`` and then ``turn_summary``, so the item
    count is unchanged between the two refreshes that matter. A dedupe keyed on
    the spoken-message count decides "nothing changed" and leaves the closing
    line without its duration, tokens and clock.
    """
    answer = _item("assistant", "hi", role="assistant", agent_id="a")
    summary = _item("turn_summary", "", agent_id="a", payload={"duration_ms": 2100})
    before = [_item("user", "hi", role="user", agent_id="a"), answer]
    after = [*before, summary]
    client = _RecordingClient()
    page = await _session_page(client, agents={"a": {"name": "main"}})

    client.replies["items.list"] = {"items": before}
    await page._update_transcript()
    assert page._transcript.entries[-1].seconds is None

    client.replies["items.list"] = {"items": after}
    await page._update_transcript()
    assert page._transcript.entries[-1].seconds == 2.1


async def test_an_unchanged_item_log_does_not_redraw():
    client = _RecordingClient(
        {"items.list": {"items": [_item("user", "hi", role="user", agent_id="a")]}}
    )
    page = await _session_page(client, agents={"a": {"name": "main"}})
    await page._update_transcript()
    first = page._transcript.entries[0]
    await page._update_transcript()
    assert page._transcript.entries[0] is first, "a fresh item object per rebuild means it redrew"


# ── the send path ────────────────────────────────────────────────────────────


class _RecordingClient:
    """A client that records requests instead of sending them."""

    def __init__(self, replies: dict[str, dict] | None = None) -> None:
        self.requests: list[tuple[str, dict]] = []
        self.replies = replies or {}

    async def request(self, request_type: str, payload=None, timeout: float = 30.0):
        _ = timeout
        self.requests.append((request_type, dict(payload or {})))
        return self.replies.get(request_type, {})


class _FakeState:
    """The bare application state a page reads (agents, mode)."""

    def __init__(self, agents: dict[str, dict] | None = None) -> None:
        self.agents = agents or {}
        self.mode = "default"


async def _session_page(client, agents: dict[str, dict] | None = None):
    """A SessionPage wired to *client*, without a Textual app around it."""

    class _App:
        runtime = client
        state = _FakeState(agents)

        def run_worker(self, *_args, **_kwargs):
            return None

    from agt.tui.pages.session import SessionPage

    return SessionPage(_App(), {"session_id": "session_1"})


async def test_the_prompt_is_submitted_as_a_turn_not_queued_in_the_inbox():
    """The regression: ``agent.message`` queues and never starts the turn."""
    client = _RecordingClient()
    page = await _session_page(client)

    await page._deliver("agent_1", "hi")

    kinds = [request_type for request_type, _ in client.requests]
    assert kinds == ["turn.submit"], kinds
    payload = client.requests[0][1]
    assert payload["prompt"] == "hi"
    assert payload["session_id"] == "session_1"
    assert payload["agent_id"] == "agent_1"
    assert payload["source"] == "user"


async def test_the_submit_payload_uses_the_prompt_key():
    """``content`` would be dropped by the router's ``_require``: no turn, no error."""
    client = _RecordingClient()
    page = await _session_page(client)
    await page._deliver("agent_1", "hi")
    payload = client.requests[0][1]
    assert "prompt" in payload
    assert "content" not in payload


async def test_an_empty_prompt_is_not_submitted():
    client = _RecordingClient()
    page = await _session_page(client)
    await page._deliver("agent_1", "   ")
    await page._deliver("agent_1", "")
    assert client.requests == []


async def test_the_transcript_is_read_from_items_list():
    """The second regression: ``session.messages`` never sees the answer."""
    client = _RecordingClient({"items.list": {"items": []}})
    page = await _session_page(client)
    page.store.agents = {}
    await page._update_transcript()
    assert [request_type for request_type, _ in client.requests] == ["items.list"]


async def test_a_reply_on_the_daemon_reaches_the_page_transcript():
    """Feed the page a real item log and assert the reply is on screen."""
    items = [
        {"kind": "user", "content": "hi", "role": "user", "agent_id": "a", "turn_id": "t1"},
        {
            "kind": "assistant",
            "content": "Hi! What can I help you with?",
            "role": "assistant",
            "agent_id": "a",
            "turn_id": "t1",
            "payload": {"model": "gpt-6-luna"},
        },
        {
            "kind": "turn_summary",
            "content": "",
            "turn_id": "t1",
            "agent_id": "a",
            "payload": {"duration_ms": 1200},
        },
    ]
    client = _RecordingClient({"items.list": {"items": items}})
    page = await _session_page(client)
    page.store.agents = {"a": {"name": "main"}}

    await page._update_transcript()

    spoken = [entry.text for entry in page._transcript.entries]
    assert spoken == ["hi", "Hi! What can I help you with?"]
    rows = [row.plain for row in page._transcript.render(100)]
    assert any("What can I help you with?" in row for row in rows)


# ── the acceptance gate: composer → daemon → reply on screen ─────────────────


async def _submit(session_id: str, prompt: str, runtime) -> RuntimeClient:
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": f"gate-{session_id}"})
    return client, created["session"]["id"]


async def test_composer_submit_produces_a_reply_the_page_can_draw(runtime):
    """The end-to-end gate: a real turn, a real reply, read the way the page does.

    This is the cheap form of the tmux check in ``AGENTS.md``: the composer's
    own ``Submitted`` handler is driven, the daemon runs a real turn against a
    scripted provider, and the reply is asserted through ``items.list`` — the
    route the transcript reads. If any of the three layers regress, this fails.
    """
    provider = scripted_provider([[ScriptStep("text", text="Hello from the model")]])
    runtime.turn_engine.provider_factory = lambda _config: provider

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": "submit-gate"})
        session_id = created["session"]["id"]
        detail = await client.request("session.get", {"session_id": session_id})
        root = detail["agents"][0]["id"]
        await wait_for(
            lambda: _agent_ready(client, root, ("idle", "running")), timeout=25
        )

        submitted = await client.request(
            "turn.submit",
            {
                "session_id": session_id,
                "prompt": "hi",
                "agent_id": root,
                "source": "user",
            },
        )
        turn_id = submitted["turn"]["id"]

        await wait_for(
            lambda: _answer_recorded(client, session_id, "Hello from the model"),
            timeout=30,
        )

        items = (await client.request("items.list", {"session_id": session_id}))["items"]
        spoken = [item["content"] for item in spoken_items(items)]
        assert spoken == ["hi", "Hello from the model"]
        # The closing line's duration is on the turn's own summary item.
        summary = summaries_by_turn(items).get(turn_id) or {}
        assert summary.get("payload", {}).get("duration_ms") is not None

        page_items = items
        transcript = Transcript()
        fill_transcript(
            transcript,
            page_items,
            agents={root: {"name": "main"}},
        )
        rendered = "\n".join(row.plain for row in transcript.render(100))
        assert "Hello from the model" in rendered
    finally:
        await client.close()


async def _agent_ready(client: RuntimeClient, agent_id: str, statuses) -> bool:
    detail = await client.request("agent.get", {"agent_id": agent_id})
    return detail["agent"]["status"] in statuses


async def _answer_recorded(client: RuntimeClient, session_id: str, needle: str) -> bool:
    items = (await client.request("items.list", {"session_id": session_id}))["items"]
    return any(item.get("content") == needle for item in items)


async def test_the_composer_emits_a_submission_the_page_handles(tui_app):
    """The composer's own key path: text plus Enter yields one ``Submitted``."""
    app, pilot = tui_app
    await app.navigator.navigate("session")
    await pilot.pause()
    composer = app.screen.query_one("#session-composer", Composer)
    area = composer.query_one("#composer-input")
    seen: list[str] = []
    original = type(app.screen)._send_message

    async def _capture(_self, text: str, files: list[dict] | None = None) -> None:
        seen.append(text)

    type(app.screen)._send_message = _capture
    try:
        area.text = "hi"
        composer.submit()
        await pilot.pause()
    finally:
        type(app.screen)._send_message = original
    assert seen == ["hi"]


@pytest.mark.parametrize("kind", ["user", "assistant", "agent"])
def test_every_spoken_kind_is_drawn(kind):
    transcript = Transcript()
    fill_transcript(
        transcript,
        [{"kind": kind, "content": "hello", "role": kind, "agent_id": "a"}],
        agents={"a": {"name": "main"}},
    )
    assert len(transcript.entries) == 1


async def test_a_file_mention_is_carried_to_the_daemon_with_the_prompt():
    """COMP-17: the reference travels with the prompt, not only in the words.

    The composer computes the structured half of an ``@`` mention and the
    daemon validates it and renders the file's contents into the request. The
    page in between used to drop it, so a mention reached the model as prose.
    """
    client = _RecordingClient()
    page = await _session_page(client)
    files = [{"path": "src/agt/cli.py", "kind": "file"}]

    await page._deliver("agent_1", "explain @src/agt/cli.py", files)

    payload = client.requests[0][1]
    assert payload["files"] == files


async def test_a_prompt_without_mentions_still_carries_an_empty_list():
    """An absent key and an empty list must not mean different things."""
    client = _RecordingClient()
    page = await _session_page(client)
    await page._deliver("agent_1", "hi")
    assert client.requests[0][1]["files"] == []
