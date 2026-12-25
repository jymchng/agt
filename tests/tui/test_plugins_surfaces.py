"""The TUI's small surfaces belong to plugins too: hub, goal, menus, limits (docs/plugins/tui-chrome.md)."""

from __future__ import annotations

from dataclasses import replace
from typing import ClassVar

import pytest
from textual.app import App, ComposeResult
from textual.widgets import Static

from agt.plugins import host
from agt.tui.command_actions import COMPACT_DEFAULT_KEEP
from agt.tui.components.composer import Composer
from agt.tui.follow import follows, pill_text
from agt.tui.goal_prompt import GoalState, goal_lines
from agt.tui.hub import GROUP_COMPLETED, Hub, HubGroup, HubSession, HubState, counts_line
from agt.tui.menu_window import window_rows
from agt.tui.minimum_size import too_small_text
from agt.tui.motion import Motion, level_from_config
from agt.tui.pages.hub import HubPage
from agt.tui.scroll_view import ConversationScroll


def _hub() -> Hub:
    states = ("working", "needs_input", "completed", "deploying")
    return Hub(sessions=[HubSession(id=state, name=state, state=state) for state in states])


def _titles(hub: Hub) -> list[str]:
    return [title for title, _rows in hub.groups()]


@pytest.fixture(autouse=True)
def unchanged():
    def draw() -> list:
        hub = _hub()
        return [
            [hub.row_text(row, 80).plain if row else hub.header_text(title, 1, 80).plain for title, row in hub.rows()],
            counts_line(hub.sessions),
            goal_lines({"state": "met"}, {"turns": 1}),
            pill_text(paused=True, new_count=2),
            too_small_text(10, 5),
            window_rows(50, 0),
            level_from_config("full", env={}),
        ]

    before = draw()
    yield
    for name in list(host.plugins):
        host.unload(name)
    assert draw() == before


def test_the_hub_takes_a_state_and_a_group_from_a_plugin(plugin):
    hub = _hub()
    assert _titles(hub) == ["Needs input", "Working", GROUP_COMPLETED]

    def activate(api):
        api.registry("tui.hub.groups").add("Deploying", HubGroup(5, "On its way out"))
        api.registry("tui.hub.states").add("deploying", HubState("ring", "info", "rolling out", "Deploying"))
        api.registry("tui.limits").add("hub.name_width", 12)
        api.registry("tui.parts").add("hub.counts", lambda sessions: f"{len(sessions)} in all")

    plugin(activate)
    assert _titles(hub) == ["Deploying", "Needs input", "Working", GROUP_COMPLETED]
    row = hub.row_text(hub.sessions[3], 60).plain
    assert "rolling out" in row and len(row) == 60 and row.index("rolling out") < 27
    assert counts_line(hub.sessions) == "4 in all"


def test_a_session_is_never_lost_to_a_missing_group(plugin):
    hub = _hub()

    def activate(api):
        api.registry("tui.hub.groups").remove("Working")
        api.registry("tui.hub.states").add("deploying", HubState("no such glyph", "info", "x", "Nowhere"))
        api.registry("tui.hub.states").add("needs_input", "not a state")

    record = plugin(activate)
    assert _titles(hub) == ["Needs input", GROUP_COMPLETED]
    assert len(hub.groups()[1][1]) == 3
    assert hub.row_text(hub.sessions[3], 60).plain
    assert "tui.hub.states:needs_input" in record.errors[0]
    host.unload(record.name)

    plugin(lambda api: api.registry("tui.hub.groups").remove(GROUP_COMPLETED), name="no-completed")
    assert _titles(hub) == ["Needs input", "Working", GROUP_COMPLETED]


async def test_the_hub_page_offers_its_sessions(plugin):
    """What the daemon says about a session can decide its state."""

    class Client:
        async def request(self, _method, _payload):
            return {"sessions": [{"id": "s1", "name": "one", "status": "running", "branch": "release"}]}

    class Store:
        agents: ClassVar[dict] = {}

        def replace_sessions(self, _rows) -> None:
            pass

    class Page:
        """Enough of the page for its own ``refresh_data``."""

        client, store, hub = Client(), Store(), Hub()
        _to_session, _agent_count = HubPage._to_session, HubPage._agent_count

        def _paint(self) -> None:
            pass

    def activate(api):
        @api.filter("tui.hub.sessions")
        def releases(sessions, *, rows):
            return [replace(item, state="review") if row["branch"] == "release" else item
                    for item, row in zip(sessions, rows, strict=True)]

    page = Page()
    record = plugin(activate)
    await HubPage.refresh_data(page)
    assert [item.state for item in page.hub.sessions] == ["review"]
    host.unload(record.name)

    broken = plugin(lambda api: api.filter("tui.hub.sessions", lambda sessions, **_: "nonsense"), name="broken")
    await HubPage.refresh_data(page)
    assert [item.state for item in page.hub.sessions] == ["working"]
    host.unload(broken.name)


def test_the_goal_dialog_shows_a_plugins_state(plugin):
    def activate(api):
        api.registry("tui.goal.states").add("waiting", GoalState("no such glyph", "Waiting for CI", "info"))
        api.registry("tui.parts").add("goal.summary", lambda stats: "just now")

    plugin(activate)
    lines = goal_lines({"state": "waiting"})
    assert ("just now", "muted") in lines
    assert any(text.endswith("Waiting for CI") and token == "info" for text, token in lines)
    assert any(text.endswith("Goal active") for text, _token in goal_lines({"state": "unheard of"}))


def test_the_pill_the_minimum_size_and_the_motion_level(plugin):
    def activate(api):
        limits = api.registry("tui.limits")
        limits.add("follow.slack", 5)
        limits.add("minimum.columns", 100)
        api.registry("tui.parts").wrap("follow.pill", lambda old: lambda **kw: old(**kw).upper())
        api.filter("tui.motion", lambda level: "reduced")

    assert not follows(scroll_y=96, viewport_height=10, max_scroll_y=100) and not too_small_text(90, 30)
    record = plugin(activate)
    assert follows(scroll_y=96, viewport_height=10, max_scroll_y=100)
    assert pill_text(paused=True, new_count=2).startswith("2 NEW MESSAGES")
    assert "agt needs at least 100×10" in too_small_text(90, 30)
    assert level_from_config("full", env={}) is Motion.REDUCED
    host.unload(record.name)

    record = plugin(lambda api: api.filter("tui.motion", lambda level: "dizzy"), name="dizzy")
    assert level_from_config("off", env={}) is Motion.OFF


def test_the_number_of_messages_compact_keeps(plugin):
    from agt.tui.command_actions import _compact_keep

    assert _compact_keep("") == COMPACT_DEFAULT_KEEP
    plugin(lambda api: api.registry("tui.limits").add("compact.keep", -3))
    assert _compact_keep("") == 1 and _compact_keep("7") == 7


class _ComposerApp(App):
    def compose(self) -> ComposeResult:
        yield Composer(id="composer")


async def test_the_slash_menu_grows_with_its_limit(plugin):
    app = _ComposerApp()
    async with app.run_test(size=(80, 40)) as pilot:

        async def rows() -> tuple[int, int]:
            composer = app.query_one(Composer)
            composer.set_text("/")
            composer.refresh_menu()
            await pilot.pause()
            menu = composer.query_one("#composer-menu", Static)
            return window_rows(len(composer._menu_rows), 0).last, menu.size.height

        assert await rows() == (8, 9)
        record = plugin(lambda api: api.registry("tui.limits").add("menu.rows", 15))
        assert await rows() == (15, 16)
        host.unload(record.name)
        assert await rows() == (8, 9)


async def test_the_conversation_view_can_be_subclassed(plugin):
    """The session page finds it by type, so only a subclass is taken."""
    from agt.tui.parts import construct

    plugin(lambda api: api.wrap_component("tui.conversation", lambda base: type("Mine", (base,), {})))
    made = construct("tui.conversation", ConversationScroll, id="conversation")
    assert type(made).__name__ == "Mine" and isinstance(made, ConversationScroll)
