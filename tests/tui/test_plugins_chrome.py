"""The chrome around the transcript belongs to plugins too (docs/plugins/tui-chrome.md)."""

from __future__ import annotations

from dataclasses import replace

import pytest
from rich.text import Text
from textual.app import App, ComposeResult

from agt.plugins import NONE, host, points
from agt.tui import theme as theming
from agt.tui.commands_data import list_themes, switch_theme
from agt.tui.components.agent_tree import agent_label
from agt.tui.components.notifications import Notification, notice_for
from agt.tui.components.status_bar import StatusBar
from agt.tui.components.working_meter import working_row
from agt.tui.formatters import status_token
from agt.tui.notice import Notice, NoticeKind, severity_of
from agt.tui.parts import Section
from agt.tui.running import running_line, tip_for
from agt.tui.status_rows import TABS, dialog_rows, mode_label
from agt.tui.statusline import StatusLine, StatusSegment, StatusState
from agt.tui.theme import glyphs, load_theme, palette, style, use_theme
from agt.tui.transcript import running_verb, turn_verb
from agt.tui.widgets import rule_text

STATE = StatusState(model="claude-opus-5-6", mode="acceptEdits", agents=2)


def _footer(state: StatusState = STATE, width: int = 110) -> str:
    return StatusLine(state).render(width).plain


def _boom(*_args, **_kwargs):
    raise RuntimeError("boom")


@pytest.fixture
def unchanged():
    """The surfaces below draw the same, styles included, once the plugin is gone."""

    def draw() -> list[Text]:
        return [
            StatusLine(STATE).render(110),
            running_line(40, verb="Working", frame=1, tokens_out=1200),
            working_row(1, 80, tokens=1200),
            Notice("warning", "Careful", "now").render(60),
            rule_text(40, title="Title"),
            agent_label({"name": "a", "status": "running"}),
            Text(turn_verb(12, seed="x") + tip_for(45, turn_seed="x")),
            *dialog_rows("Status", {}, 80),
        ]

    use_theme(load_theme("dark"))
    before = draw()
    yield
    for name in list(host.plugins):
        host.unload(name)
    use_theme(load_theme("dark"))
    assert draw() == before


pytestmark = pytest.mark.usefixtures("unchanged")


# ── themes ───────────────────────────────────────────────────────────────────
def _sunset(api):
    api.registry("tui.themes").add("sunset", load_theme("dark").with_colors("sunset", accent="#ff8800"))


def test_a_new_theme_is_listed_chosen_and_configurable(plugin):
    plugin(_sunset)
    assert "sunset" in [row["name"] for row in list_themes()]
    assert theming.resolve_theme("sunset")[0].palette.accent == "#ff8800"
    assert switch_theme("sunset")["ok"]
    assert palette().accent == "#ff8800"
    assert style("accent").color.name == "#ff8800"


def test_losing_the_plugin_of_the_active_theme_goes_back_to_dark(plugin):
    record = plugin(_sunset)
    switch_theme("sunset")
    host.unload(record.name)
    assert theming.current_theme().name == "dark"
    assert not switch_theme("sunset")["ok"]


def test_a_token_and_a_glyph_change_in_every_theme(plugin):
    def activate(api):
        api.registry("tui.palette").add("accent", "#123456")
        api.registry("tui.palette").add("danger", lambda colour, theme: "#ff0000" if theme.light else colour)
        api.registry("tui.palette").add("brand", "#abcdef")
        api.registry("tui.glyphs").add("ok", "Y")

    own = load_theme("dark").palette.danger
    record = plugin(activate)
    assert palette().accent == "#123456"
    assert palette().danger == own
    use_theme(load_theme("light"))
    assert (palette().accent, palette().danger) == ("#123456", "#ff0000")
    assert style("brand").color.name == "#abcdef"
    assert glyphs().ok == "Y"
    assert theming.textual_theme_colors(theming.current_theme())["accent"] == "#123456"
    host.unload(record.name)
    assert palette() is load_theme("light").palette
    assert glyphs() is theming.UNICODE_GLYPHS


def test_a_bad_colour_or_glyph_is_reported_and_ignored(plugin):
    def activate(api):
        api.registry("tui.palette").add("accent", "not-a-colour")
        api.registry("tui.palette").add("muted", _boom)
        api.registry("tui.glyphs").add("ok", 7)
        api.registry("tui.glyphs").add("fail", ("a", "b"))

    record = plugin(activate)
    assert palette() == load_theme("dark").palette
    assert glyphs() == theming.UNICODE_GLYPHS
    assert len(record.errors) == 4


def test_a_plugin_cannot_colour_no_color_nor_draw_unicode_on_an_ascii_terminal(plugin):
    def activate(api):
        api.registry("tui.palette").add("accent", "#123456")
        api.registry("tui.palette").add("brand", "#123456")
        api.registry("tui.glyphs").add("ok", "✔")
        api.registry("tui.glyphs").add("fail", "X")

    plugin(activate)
    use_theme(theming.BUILTIN_THEMES["no-color"].with_glyphs(theming.ASCII_GLYPHS))
    points.emit("plugins.changed")
    assert palette().accent == "none"
    assert style("brand").color is None or style("brand").color.is_default
    assert glyphs().ok == theming.ASCII_GLYPHS.ok
    assert glyphs().fail == "X"


# ── footer ───────────────────────────────────────────────────────────────────
def test_segments_are_added_replaced_moved_and_removed(plugin):
    def activate(api):
        table = api.registry("tui.status.segments")
        table.add("branch", StatusSegment(5, lambda line: ("on main", "info")))
        table.add("clock", StatusSegment(-1, lambda line: "12:00", side="right"))
        table.wrap("agents", lambda own: replace(own, order=-1))
        table.remove("hint")

    plugin(activate)
    line = _footer()
    assert line.index("2 agents") < line.index("accept edits on") < line.index("on main")
    assert line.index("12:00") < line.index("opus-5.6")
    assert "for shortcuts" not in line


def test_a_failing_segment_gives_its_place_back(plugin):
    before = _footer()

    def activate(api):
        table = api.registry("tui.status.segments")
        table.add("mode", StatusSegment(0, _boom))
        table.add("extra", StatusSegment(5, lambda line: ("x", "no-such-token")))

    record = plugin(activate)
    assert _footer() == before
    _footer()
    assert len(record.errors) == 2


def test_a_narrow_footer_drops_the_highest_order_first(plugin):
    plugin(
        lambda api: api.registry("tui.status.segments").add(
            "late", StatusSegment(999, lambda line: "late words")
        )
    )
    assert "late words" in _footer(width=120)
    narrow = _footer(width=60)
    assert "late words" not in narrow and "accept edits on" in narrow


def test_a_permission_mode_has_a_pill_and_a_label(plugin):
    def activate(api):
        api.registry("tui.status.modes").add("yolo", ("go", "yolo on", "danger"))
        api.registry("tui.mode.labels").add("yolo", "Yolo")

    plugin(activate)
    assert "yolo on" in _footer(StatusState(mode="yolo"))
    assert mode_label("yolo") == "Yolo"


async def test_the_real_footer_widget_uses_them(plugin):
    class Line(StatusLine):
        def right_segments(self):
            return ["mine"]

        def _right(self):
            return [("mine", "accent")]

    def activate(api):
        api.replace_component("tui.status_line", Line)
        api.registry("tui.parts").add("status.second_row", lambda state, width: f"second {state.agents}")

    plugin(activate)

    class Bar(App):
        def compose(self) -> ComposeResult:
            yield StatusBar()

    app = Bar()
    async with app.run_test(size=(100, 10)) as pilot:
        app.query_one(StatusBar).set_state(**vars(STATE))
        await pilot.pause()
        screen = "\n".join(
            "".join(segment.text for segment in strip) for strip in app.screen._compositor.render_strips()
        )
    assert "mine" in screen and "second 2" in screen


# ── running line ─────────────────────────────────────────────────────────────
def test_spinner_verbs_and_tips(plugin):
    def activate(api):
        api.registry("tui.spinners").add("turn", ("a", "b"))
        verbs = api.registry("tui.verbs")
        for verb in list(verbs):
            verbs.remove(verb)
        verbs.add("Pondered", "Pondering")
        tips = api.registry("tui.tips")
        for tip in list(tips):
            tips.remove(tip)
        tips.add("mine", "Drink water")
        api.registry("tui.limits").add("running.tip_after", 1)

    plugin(activate)
    assert turn_verb(12, seed="x") == "Pondered"
    assert running_verb("Pondered") == "Pondering"
    assert running_line(0, verb="Pondering", frame=1).plain.startswith("b Pondering…")
    assert tip_for(2) == "Drink water"


# ── words and numbers ────────────────────────────────────────────────────────
def test_one_filter_sees_the_strings_of_the_chrome(plugin):
    seen: dict[str, str] = {}

    def translate(text, *, where, **_):
        seen[where] = text
        return text.replace("shortcuts", "raccourcis").replace("Careful", "Attention")

    plugin(lambda api: api.filter("tui.text", translate))
    assert "raccourcis" in _footer(StatusState())
    assert "Attention" in Notice("warning", "Careful").render(60).plain
    running_line(0, verb="Working")
    dialog_rows("Status", {}, 80)
    rule_text(40, title="Title")
    assert {"footer", "notice", "running", "dialog", "rule"} <= set(seen)


def test_a_failing_text_filter_leaves_the_words(plugin):
    before = _footer()
    record = plugin(lambda api: api.filter("tui.text", _boom))
    assert _footer() == before
    assert record.errors


def test_formatters_are_replaced_where_they_are_used(plugin):
    from agt.tui import formatters

    def activate(api):
        parts = api.registry("tui.parts")
        parts.add("format.tokens", lambda count, *a, **k: f"<{count}>")
        parts.add("format.cost", lambda *a, **k: "free")
        parts.add("format.model", _boom)
        api.registry("tui.status.tokens").add("running", "danger")

    before = formatters.short_model("claude-opus-5-6")
    plugin(activate)
    assert formatters.compact_token_count(1200) == "<1200>"
    assert formatters.cost_text(1.5) == "free"
    assert formatters.short_model("claude-opus-5-6") == before
    assert status_token("running") == "danger"
    assert agent_label({"name": "a", "status": "running"}).spans[0].style == style("danger")


async def test_pages_and_counts_follow_the_statuses_of_plugins(plugin, tui_app):
    app, pilot = tui_app
    session = (await app.runtime.request("session.create", {"name": "s"}))["session"]["id"]
    rows = [
        {"id": "t1", "title": "one", "status": "reviewing"},
        {"id": "t2", "title": "two", "status": "completed"},
    ]

    async def drawn() -> list:
        await app.navigator.navigate("tasks")
        await pilot.pause()
        page = app.screen
        real = app.runtime.request

        async def request(method, payload=None, **kwargs):
            return {"tasks": rows} if method == "task.list" else await real(method, payload, **kwargs)

        app.runtime.request = request
        try:
            await page.refresh_data()
        finally:
            app.runtime.request = real
        table = page.query_one("#tasks-table")
        return [table.get_row(row["id"])[3].style for row in rows]

    app.current_session_id = session
    app.state.replace_agents([{"id": "a1", "session_id": session, "parent_id": "root", "status": "reviewing"}])
    own = [style("muted"), style("success")]
    assert await drawn() == own
    assert (app.live_agent_count(), app.state.running_agents()) == (0, 0)

    def activate(api):
        api.registry("tui.status.tokens").add("reviewing", "accent")
        api.registry("agent.active_statuses").add("reviewing", True)

    record = plugin(activate)
    assert await drawn() == [style("accent"), own[1]]
    app.current_session_id = session
    app.state.replace_agents([{"id": "a1", "session_id": session, "parent_id": "root", "status": "reviewing"}])
    assert (app.live_agent_count(), app.state.running_agents()) == (1, 1)
    host.unload(record.name)
    assert await drawn() == own
    assert (app.live_agent_count(), app.state.running_agents()) == (0, 0)


async def test_the_footers_window_is_the_one_of_the_sessions_model(plugin, tui_app, runtime):
    app, _pilot = tui_app
    configured = runtime.config.model.context_window

    async def window() -> int:
        app.state.runtime_status = await runtime.status()
        return app.status_state().context_window

    app.set_session_model(None, {"model": "big"})
    assert await window() == configured
    record = plugin(lambda api: api.registry("models").add("big", {"context_window": 3_000_000}))
    assert await window() == 3_000_000
    app.set_session_model(None, {"model": "another"})
    assert await window() == configured
    app._session_models.clear()
    assert await window() == configured
    host.unload(record.name)
    app.set_session_model(None, {"model": "big"})
    assert await window() == configured


# ── notices and notifications ────────────────────────────────────────────────
def test_notice_kinds_and_filter(plugin):
    def activate(api):
        api.registry("tui.notice.kinds").add("party", NoticeKind("accent", "Party:", "*"))
        api.filter("tui.notice", lambda notice, **_: NONE if notice.title == "spam" else notice)

    plugin(activate)
    assert severity_of("party") == "party"
    assert Notice(severity_of("party"), "Hi").render(40).plain.lstrip().startswith("* Hi")
    assert Notice("info", "spam").render(40).plain == ""
    assert "Careful" in Notice("info", "Careful").render(40).plain


def test_an_event_can_make_news(plugin):
    def activate(api):
        news = api.registry("tui.notifications")
        news.add("task.done", Notification(lambda event: ("information", f"done {event['id']}", "")))
        news.add("agent.failed", Notification(_boom, "agent_failed"))

    plugin(activate)
    assert notice_for({"event_type": "task.done", "id": 3}, {}) == ("information", "done 3", "")
    failed = notice_for({"event_type": "agent.failed", "agent_id": "a1"}, {})
    assert failed == ("error", "agent a1 failed", "")
    assert notice_for({"event_type": "agent.failed"}, {"agent_failed": False}) is None


# ── the status dialog ────────────────────────────────────────────────────────
def test_a_tab_of_the_dialog(plugin):
    def activate(api):
        tabs = api.registry("tui.dialog.tabs")
        tabs.add("Mine", Section(5, lambda snapshot, width: f"hello {width}"))
        tabs.add("Usage", Section(20, _boom))
        tabs.remove("Stats")

    own = [row.plain for row in dialog_rows("Usage", {}, 80)]
    plugin(activate)
    assert list(TABS) == ["Status", "Mine", "Config", "Usage"]
    assert any("hello" in row.plain for row in dialog_rows("Mine", {}, 80))
    assert len(dialog_rows("Usage", {}, 80)) == len(own)
