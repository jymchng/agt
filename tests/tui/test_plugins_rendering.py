"""Everything a transcript row is made of can be changed by a plugin (docs/plugins/tui-rendering.md)."""

from __future__ import annotations

import re

import pytest
from rich.panel import Panel
from rich.text import Text
from textual.widgets import Static

from agt.plugins import host, points
from agt.tui.context_rows import context_rows
from agt.tui.diff import render_diff
from agt.tui.items import fill_transcript
from agt.tui.live_tail import LiveTails, LiveTailTicker
from agt.tui.markdown import Block, Inline, MarkdownRenderer, markdown_rows
from agt.tui.parts import LIMITS, PARTS, Section
from agt.tui.sanitize import sanitize
from agt.tui.syntax import highlight, language_of
from agt.tui.tool_result import result_summary
from agt.tui.transcript import ToolTraits, Transcript, TranscriptEntry, tool_row

DIFF = "diff --git a/x.py b/x.py\n--- a/x.py\n+++ b/x.py\n@@ -1,2 +1,2 @@\n a\n-b\n+c\n"


def _plain(rows) -> str:
    return "\n".join(row.plain for row in rows)


def _conversation() -> Transcript:
    transcript = Transcript()
    transcript.add_user("hello")
    transcript.add_tool("Bash", "make test", output="ok", duration_ms=1200)
    transcript.add_agent("The **answer**.", seconds=2.0)
    return transcript


def _boom(*_args, **_kwargs):
    raise RuntimeError("boom")


@pytest.fixture
def unchanged():
    """The surfaces below draw exactly the same before a plugin and after it unloads."""

    def draw() -> str:
        expanded = _conversation()
        expanded.collapse_tools = False
        for entry in expanded.entries:
            entry.timestamp = 1.0
        report = {"window": 1000, "used": 700, "pct": 70.0, "categories": {"messages": 700}, "free": 300}
        return "\n".join(
            (
                _plain(expanded.render(80)),
                _plain(markdown_rows("# T\n\n- a `b`\n\n```py\nx = 1\n```", 40)),
                _plain(render_diff(DIFF, 40)),
                _plain(context_rows(report, 80)),
            )
        )

    before = draw()
    yield
    for name in list(host.plugins):
        host.unload(name)
    assert draw() == before


pytestmark = pytest.mark.usefixtures("unchanged")


# ── rows by kind ─────────────────────────────────────────────────────────────
def test_a_plugin_draws_a_kind_of_row(plugin):
    record = plugin(
        lambda api: api.registry("tui.rows").wrap(
            "user", lambda old: lambda transcript, entry, width: [Text(f"YOU> {entry.text}")]
        )
    )
    assert "YOU> hello" in _plain(_conversation().render(60))
    host.unload(record.name)
    assert "YOU>" not in _plain(_conversation().render(60))


def test_a_row_may_be_any_rich_renderable(plugin):
    plugin(lambda api: api.registry("tui.rows").add("card", lambda _t, entry, _w: Panel(entry.text)))
    rows = Transcript().render_entry(TranscriptEntry("card", text="inside"), 30)
    assert len(rows) == 3 and "inside" in rows[1].plain
    assert all(row.cell_len <= 30 for row in rows)


@pytest.mark.parametrize("renderer", [_boom, lambda *_a, **_k: 7, lambda *_a, **_k: [None]])
def test_a_broken_renderer_falls_back_and_is_reported_once(plugin, renderer):
    own = _plain(_conversation().render(60))
    record = plugin(lambda api: [api.registry("tui.rows").add(kind, renderer) for kind in ("user", "agent")])
    transcript = _conversation()
    for _repaint in range(5):
        assert _plain(transcript.render(60)).splitlines()[0] == own.splitlines()[0]
    assert len(record.errors) == 2, record.errors


def test_lines_and_entries_are_filtered(plugin):
    def activate(api):
        @api.filter("tui.row.lines")
        def mark(rows, *, entry, **_context):
            return [Text(f"[{entry.kind}]"), *rows]

        @api.filter("tui.transcript.entries")
        def no_prompts(entries, **_context):
            return [entry for entry in entries if entry.kind != "user"]

    plugin(activate)
    text = _plain(_conversation().render(60))
    assert "[agent]" in text and "hello" not in text


def test_a_filter_that_returns_rubbish_changes_nothing(plugin):
    own = _plain(_conversation().render(60))

    def activate(api):
        api.filter("tui.row.lines", lambda _rows, **_context: 3)
        api.filter("tui.transcript.entries", lambda _entries, **_context: ["x"])

    plugin(activate)
    assert _plain(_conversation().render(60)).splitlines()[:3] == own.splitlines()[:3]


# ── tools ────────────────────────────────────────────────────────────────────
def test_a_plugin_draws_its_own_tool_from_the_recorded_call(plugin):
    def activate(api):
        api.registry("tui.tool.traits").add("Weather", ToolTraits(collapse=False))

        def weather(draw, tool, args, *, details, **fields):
            return [*draw(tool, args, **fields)[:1], Text(f"  {details['data']['sky']} in {details['input']['city']}")]

        api.registry("tui.tool.rows").add("Weather", weather)

    record = plugin(activate)
    items = [
        {"kind": "user", "seq": 1, "content": "weather?", "payload": {}},
        {
            "kind": "tool_use",
            "seq": 2,
            "payload": {"tool": "Weather", "tool_use_id": "u1", "input": {"city": "Oslo\x1b[31m"}},
        },
        {
            "kind": "tool_result",
            "seq": 3,
            "content": "ok",
            "payload": {"tool_use_id": "u1", "data": {"sky": "clear"}},
        },
        {"kind": "assistant", "role": "assistant", "seq": 4, "content": "Clear.", "payload": {}},
    ]
    transcript = Transcript()
    fill_transcript(transcript, items)
    text = _plain(transcript.render(60))
    assert "  clear in Oslo\n" in text  # shown in the collapsed view, and sanitised
    assert "Ran 1 shell command" not in text
    host.unload(record.name)
    assert "clear in Oslo" not in _plain(transcript.render(60))
    assert "Ran 1 shell command" in _plain(transcript.render(60))


def test_a_plugin_restyles_a_built_in_tool_everywhere(plugin):
    own = tool_row("Bash", "ls", output="a")
    plugin(
        lambda api: api.registry("tui.tool.rows").add(
            "Bash", lambda draw, tool, args, **fields: [Text("$ " + args), *draw(tool, args, **fields)[1:]]
        )
    )
    assert tool_row("exec", "ls")[0].plain == "$ ls"  # by verb
    tails = LiveTails()
    tails.start("x", tool="Bash", command="sleep 9")
    assert tails.render(60)[0].plain == "$ sleep 9"
    plugin(lambda api: api.registry("tui.tool.rows").add("Bash", _boom, priority=9), name="broken")
    assert _plain(tool_row("Bash", "ls", output="a")) == _plain(own)


def test_verbs_groups_words_and_limits(plugin):
    def activate(api):
        api.registry("tui.tool.verbs").add("deploy", "Ship")
        api.registry("tui.tool.traits").add("Ship", ToolTraits(bracket=True, group="ships"))
        api.registry("tui.tool.groups").add("ships", ("shipped", "service", "services"))
        api.registry("tui.tool.results").add("deploy", lambda call: f"live: {call.output}")
        api.registry("tui.limits").add("tool.output_rows", 2)

    plugin(activate)
    rows = tool_row("deploy", "api", output="a\nb\nc\nd\ne")
    assert rows[0].plain.endswith("Ship(api)")
    assert "live: a" in rows[1].plain
    assert rows[-1].plain.strip().startswith("… +3 lines")
    transcript = Transcript()
    transcript.add_tool("deploy", "api")
    transcript.add_tool("deploy", "web")
    assert transcript.render(80)[0].plain.startswith("  Shipped 2 services")


def test_a_wrong_value_in_a_table_is_ignored(plugin):
    own = _plain(tool_row("Bash", "ls", output="a\n" * 20))

    def activate(api):
        api.registry("tui.limits").add("tool.output_rows", "many")
        api.registry("tui.tool.verbs").wrap("bash", _boom)
        api.registry("tui.tool.traits").add("Bash", {"bracket": False})
        api.registry("tui.tool.groups").add("commands", 5)

    record = plugin(activate)
    assert _plain(tool_row("Bash", "ls", output="a\n" * 20)) == own
    assert "Ran 1 shell command" in _plain(_conversation().render(80))
    assert len(record.errors) == 4


def test_a_part_is_replaced_wrapped_and_removed(plugin):
    def activate(api):
        parts = api.registry("tui.parts")
        parts.wrap("turn.verb", lambda _old: lambda _seconds, **_kwargs: "Pondered")
        parts.add("result.rejected", lambda reason="": "nope")
        parts.remove("tool.output")

    plugin(activate)
    assert "Pondered for 2s" in _plain(_conversation().render(60))
    assert "nope" in _plain(tool_row("Bash", "ls", rejected=True))
    assert len(tool_row("Bash", "ls", output="a\nb\nc")) == 2


# ── items ────────────────────────────────────────────────────────────────────
def test_a_plugin_draws_its_own_item_kind_in_log_order(plugin):
    def activate(api):
        api.registry("tui.item.kinds").add(
            "weather", lambda _draw, transcript, item: transcript.add_notice("info", item["content"])
        )
        api.registry("tui.item.kinds").add("assistant", lambda draw, transcript, item: draw())

    plugin(activate)
    items = [
        {"kind": "user", "seq": 1, "content": "one"},
        {"kind": "weather", "seq": 2, "content": "sunny"},
        {"kind": "assistant", "role": "assistant", "seq": 3, "content": "two"},
        {"kind": "weather", "seq": 4, "content": "rain"},
    ]
    transcript = Transcript()
    fill_transcript(transcript, items)
    assert [entry.text for entry in transcript.entries] == ["one", "sunny", "two", "rain"]


def test_a_failing_item_builder_leaves_agts_own_entry(plugin):
    def half(_draw, transcript, _item):
        transcript.add_notice("info", "half")
        raise RuntimeError("boom")

    plugin(lambda api: api.registry("tui.item.kinds").add("user", half))
    transcript = Transcript()
    fill_transcript(transcript, [{"kind": "user", "seq": 1, "content": "one"}])
    assert [entry.text for entry in transcript.entries] == ["one"]


def test_items_are_filtered(plugin):
    plugin(lambda api: api.filter("tui.items", lambda items, **_context: items[1:]))
    transcript = Transcript()
    fill_transcript(transcript, [{"kind": "user", "content": "a"}, {"kind": "user", "content": "b"}])
    assert [entry.text for entry in transcript.entries] == ["b"]


# ── markdown and code ────────────────────────────────────────────────────────
def test_markdown_blocks_inline_and_fences(plugin):
    def table(lines, index):
        end = index
        while end < len(lines) and lines[end].startswith("|"):
            end += 1
        return (end - index, lines[index:end]) if end > index else None

    def activate(api):
        api.registry("tui.markdown.blocks").add("table", Block(table, lambda rows, w, indent: f"{indent}<{len(rows)}>"))
        api.registry("tui.markdown.inline").add(
            "mention", Inline(re.compile(r"@(\w+)"), lambda match: (match[1].upper(), "bold"))
        )
        api.registry("tui.markdown.inline").remove("strike")
        api.registry("tui.markdown.fences").add("mermaid", lambda code, tag, *, width, indent: f"{indent}~{code}~")

    plugin(activate)
    assert _plain(markdown_rows("|a|\n|b|\nhi @ann", 40)) == "<2>\nhi ANN"
    assert _plain(markdown_rows("~~a~~ **b**", 40)) == "~~a~~ b"
    assert _plain(markdown_rows("```mermaid\nA-->B\n```\n```py\nx\n```", 40)) == "~A-->B~\n  x"


def test_broken_markdown_plugins_cost_nothing_but_themselves(plugin):
    source = "# T\n\ntext **b**\n\n```py\nx = 1\n```"
    own = _plain(markdown_rows(source, 40))

    def activate(api):
        api.registry("tui.markdown.blocks").add("bad", Block(_boom, _boom))
        api.registry("tui.markdown.blocks").add("heading", Block(lambda lines, i: (1, None), _boom))
        api.registry("tui.markdown.inline").add("bold", _boom)
        api.registry("tui.markdown.inline").add("bad", "not a rule")
        api.registry("tui.markdown.fences").add("*", _boom)
        api.registry("tui.syntax.highlighters").add("python", lambda _line, _language: [("other", "plain")])

    record = plugin(activate)
    assert _plain(markdown_rows(source, 40)) == own
    assert record.errors


def test_cached_markdown_is_drawn_again_when_plugins_change(plugin):
    renderer = MarkdownRenderer()
    first = renderer.render("# T", 40)
    assert renderer.render("# T", 40) is first
    record = plugin(
        lambda api: api.registry("tui.markdown.blocks").wrap(
            "heading", lambda old: Block(old.match, lambda match, w, indent: f"= {match[2]} =")
        )
    )
    assert _plain(renderer.render("# T", 40)) == "= T ="
    host.unload(record.name)
    assert _plain(renderer.render("# T", 40)) == "T"


def test_a_language_is_added_and_a_highlighter_replaced(plugin):
    def activate(api):
        api.registry("tui.syntax.keywords").add("lua", frozenset({"local"}))
        api.registry("tui.syntax.comments").add("lua", ("--",))
        api.registry("tui.syntax.aliases").add("luajit", "lua")
        api.registry("tui.syntax.highlighters").add("nim", lambda line, _language: [(line, "string")])

    plugin(activate)
    assert language_of("luajit") == "lua"
    tokens = [token for text, token in highlight("local x -- y", "lua") if text.strip()]
    assert tokens == ["keyword", "plain", "comment"]
    assert highlight("proc", "nim") == [("proc", "string")]


# ── diffs, sanitising, live output, /context ─────────────────────────────────
def test_diff_parts_and_limits(plugin):
    def activate(api):
        api.registry("tui.parts").wrap("diff.header", lambda _old: lambda path, _width, **_kw: f"FILE {path}")
        api.registry("tui.limits").add("diff.max_rows", 2)

    plugin(activate)
    rows = render_diff(DIFF, 40)
    assert rows[0].plain == "FILE x.py"
    assert "3 more lines" in rows[-1].plain


def test_sanitising_rules(plugin):
    def activate(api):
        api.registry("tui.sanitize.rules").remove("tabs")
        api.registry("tui.sanitize.rules").add("secrets", lambda text, _tab, _report: text.replace("hunter2", "****"))
        api.filter("tui.sanitize.text", lambda text, **_context: text.replace("darn", "d—n"))

    record = plugin(activate)
    assert sanitize("\x1b[31mhunter2\tdarn") == "****\td—n"
    host.unload(record.name)
    assert sanitize("\x1b[31mhunter2\tdarn") == "hunter2 darn"


def test_a_broken_sanitising_rule_never_lets_an_escape_through(plugin):
    def activate(api):
        api.registry("tui.sanitize.rules").add("escapes", _boom)
        api.registry("tui.sanitize.rules").add("extra", _boom)
        api.filter("tui.sanitize.text", lambda _text, **_context: 3)

    plugin(activate)
    assert sanitize("\x1b]52;c;x\x07hi") == "hi"


def test_the_live_window_reads_its_limits_at_use_time(plugin):
    tails = LiveTails()  # built before the plugin loads
    tails.start("x", tool="Bash", command="make")
    for number in range(5):
        tails.feed("x", f"line {number}")

    def activate(api):
        api.registry("tui.limits").add("live.tail_lines", 4)
        api.registry("tui.limits").add("live.tick_seconds", 3)

    record = plugin(activate)
    assert "line 1" in _plain(tails.render(60))
    assert LiveTailTicker(lambda: None).interval == 3.0
    host.unload(record.name)
    assert "line 1" not in _plain(tails.render(60))


def test_context_sections_are_ordered_added_and_removed(plugin):
    def activate(api):
        api.registry("tui.context.sections").add("cost", Section(5, lambda _r, _w, *, expanded: "cost: 3"))
        api.registry("tui.context.sections").remove("footer")
        api.registry("tui.context.sections").add("details", Section(1, _boom))
        api.registry("tui.context.labels").add("messages", "Chatter")

    plugin(activate)
    report = {"window": 100, "used": 50, "pct": 50.0, "categories": {"messages": 50}}
    text = _plain(context_rows(report, 80))
    assert "cost: 3" in text and "Esc" not in text
    assert "Chatter: 50" in text and "Details" in text


# ── cost ─────────────────────────────────────────────────────────────────────
def test_rendering_does_not_touch_a_plugin_table_nobody_layered(monkeypatch):
    """Without a handler a seam is a dictionary lookup: no resolve, no filter run."""
    monkeypatch.setattr(type(PARTS), "resolve", _boom)
    monkeypatch.setattr(points, "apply", _boom)
    transcript = _conversation()
    transcript.collapse_tools = False
    assert "The answer." in _plain(transcript.render(60))


def test_every_limit_is_a_number():
    assert LIMITS and all(isinstance(value, int | float) for value in LIMITS.values())


def test_result_words_fall_back_by_name(plugin):
    record = plugin(lambda api: api.registry("tui.tool.results").add("Write", _boom))
    assert result_summary("Write", after="a\n", path="x/y.txt") == "Wrote 1 line to y.txt"
    assert record.errors


async def test_the_open_session_is_drawn_again_when_plugins_change(tui_app, plugin):
    """Through the real page: what is on screen follows a reload, without a new item."""
    app, pilot = tui_app
    await app.navigator.navigate("session")
    await pilot.pause()
    page = app.screen
    page._transcript.add_user("hello")
    page._redraw_transcript()

    def drawn() -> str:
        return str(page.query_one("#conversation-text", Static).render())

    assert "hello" in drawn() and "YOU>" not in drawn()
    record = plugin(lambda api: api.registry("tui.rows").add("user", lambda _t, entry, _w: f"YOU> {entry.text}"))
    points.emit("plugins.changed")
    assert "YOU> hello" in drawn()
    host.unload(record.name)
    points.emit("plugins.changed")
    assert "hello" in drawn() and "YOU>" not in drawn()
