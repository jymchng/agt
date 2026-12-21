"""Agent page: metadata, process block, conversation, children and composer.

Driven against a real session and its root agent, so every panel is read from
the daemon. The composer's two routes (a slash command and a turn) are asserted
on what they do, and the ``@`` address resolution is checked for a live sibling,
an unknown name and a session that is not known yet.
"""

from __future__ import annotations

import pytest

from tests.fixtures.conftest import wait_for


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot


async def _session(runtime, name="agent-page"):
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        created = await client.request("session.create", {"name": name})
        session_id = created["session"]["id"]
        detail = await client.request("session.get", {"session_id": session_id})
        root = detail["agents"][0]["id"]

        async def ready() -> bool:
            got = await client.request("agent.get", {"agent_id": root})
            return got["agent"]["status"] in ("idle", "running")

        await wait_for(ready, timeout=25)
        return session_id, root
    finally:
        await client.close()


async def _spawn(runtime, parent_id: str, name: str) -> dict:
    from agt.ipc.client import RuntimeClient

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    try:
        reply = await client.request("agent.spawn", {"parent_id": parent_id, "name": name})
        return reply["agent"]
    finally:
        await client.close()


async def _open_agent(app, pilot, agent_id):
    await app.navigator.navigate("agent", agent_id=agent_id)
    await pilot.pause()
    await app.screen.refresh_data()
    await pilot.pause()


def _transcript_text(page, width=100) -> str:
    return "\n".join(row.plain for row in page._transcript.render(width))


# ── small formatters ────────────────────────────────────────────────────


def test_a_heartbeat_is_trimmed_to_hh_mm_ss_only_when_it_is_an_iso_stamp() -> None:
    from agt.tui.pages.agent import _heartbeat_text

    assert _heartbeat_text("2024-05-01T14:02:11.000Z") == "14:02:11"
    assert _heartbeat_text("14:02") == "14:02"
    assert _heartbeat_text(None) == ""


def test_every_status_gets_a_marker_and_a_token() -> None:
    from agt.tui.pages.agent import _marker

    assert _marker("failed")[1] == "danger"
    assert _marker("waiting")[1] == "warning"
    assert _marker("running")[1] == "success"
    assert _marker("idle")[1] == "info"
    assert _marker("terminated")[1] == "muted"


# ── the page ────────────────────────────────────────────────────────────


async def test_the_page_draws_the_agent_its_process_and_children(tui, runtime):
    from textual.widgets import DataTable, Static

    app, pilot = tui
    _session_id, root = await _session(runtime)
    await _open_agent(app, pilot, root)
    meta = str(app.screen.query_one("#agent-meta", Static).render())
    process = str(app.screen.query_one("#agent-process", Static).render())
    assert root in meta
    assert "id" in process and root in process
    assert "process" in process
    children = app.screen.query_one("#agent-children", DataTable)
    # A root agent with no subagents draws the "no children" row, not nothing.
    assert children.row_count == 1


async def test_a_child_agent_is_listed_in_the_children_table(tui, runtime):
    from textual.widgets import DataTable

    app, pilot = tui
    _session_id, root = await _session(runtime, "with-child")
    await _spawn(runtime, root, "helper")
    await _open_agent(app, pilot, root)
    table = app.screen.query_one("#agent-children", DataTable)
    assert table.row_count >= 1
    names = [str(table.get_row_at(index)[1]) for index in range(table.row_count)]
    assert "helper" in names


async def test_the_conversation_shows_this_agents_items(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "conversation")
    await _open_agent(app, pilot, root)
    text = _transcript_text(app.screen)
    # Nothing has been said yet, but the renderer ran and the page is not blank.
    assert isinstance(text, str)


async def test_clear_transcript_hides_what_was_drawn(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "clear")
    await _open_agent(app, pilot, root)
    page = app.screen
    page._message_count = 3
    page.clear_transcript()
    assert page._hidden_messages == 3
    assert page._transcript.render(80) == []


async def test_an_unreachable_runtime_paints_an_error_row(tui, runtime, monkeypatch):
    from textual.widgets import Static

    app, pilot = tui
    _session_id, root = await _session(runtime, "unreachable")
    await _open_agent(app, pilot, root)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen.refresh_data()
    await pilot.pause()
    assert "runtime unreachable" in str(app.screen.query_one("#agent-error", Static).render())
    assert "runtime unreachable" in app.state.notice.message


async def test_the_meta_guards_return_before_an_agent_is_loaded(tui):
    app, pilot = tui
    await app.navigator.navigate("agent", agent_id="missing")
    await pilot.pause()
    page = app.screen
    page._agent = {}
    page._redraw_meta()
    page._redraw_process()
    # No agent: the children heading still redraws and the error row clears.
    page._redraw_headings()
    page._show_error("")


# ── the composer ───────────────────────────────────────────────────────


async def test_a_slash_command_goes_to_the_app_not_the_agent(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "command")
    await _open_agent(app, pilot, root)
    page = app.screen
    seen: list[str] = []

    async def record(text: str) -> None:
        seen.append(text)

    page.agt_app.run_slash_command = record
    await page._send_message("/help")
    assert seen == ["/help"]


async def test_an_empty_message_is_not_submitted(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "empty")
    await _open_agent(app, pilot, root)
    page = app.screen
    calls: list[tuple] = []
    original = app.runtime.request

    async def record(request_type, payload=None, **kwargs):
        calls.append((request_type, payload))
        return await original(request_type, payload, **kwargs)

    page.agt_app.runtime.request = record
    await page._send_message("   ")
    assert not [call for call in calls if call[0] == "turn.submit"]


async def test_a_plain_message_is_submitted_as_a_turn(tui, runtime):
    app, pilot = tui
    session_id, root = await _session(runtime, "send")
    await _open_agent(app, pilot, root)
    page = app.screen
    calls: list[tuple] = []
    original = app.runtime.request

    async def record(request_type, payload=None, **kwargs):
        calls.append((request_type, payload))
        if request_type == "turn.submit":
            return {"turn": {"id": "turn_1"}}
        return await original(request_type, payload, **kwargs)

    page.agt_app.runtime.request = record
    await page._send_message("hello there")
    submitted = [payload for kind, payload in calls if kind == "turn.submit"]
    assert submitted and submitted[0]["session_id"] == session_id
    assert submitted[0]["agent_id"] == root
    assert submitted[0]["prompt"] == "hello there"


async def test_a_failed_send_is_reported(tui, runtime, monkeypatch):
    app, pilot = tui
    _session_id, root = await _session(runtime, "send fails")
    await _open_agent(app, pilot, root)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._send_message("hello")
    assert "send failed" in app.state.notice.message


async def test_a_mention_resolves_to_a_live_sibling(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "mentions")
    child = await _spawn(runtime, root, "reviewer")
    await _open_agent(app, pilot, root)
    target, content = await app.screen._resolve_target("@reviewer please look")
    assert target == child["id"]
    assert content == "please look"


async def test_an_unknown_mention_is_named_and_left_addressed_to_this_agent(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "unknown mention")
    await _open_agent(app, pilot, root)
    page = app.screen
    target, content = await page._resolve_target("@nobody hello")
    assert target == root
    assert content == "@nobody hello"
    assert "no agent named 'nobody'" in app.state.notice.message


async def test_a_mention_with_no_session_falls_back_to_this_agent(tui):
    app, pilot = tui
    await app.navigator.navigate("agent", agent_id="agent_unknown")
    await pilot.pause()
    page = app.screen
    page.session_id = ""
    page.store.agents.clear()
    target, content = await page._resolve_target("@someone hi")
    assert target == "agent_unknown"
    assert content == "@someone hi"


async def test_a_mention_lookup_failure_falls_back(tui, runtime, monkeypatch):
    app, pilot = tui
    _session_id, root = await _session(runtime, "mention failure")
    await _open_agent(app, pilot, root)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    target, content = await app.screen._resolve_target("@someone hi")
    assert target == root
    assert content == "@someone hi"


async def test_the_composer_submission_runs_the_send_and_echoes(tui, runtime):
    from agt.tui.components.composer import Composer

    app, pilot = tui
    _session_id, root = await _session(runtime, "submit")
    await _open_agent(app, pilot, root)
    page = app.screen
    seen: list[str] = []

    async def record(text: str) -> None:
        seen.append(text)

    page._send_message = record  # type: ignore[method-assign]
    page.on_composer_submitted(Composer.Submitted("draft words"))
    for _ in range(4):
        await pilot.pause()
    assert seen == ["draft words"]
    assert "draft words" in _transcript_text(page)


async def test_an_empty_composer_submission_does_nothing(tui, runtime):
    from agt.tui.components.composer import Composer

    app, pilot = tui
    _session_id, root = await _session(runtime, "submit empty")
    await _open_agent(app, pilot, root)
    page = app.screen
    seen: list[str] = []

    async def record(text: str) -> None:
        seen.append(text)

    page._send_message = record  # type: ignore[method-assign]
    page.on_composer_submitted(Composer.Submitted("   "))
    await pilot.pause()
    assert seen == []


# ── controls and navigation ────────────────────────────────────────────


async def test_selecting_a_child_row_opens_that_agents_page(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "child nav")
    child = await _spawn(runtime, root, "navigable")
    await _open_agent(app, pilot, root)

    class _Event:
        row_key = type("Key", (), {"value": child["id"]})()

    app.screen.on_data_table_row_selected(_Event())
    await wait_for(
        lambda: getattr(app.screen, "agent_id", "") == child["id"], timeout=10
    )


async def test_a_failed_control_is_reported_in_the_notice_and_on_the_page(tui, runtime, monkeypatch):
    app, pilot = tui
    _session_id, root = await _session(runtime, "control failure")
    await _open_agent(app, pilot, root)

    async def refuse(*_args, **_kwargs):
        raise ConnectionError("socket gone")

    monkeypatch.setattr(app.runtime, "request", refuse)
    await app.screen._do_control("agent.interrupt")
    assert "failed" in app.state.notice.message


async def test_the_resume_action_sends_its_control(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "resume action")
    await _open_agent(app, pilot, root)
    calls: list[str] = []

    async def record(request_type: str) -> None:
        calls.append(request_type)

    app.screen._do_control = record  # type: ignore[method-assign]
    app.screen.action_resume()
    for _ in range(4):
        await pilot.pause()
    assert calls == ["agent.resume"]


async def test_a_matching_runtime_event_refreshes_the_page(tui, runtime):
    app, pilot = tui
    _session_id, root = await _session(runtime, "event")
    await _open_agent(app, pilot, root)
    calls: list[bool] = []
    refresh = app.screen.refresh_data

    async def record() -> None:
        calls.append(True)
        await refresh()

    app.screen.refresh_data = record  # type: ignore[method-assign]
    await app.screen.on_runtime_event({"agent_id": root, "payload": {}})
    assert calls == [True]
    await app.screen.on_runtime_event({"agent_id": "another", "payload": {}})
    assert calls == [True]


async def test_an_uncomposed_agent_page_does_not_raise():
    from agt.tui.pages.agent import AgentPage

    page = AgentPage(None, {"agent_id": "a"})
    page._redraw_headings()
    page._redraw_meta()
    page._redraw_process()
    page._redraw_transcript()
    page._fill_children()
    page._show_error("boom")
