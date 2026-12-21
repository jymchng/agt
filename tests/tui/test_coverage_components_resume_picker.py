"""Coverage of the resume picker's flows (``resume_picker``).

``tests/tui/test_resume_picker.py`` proves the happy path against a real
runtime. This file uses a small scripted client to reach the branches a live
session rarely produces: a listing that fails, a preview for a row with almost
no metadata, a rename that fails, a resume preflight that fails, a workspace
directory that is gone, and the scoped views (all / project / worktrees).
"""

from __future__ import annotations

from rich.text import Text
from textual.app import App
from textual.widgets import Input

from agt.tui.components.resume_picker import ResumePicker, session_entry, session_metadata
from agt.tui.theme import glyphs

_ROWS = [
    {
        "id": "s1",
        "name": "alpha",
        "title": "Alpha title",
        "workspace_id": "w1",
        "workspace_name": "proj",
        "workspace_path": "/tmp",
        "last_activity_at": "2026-12-21T11:00:00+00:00",
        "model": "gpt-6-luna",
        "branch": "main",
        "permission_mode": "plan",
        "size_bytes": 2000,
        "live": {"turn_running": True, "attached_clients": 2, "agents": 1},
        "last_outcome": {"status": "failed", "stop_reason": "error", "error": "boom"},
        "goal": {"state": "active", "condition": "tests pass"},
        "worktree": True,
    },
    {
        "id": "s2",
        "name": "beta",
        "workspace_id": "w2",
        "workspace_path": "/srv/other",
        "last_activity_at": "2026-12-21T09:00:00+00:00",
        "live": {},
    },
]


class _Client:
    """A scripted daemon: each route is an answer, an exception or a callable."""

    def __init__(self, routes: dict | None = None) -> None:
        self.routes = routes or {}
        self.calls: list[tuple[str, dict]] = []

    async def request(self, kind: str, payload: dict):
        self.calls.append((kind, payload))
        answer = self.routes.get(kind, {})
        if isinstance(answer, Exception):
            raise answer
        if callable(answer):
            return answer(payload)
        return answer


class _Harness(App):
    def __init__(self, picker: ResumePicker, callback=None) -> None:
        super().__init__()
        self.picker = picker
        self.callback = callback

    def on_mount(self) -> None:
        self.push_screen(self.picker, callback=self.callback)


async def _open(client: _Client, *, current_workspace_id: str | None = None, callback=None):
    picker = ResumePicker(client, current_workspace_id=current_workspace_id)
    app = _Harness(picker, callback)
    context = app.run_test(size=(120, 40))
    pilot = await context.__aenter__()
    for _ in range(6):
        await pilot.pause()
    return app, pilot, picker, context


# ── the pure rows ─────────────────────────────────────────────────────────


def test_metadata_joins_only_what_the_daemon_supplied():
    full = session_metadata(_ROWS[0])
    assert "main" in full
    assert "2KB" in full or "2.0KB" in full
    assert "gpt-6-luna" in full
    assert "live" in full
    assert "2 clients" in full
    assert "last: failed" in full
    assert "goal: active" in full
    assert session_metadata({"live": {"pending_approvals": 2}}).startswith("needs you")
    assert "1 client" in session_metadata({"live": {"attached_clients": 1}})
    assert session_metadata({}) == "idle"
    assert "·" not in session_metadata({})
    assert session_metadata({"last_outcome": {"status": "weird"}}).endswith("last: weird")


def test_an_entry_prefers_the_title_then_the_first_prompt_line_then_the_name():
    titled = session_entry({"title": "My title", "prompt": "prompt", "name": "name"})
    assert titled[0].plain.strip() == "My title"
    prompted = session_entry({"prompt": "first line\nsecond line", "name": "name"})
    assert prompted[0].plain.strip() == "first line"
    named = session_entry({"name": "only a name"})
    assert named[0].plain.strip() == "only a name"
    selected = session_entry({"name": "picked"}, selected=True)
    assert selected[0].plain.startswith(glyphs().prompt + " ")
    assert len(session_entry({"name": "x"}, width=10)) == 2


# ── listing and scopes ────────────────────────────────────────────────────


async def test_the_list_sorts_by_recency_and_scopes_to_the_current_project():
    client = _Client({"session.list": {"sessions": _ROWS}})
    _app, _pilot, picker, context = await _open(client, current_workspace_id="w1")
    try:
        assert [row["id"] for row in picker.rows] == ["s1", "s2"], "recency, newest first"
        assert [row["id"] for row in picker.filtered] == ["s1"]
        assert picker._scope_word() == "proj"

        picker.action_scope("all")
        assert [row["id"] for row in picker.filtered] == ["s1", "s2"]
        assert picker._scope_word() == "all projects"

        picker.action_scope("worktrees")
        assert [row["id"] for row in picker.filtered] == ["s1"]
        assert picker._scope_word() == "worktrees"
        foot = picker._foot(120).plain
        assert "Ctrl+W for worktrees" in foot
    finally:
        await context.__aexit__(None, None, None)


async def test_a_project_scope_without_a_project_is_a_notice():
    client = _Client({"session.list": {"sessions": _ROWS}})
    _app, _pilot, picker, context = await _open(client)
    try:
        picker.action_scope("project")
        assert "no project to scope to" in picker._notice
        assert picker.scope == "all", "the scope did not change"
    finally:
        await context.__aexit__(None, None, None)


async def test_a_listing_failure_is_a_notice_not_an_empty_list():
    client = _Client({"session.list": ConnectionError("daemon went away")})
    _app, _pilot, picker, context = await _open(client)
    try:
        assert "could not list sessions: daemon went away" in picker._notice
        assert picker.rows == []
    finally:
        await context.__aexit__(None, None, None)


async def test_typing_filters_on_every_field_it_indexes():
    client = _Client({"session.list": {"sessions": _ROWS}})
    _app, _pilot, picker, context = await _open(client)
    try:
        event = Input.Changed(picker.query_one("#resume-search", Input), "gpt-6")
        picker.on_input_changed(event)
        assert [row["id"] for row in picker.filtered] == ["s1"]
        picker.on_input_changed(Input.Changed(picker.query_one("#resume-search", Input), "nothing"))
        assert picker.filtered == []
        # An event from another input is ignored.
        other = Input.Changed(Input(id="other"), "alpha")
        picker.on_input_changed(other)
        assert picker.filtered == []
    finally:
        await context.__aexit__(None, None, None)


# ── preview ──────────────────────────────────────────────────────────────


async def test_preview_shows_the_rows_it_knows_and_toggles_off():
    client = _Client(
        {
            "session.list": {"sessions": _ROWS},
            "session.messages": {"messages": [{"role": "user", "content": "hello there"}]},
        }
    )
    _app, pilot, picker, context = await _open(client)
    try:
        picker.action_preview()
        for _ in range(6):
            await pilot.pause()
        assert picker.preview_open is True
        assert "s1" in picker._preview_cache
        rows = picker._preview_rows(120)
        body = "\n".join(rows)
        assert "alpha" in body
        assert "workspace: /tmp" in body
        assert "gpt-6-luna" in body and "main" in body
        assert "goal [active]: tests pass" in body
        assert "last: failed · error · boom" in body
        assert "user: hello there" in body

        # A second toggle is off; a third reads from the cache instead.
        picker.action_preview()
        assert picker.preview_open is False
        picker.action_preview()
        for _ in range(4):
            await pilot.pause()
        assert "s1" in picker._preview_cache
        # A cached row that is no longer selected is served without a repaint.
        picker.index = 1
        await picker._load_preview(_ROWS[0])
        assert "s1" in picker._preview_cache
        # A freshly fetched row that is not the selected one is cached silently.
        picker.index = 0
        await picker._load_preview(_ROWS[1])
        assert "s2" in picker._preview_cache
    finally:
        await context.__aexit__(None, None, None)


async def test_preview_omits_the_facts_a_row_does_not_have():
    bare = {**_ROWS[1]}
    bare.pop("workspace_path")
    client = _Client({"session.list": {"sessions": [bare]}})
    _app, _pilot, picker, context = await _open(client)
    try:
        rows = picker._preview_rows(120)
        assert rows and rows[0].strip() == "beta  s2"
        assert not any("workspace:" in row for row in rows)
        assert not any("goal" in row for row in rows)
        assert not any("last:" in row for row in rows)
    finally:
        await context.__aexit__(None, None, None)


async def test_preview_without_a_selection_draws_nothing():
    client = _Client({"session.list": {"sessions": []}})
    _app, _pilot, picker, context = await _open(client)
    try:
        picker.action_preview()
        assert picker.preview_open is True
        assert picker._preview_rows(80) == []
    finally:
        await context.__aexit__(None, None, None)


async def test_a_failed_preview_request_is_silent():
    client = _Client(
        {"session.list": {"sessions": _ROWS}, "session.messages": ConnectionError("gone")}
    )
    _app, pilot, picker, context = await _open(client)
    try:
        picker.action_preview()
        for _ in range(6):
            await pilot.pause()
        assert picker._preview_cache == {}
    finally:
        await context.__aexit__(None, None, None)


async def test_space_previews_only_while_the_query_is_empty():
    client = _Client({"session.list": {"sessions": _ROWS}})
    _app, pilot, picker, context = await _open(client)
    try:
        search = picker.query_one("#resume-search", Input)
        search.focus()
        await pilot.press("space")
        assert picker.preview_open is True, "an empty query: space is the preview key"
        search.value = "a"
        await pilot.press("space")
        assert search.value == "a ", "in a query, space is a space"
        picker.action_preview()
        assert search.value == "a  ", "the preview key inserts a space when there is a query"
    finally:
        await context.__aexit__(None, None, None)


# ── rename ──────────────────────────────────────────────────────────────


async def test_renaming_the_selected_session_reloads_the_list():
    client = _Client(
        {
            "session.list": {"sessions": _ROWS},
            "session.rename": {"ok": True},
        }
    )
    _app, pilot, picker, context = await _open(client)
    try:
        picker.action_rename()
        search = picker.query_one("#resume-search", Input)
        assert picker._rename_target["id"] == "s1"
        assert search.placeholder.startswith("Rename alpha to")
        picker.on_input_submitted(Input.Submitted(search, "new name"))
        for _ in range(6):
            await pilot.pause()
        assert picker._rename_target is None
        assert picker._notice == "renamed to new name"
        assert ("session.rename", {"session_id": "s1", "name": "new name"}) in client.calls
    finally:
        await context.__aexit__(None, None, None)


async def test_a_failed_rename_is_reported_and_an_empty_one_is_dropped():
    client = _Client(
        {"session.list": {"sessions": _ROWS}, "session.rename": ConnectionError("locked")}
    )
    _app, pilot, picker, context = await _open(client)
    try:
        picker.action_rename()
        search = picker.query_one("#resume-search", Input)
        picker.on_input_submitted(Input.Submitted(search, "new name"))
        for _ in range(6):
            await pilot.pause()
        assert "rename failed: locked" in picker._notice

        picker._rename_target = _ROWS[0]
        await picker._finish_rename("   ")
        assert picker._rename_target is None
        await picker._finish_rename("ignored")  # nothing targeted any more
    finally:
        await context.__aexit__(None, None, None)


async def test_escape_cancels_a_rename_before_it_closes_the_picker():
    client = _Client({"session.list": {"sessions": _ROWS}})
    app, pilot, picker, context = await _open(client)
    try:
        picker.action_rename()
        search = picker.query_one("#resume-search", Input)
        picker.action_close()
        assert picker._rename_target is None
        assert search.placeholder == f"{glyphs().search} Search…"
        assert app.screen is picker, "the first Esc only leaves the rename"
        await pilot.press("escape")
        await pilot.pause()
    finally:
        await context.__aexit__(None, None, None)


async def test_renaming_with_no_row_does_nothing():
    client = _Client({"session.list": {"sessions": []}})
    _app, _pilot, picker, context = await _open(client)
    try:
        picker.action_rename()
        assert picker._rename_target is None
    finally:
        await context.__aexit__(None, None, None)


# ── resume ──────────────────────────────────────────────────────────────


async def test_resuming_preflights_and_dismisses_with_the_session():
    results: list = []
    client = _Client(
        {
            "session.list": {"sessions": _ROWS},
            "session.get": {"session": {"id": "s1", "status": "active"}},
        }
    )
    _app, pilot, picker, context = await _open(client, callback=results.append)
    try:
        picker.on_input_submitted(Input.Submitted(picker.query_one("#resume-search", Input), ""))
        for _ in range(6):
            await pilot.pause()
        assert results and results[0]["session_id"] == "s1"
        assert results[0]["session"]["status"] == "active"
        assert not any(kind == "session.resume" for kind, _payload in client.calls)
    finally:
        await context.__aexit__(None, None, None)


async def test_resuming_an_inactive_session_asks_the_daemon_to_resume_it():
    client = _Client(
        {
            "session.list": {"sessions": _ROWS},
            "session.get": {"session": {"id": "s1", "status": "idle"}},
            "session.resume": {"ok": True},
        }
    )
    _app, pilot, picker, context = await _open(client)
    try:
        picker.on_input_submitted(Input.Submitted(picker.query_one("#resume-search", Input), ""))
        for _ in range(6):
            await pilot.pause()
        assert any(kind == "session.resume" for kind, _payload in client.calls)
    finally:
        await context.__aexit__(None, None, None)


async def test_a_failed_preflight_keeps_the_picker_open_with_the_reason():
    client = _Client(
        {"session.list": {"sessions": _ROWS}, "session.get": ConnectionError("no such session")}
    )
    app, pilot, picker, context = await _open(client)
    try:
        picker.on_input_submitted(Input.Submitted(picker.query_one("#resume-search", Input), ""))
        for _ in range(6):
            await pilot.pause()
        assert "cannot resume s1: no such session" in picker._notice
        assert app.screen is picker
    finally:
        await context.__aexit__(None, None, None)


async def test_a_failed_resume_keeps_the_picker_open_with_the_reason():
    client = _Client(
        {
            "session.list": {"sessions": _ROWS},
            "session.get": {"session": {"id": "s1", "status": "idle"}},
            "session.resume": ConnectionError("busy"),
        }
    )
    _app, pilot, picker, context = await _open(client)
    try:
        picker.on_input_submitted(Input.Submitted(picker.query_one("#resume-search", Input), ""))
        for _ in range(6):
            await pilot.pause()
        assert "cannot resume s1: busy" in picker._notice
    finally:
        await context.__aexit__(None, None, None)


async def test_a_gone_workspace_is_named_instead_of_resumed(tmp_path):
    row = {**_ROWS[1], "workspace_path": str(tmp_path / "gone")}
    client = _Client({"session.list": {"sessions": [row]}, "session.get": {"session": {"status": "active"}}})
    _app, pilot, picker, context = await _open(client)
    try:
        picker.on_input_submitted(Input.Submitted(picker.query_one("#resume-search", Input), ""))
        for _ in range(6):
            await pilot.pause()
        assert picker._notice.startswith("workspace is gone:")
        assert not any(kind == "session.resume" for kind, _payload in client.calls)
    finally:
        await context.__aexit__(None, None, None)


async def test_submitting_an_empty_list_does_nothing():
    client = _Client({"session.list": {"sessions": []}})
    _app, _pilot, picker, context = await _open(client)
    try:
        picker.on_input_submitted(Input.Submitted(picker.query_one("#resume-search", Input), ""))
        assert not any(kind == "session.get" for kind, _payload in client.calls)
        # An event from another input is ignored too.
        picker.on_input_submitted(Input.Submitted(Input(id="other"), ""))
    finally:
        await context.__aexit__(None, None, None)


# ── movement and painting ────────────────────────────────────────────────


async def test_moving_wraps_and_an_empty_list_does_not_move():
    client = _Client({"session.list": {"sessions": _ROWS}})
    _app, _pilot, picker, context = await _open(client)
    try:
        picker.action_move(1)
        assert picker.index == 1
        picker.action_move(1)
        assert picker.index == 0, "it wraps"
        picker.filtered = []
        picker.action_move(1)
        assert picker.index == 0
    finally:
        await context.__aexit__(None, None, None)


async def test_setting_a_widget_that_is_not_there_is_quiet():
    client = _Client({"session.list": {"sessions": []}})
    _app, _pilot, picker, context = await _open(client)
    try:
        picker._set("#not-a-widget", Text("x"))  # must not raise
        assert picker._selected() is None
    finally:
        await context.__aexit__(None, None, None)


async def test_space_is_still_consumed_without_a_preview_action():
    """The search field owns space; with no preview to run it still eats the key."""
    from agt.tui.components.resume_picker import _SearchInput

    class _Bare(App):
        def compose(self):
            yield _SearchInput(id="bare")

    app = _Bare()
    async with app.run_test(size=(80, 10)) as pilot:
        field = app.query_one("#bare", _SearchInput)
        field.focus()
        await pilot.press("space")
        assert field.value == ""
        await pilot.press("a")
        assert field.value == "a"
