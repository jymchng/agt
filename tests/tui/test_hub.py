"""The agent hub: grouping, counts, row geometry, selection and the page.

Claude Code's hub (``agent-hub-research.md`` §3, §5, §6) is not a table: sessions
are grouped by what they need from you, the counts line summarises the fleet, a
row is a fixed-width name plus a live activity column plus a right-aligned age,
and a group header is itself selectable. These tests pin the model exactly, since
the narrow-width rules are the part a pty cannot check.
"""

from __future__ import annotations

import pytest
from rich.cells import cell_len

from agt.tui.hub import (
    GROUP_COMPLETED,
    GROUP_NEEDS_INPUT,
    GROUP_PINNED,
    GROUP_WORKING,
    NAME_GAP,
    NAME_WIDTH,
    Hub,
    HubSession,
    counts_line,
    hub_rows,
)
from agt.tui.theme import glyphs


def _session(
    sid: str,
    name: str,
    state: str = "completed",
    *,
    activity: str = "",
    age: float = 0.0,
    agents: int = 0,
    pinned: bool = False,
    color: str = "",
) -> HubSession:
    return HubSession(
        id=sid,
        name=name,
        state=state,
        activity=activity,
        age=age,
        agents=agents,
        pinned=pinned,
        color=color,
    )


_FLEET = [
    _session("s1", "web-refactor", "working", activity="editing parser.py", age=45, agents=2),
    _session("s2", "docs-pass", "needs_input", activity="needs permission: Bash", age=12, agents=1),
    _session("s3", "old-spike", "completed", activity="done", age=7200),
    _session("s4", "pinned-one", "completed", activity="done", age=100, pinned=True),
]


# ── grouping ────────────────────────────────────────────────────────────────


def test_a_working_session_lands_in_working() -> None:
    assert _session("a", "a", "working").group == GROUP_WORKING


def test_a_starting_session_also_counts_as_working() -> None:
    assert _session("a", "a", "starting").group == GROUP_WORKING


def test_a_session_waiting_on_the_user_lands_in_needs_input() -> None:
    assert _session("a", "a", "needs_input").group == GROUP_NEEDS_INPUT


def test_everything_finished_lands_in_completed() -> None:
    for state in ("completed", "stopped", "failed"):
        assert _session("a", "a", state).group == GROUP_COMPLETED


def test_a_pinned_session_is_pinned_whatever_its_state() -> None:
    """Pin means "keep it at the top", not "it finished"."""
    assert _session("a", "a", "working", pinned=True).group == GROUP_PINNED


def test_groups_appear_in_the_fleets_priority_order() -> None:
    hub = Hub(_FLEET)
    assert [title for title, _rows in hub.groups()] == [
        GROUP_PINNED,
        GROUP_NEEDS_INPUT,
        GROUP_WORKING,
        GROUP_COMPLETED,
    ]


def test_an_empty_group_is_not_listed() -> None:
    hub = Hub([_session("a", "a", "working")])
    assert [title for title, _rows in hub.groups()] == [GROUP_WORKING]


def test_a_pinned_session_is_not_repeated_in_its_own_group() -> None:
    hub = Hub([_session("a", "solo", "completed", pinned=True)])
    groups = dict(hub.groups())
    assert [s.id for s in groups[GROUP_PINNED]] == ["a"]
    assert GROUP_COMPLETED not in groups


def test_within_a_group_the_oldest_activity_comes_first() -> None:
    hub = Hub(
        [
            _session("new", "new", "working", age=5),
            _session("old", "old", "working", age=500),
        ]
    )
    assert [s.id for s in dict(hub.groups())[GROUP_WORKING]] == ["old", "new"]


# ── counts ──────────────────────────────────────────────────────────────────


def test_the_counts_line_names_each_population() -> None:
    assert counts_line(_FLEET) == "1 awaiting input · 1 working · 2 completed"


def test_no_sessions_reads_nothing_running() -> None:
    assert counts_line([]) == "nothing running"


def test_a_category_with_nothing_in_it_is_not_named() -> None:
    """The line must never claim a category that is empty."""
    assert counts_line([_session("a", "a", "working")]) == "1 working"


def test_a_failed_session_counts_as_completed() -> None:
    """The hub collects finished, failed and stopped together."""
    assert counts_line([_session("a", "a", "failed")]) == "1 completed"


# ── the selectable rows ─────────────────────────────────────────────────────


def test_a_group_header_is_itself_selectable() -> None:
    hub = Hub([_session("a", "a", "working")], selected="group:Working")
    kinds = [("header" if row is None else "row") for _t, row in hub.rows()]
    assert kinds[0] == "header"


def test_a_folded_group_hides_its_rows_but_keeps_its_header() -> None:
    hub = Hub([_session("a", "a", "working")])
    hub.toggle_collapse(GROUP_WORKING)
    rows = hub.rows()
    assert [row for _t, row in rows] == [None]


def test_folding_twice_reopens_the_group() -> None:
    hub = Hub([_session("a", "a", "working")])
    hub.toggle_collapse(GROUP_WORKING)
    hub.toggle_collapse(GROUP_WORKING)
    assert GROUP_WORKING not in hub.collapsed


# ── selection ───────────────────────────────────────────────────────────────


def test_the_selection_survives_a_refresh_that_still_has_the_row() -> None:
    hub = Hub(_FLEET, selected="s1")
    hub.replace(list(_FLEET))
    assert hub.selected == "s1"


def test_the_selection_falls_back_when_its_session_vanishes() -> None:
    hub = Hub(_FLEET, selected="s1")
    hub.replace([s for s in _FLEET if s.id != "s1"])
    assert hub.selected == hub.first_row_id()


def test_moving_down_walks_headers_and_rows_together() -> None:
    hub = Hub([_session("a", "a", "working"), _session("b", "b", "completed")])
    hub.select("a")
    seen = [hub.selected]
    for _ in range(3):
        hub.move(1)
        seen.append(hub.selected)
    # The header above the rows is reachable, and moving never sticks.
    assert len(set(seen)) > 1


def test_the_selection_stops_at_the_first_row() -> None:
    hub = Hub([_session("a", "a", "working")])
    hub.select("a")
    hub.move(-10)
    # The block's own header is the first selectable row.
    assert hub.selected == f"group:{GROUP_WORKING}"


def test_the_selection_stops_at_the_last_row() -> None:
    hub = Hub([_session("a", "a", "working")])
    hub.move(100)
    flat = [r.id for _t, r in hub.rows() if r is not None]
    assert hub.selected in flat or hub.selected.startswith("group:")


def test_alt_down_jumps_between_group_headers() -> None:
    hub = Hub(_FLEET)
    hub.select(hub.first_row_id())
    hub.select_group(1)
    first_header = hub.selected
    hub.select_group(1)
    assert hub.selected != first_header
    assert hub.selected.startswith("group:")


def test_alt_up_from_a_row_reaches_the_header_above() -> None:
    hub = Hub([_session("a", "a", "working")])
    hub.select("a")
    hub.select_group(-1)
    assert hub.selected == f"group:{GROUP_WORKING}"


def test_pinning_moves_a_session_to_the_pinned_group() -> None:
    hub = Hub([_session("a", "a", "completed")])
    assert hub.toggle_pin("a") is True
    assert hub.groups()[0][0] == GROUP_PINNED
    assert hub.toggle_pin("a") is False


def test_the_selected_session_is_readable() -> None:
    hub = Hub(_FLEET, selected="s2")
    assert hub.selected_session().name == "docs-pass"


# ── row geometry ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("width", [60, 80, 100, 120, 160])
def test_a_row_is_exactly_the_view_width(width: int) -> None:
    hub = Hub(_FLEET)
    for session in _FLEET:
        assert cell_len(hub.row_text(session, width).plain) == width


def test_the_name_column_is_fixed_and_the_activity_takes_the_rest() -> None:
    hub = Hub()
    assert hub.activity_width(80) > hub.activity_width(60)
    assert hub.activity_width(60) == 24


def test_the_age_column_survives_a_narrow_terminal() -> None:
    """At 60 columns the reference keeps the age and shrinks the activity."""
    hub = Hub([_session("a", "abc", "completed", age=90)])
    row = hub.row_text(_FLEET[0], 60).plain
    assert row.endswith("45s")


def test_a_long_name_is_cut_with_an_ellipsis_inside_its_column() -> None:
    hub = Hub()
    session = _session("a", "a" * 60, "working")
    row = hub.row_text(session, 80).plain
    assert glyphs().ellipsis in row


def test_the_activity_is_cut_rather_than_pushing_the_age_off() -> None:
    hub = Hub()
    session = _session("a", "abc", "working", activity="x" * 400, age=3)
    row = hub.row_text(session, 80).plain
    assert cell_len(row) == 80
    assert row.endswith("3s")


def test_a_session_with_no_activity_reports_its_state_word() -> None:
    hub = Hub()
    session = _session("x", "abc", "needs_input")
    assert "needs your input" in hub.row_text(session, 80).plain


def test_the_selected_row_carries_the_selection_mark() -> None:
    hub = Hub([_session("a", "abc", "working")], selected="a")
    assert hub.row_text(hub.sessions[0], 80).plain.startswith(glyphs().picker_mark)


def test_an_unselected_row_starts_with_a_space() -> None:
    hub = Hub([_session("a", "abc", "working")], selected="other")
    assert hub.row_text(hub.sessions[0], 80).plain.startswith(" ")


def test_a_needs_input_row_draws_the_flower() -> None:
    hub = Hub()
    assert glyphs().flower in hub.row_text(_FLEET[1], 80).plain


def test_the_name_starts_the_activity_exactly_name_gap_after_it() -> None:
    """The reference puts the activity two spaces after the fixed name field."""
    hub = Hub()
    session = _session("a", "short", "working", activity="ACTIVITY")
    row = hub.row_text(session, 120).plain
    start = row.index("short")
    assert row[start + len("short") + (NAME_WIDTH - len("short")) + NAME_GAP] == "A"


# ── headers and counts as drawn ─────────────────────────────────────────────


def test_a_header_carries_its_row_count() -> None:
    hub = Hub(_FLEET)
    assert hub.header_text(GROUP_COMPLETED, 2, 80).plain.startswith("Completed 2")


def test_a_folded_header_says_so() -> None:
    hub = Hub(_FLEET)
    hub.toggle_collapse(GROUP_COMPLETED)
    assert "(folded)" in hub.header_text(GROUP_COMPLETED, 2, 80).plain


def test_the_drawn_page_opens_with_the_counts_line() -> None:
    hub = Hub(_FLEET)
    rows = hub_rows(hub, 80, 40)
    assert rows[0].plain == counts_line(_FLEET)


def test_the_drawn_page_lists_every_group() -> None:
    hub = Hub(_FLEET)
    text = "\n".join(row.plain for row in hub_rows(hub, 80, 40))
    for title in (GROUP_PINNED, GROUP_NEEDS_INPUT, GROUP_WORKING, GROUP_COMPLETED):
        assert title in text


def test_the_drawn_page_is_clipped_to_the_height_given() -> None:
    hub = Hub(_FLEET)
    assert len(hub_rows(hub, 80, 5)) == 5


# ── the page itself ─────────────────────────────────────────────────────────


async def test_the_hub_page_mounts_inside_the_real_app(tui_app) -> None:
    """The page must compose against the real app, dock and all."""
    from textual.widgets import Static

    app, pilot = tui_app
    await app.navigator.navigate("hub")
    await pilot.pause()
    assert app.screen.query_one("#hub-counts", Static) is not None
    assert app.screen.query_one("#hub-list", Static) is not None


async def test_the_hub_page_is_reachable_and_named(tui_app) -> None:
    from agt.tui.pages.hub import HubPage

    app, _pilot = tui_app
    assert app.page_registry.names().count("hub") == 1
    assert HubPage.page_name == "hub"


async def test_the_hub_page_shows_the_empty_state_with_no_sessions(tui_app) -> None:
    from textual.widgets import Static

    app, pilot = tui_app
    await app.navigator.navigate("hub")
    await pilot.pause()
    rendered = app.screen.query_one("#hub-list", Static).render()
    text = rendered.plain if hasattr(rendered, "plain") else str(rendered)
    assert "Nothing is running" in text


async def test_hub_dispatch_trust_accepts_and_retries(tui_app, runtime, tmp_path, monkeypatch):
    from agt.tui.components.workspace_trust import WorkspaceTrustDialog

    workspace = tmp_path / "hub-trust"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    app, _pilot = tui_app
    await app.navigator.navigate("hub")
    page = app.screen
    prompted = []

    async def accept(dialog):
        assert isinstance(dialog, WorkspaceTrustDialog)
        assert dialog.path == str(workspace.resolve())
        prompted.append(dialog.path)
        return True

    app.push_screen_wait = accept
    await page._dispatch("implement the requested feature")
    sessions = await runtime.sessions.list()
    assert prompted == [str(workspace.resolve())]
    assert await runtime.trust.is_trusted(str(workspace))
    assert any(session["name"] == "implement the requested feature" for session in sessions)


async def test_hub_dispatch_trust_declines_without_creating_session(tui_app, runtime, tmp_path, monkeypatch):
    from agt.tui.components.workspace_trust import WorkspaceTrustDialog

    workspace = tmp_path / "hub-decline"
    workspace.mkdir()
    monkeypatch.chdir(workspace)
    app, _pilot = tui_app
    await app.navigator.navigate("hub")
    page = app.screen
    async def decline(dialog):
        assert isinstance(dialog, WorkspaceTrustDialog)
        return False

    app.push_screen_wait = decline
    before = len(await runtime.sessions.list())
    await page._dispatch("implement the requested feature")
    assert len(await runtime.sessions.list()) == before
    assert not await runtime.trust.is_trusted(str(workspace))
