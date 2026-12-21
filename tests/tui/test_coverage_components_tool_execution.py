"""Coverage of the tool-activity renderer (``tool_execution``).

The widget turns ``tool.execution.*`` envelopes into quiet rows. Two layers are
tested: the pure row builders (verb, argument summary, duration, cutting, diff
preview) and the widget itself, driven with real envelopes inside a running app
so the assertions are on what the log actually holds.
"""

from __future__ import annotations

from types import SimpleNamespace

from rich.text import Text
from textual.app import App, ComposeResult
from textual.widgets import RichLog

from agt.tui.components.tool_execution import (
    ToolActivity,
    _cut,
    _detail_line,
    _duration_text,
    _output_lines,
    _result_rows,
    _tool_line,
    _verb,
    summarise_args,
)
from agt.tui.theme import glyphs, style

_DIFF = (
    "diff --git a/x.py b/x.py\n"
    "--- a/x.py\n"
    "+++ b/x.py\n"
    "@@ -1 +1 @@\n"
    "-old\n"
    "+new\n"
)


# ── the pure rows ──────────────────────────────────────────────────────────


def test_a_verb_title_cases_a_tool_name_and_never_reads_empty():
    assert _verb("") == "Tool"
    assert _verb("__") == "Tool"
    assert _verb("exec") == "Exec"
    assert _verb("my-tool") == "My Tool"
    assert _verb("read_file") == "Read File"


def test_argument_summaries_prefer_the_key_that_names_the_call():
    assert summarise_args(None) == ""
    assert summarise_args("  hi   there ") == "hi there"
    assert summarise_args({"path": "a.py", "command": "ls"}) == "a.py"
    assert summarise_args({"command": "ls -la"}) == "ls -la"
    assert summarise_args({"pattern": ""}) == ""
    assert summarise_args({"other": ["a", "b"]}) == "a b"
    assert summarise_args({"other": ("x",)}) == "x"
    assert summarise_args({"other": 42}) == "42"
    assert summarise_args({"empty": "", "also": None}) == ""
    assert summarise_args(42) == "42"


def test_a_duration_reads_in_the_shortest_unit_that_is_true():
    assert _duration_text(None) == ""
    assert _duration_text("not a number") == ""
    assert _duration_text(-5) == "0 ms"
    assert _duration_text(12) == "12 ms"
    assert _duration_text(1500) == "1.5s"
    assert _duration_text(65_000) == "1m 5s"


def test_cutting_a_target_marks_the_cut():
    assert _cut("abc", 0) == ""
    assert _cut("abc", 10) == "abc"
    cut = _cut("abcdef", 4)
    assert cut.endswith(glyphs().ellipsis)
    assert len(cut) <= 4


def test_a_tool_line_right_aligns_its_duration_and_stays_in_the_width():
    row = _tool_line("Read", "src/a.py", ok=True, duration_ms=12, width=40)
    assert row.plain.startswith(f"{glyphs().bullet} Read src/a.py")
    assert row.plain.endswith("12 ms")
    assert row.cell_len == 40 or row.cell_len <= 40
    assert row.cell_len >= 39, "the duration is pushed to the right edge"

    running = _tool_line("Bash", "make test", ok=True, width=40, running=True)
    assert running.plain.endswith(glyphs().ellipsis)

    failed = _tool_line("Exec", "boom", ok=False, width=10)
    assert failed.plain.startswith(glyphs().fail)
    assert failed.cell_len <= 10, "an over-long row is truncated to the width"


def test_a_detail_line_is_danger_styled_for_a_failure():
    ok = _detail_line("fine", ok=True)
    bad = _detail_line("  boom  happened ", ok=False)
    assert "boom happened" in bad.plain
    assert bad.spans[-1].style == style("danger")
    assert ok.spans[-1].style == style("muted")


def test_a_unified_diff_result_is_drawn_as_a_numbered_preview():
    rows = _result_rows(_DIFF, ok=True, width=60)
    assert rows
    assert rows[0].plain.startswith(glyphs().elbow)
    body = "\n".join(row.plain for row in rows)
    assert "new" in body

    # A diff longer than the preview cap ends with a counted elision.
    long_diff = _DIFF.replace("+new\n", "".join(f"+line {n}\n" for n in range(80)))
    capped = _result_rows(long_diff, ok=True, width=60)
    assert any(f"+{len(capped) - 1} lines" in row.plain or "lines" in row.plain for row in capped)
    assert "lines" in capped[-1].plain


def test_output_lines_show_the_head_on_success_and_the_tail_on_failure():
    output = "\n".join(f"line {n}" for n in range(20))
    head = _output_lines(output, ok=True, width=40)
    tail = _output_lines(output, ok=False, width=40)
    assert head[0].plain.lstrip().startswith(glyphs().elbow)
    assert "line 0" in head[0].plain
    assert "line 0" not in tail[0].plain, "a failure shows where it ended"
    assert "line 19" in tail[-1].plain
    assert _output_lines("   ", ok=True) == []
    assert _output_lines("", ok=True) == []


# ── the widget ────────────────────────────────────────────────────────────


class _Harness(App):
    def compose(self) -> ComposeResult:
        yield ToolActivity()


def _log_text(activity: ToolActivity) -> str:
    log = activity.query_one("#tool-log", RichLog)
    return "\n".join(getattr(strip, "text", str(strip)) for strip in log.lines)


async def test_a_started_then_completed_call_is_one_pending_row_settled():
    app = _Harness()
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        activity = app.query_one(ToolActivity)
        activity.on_tool_event(
            {
                "event_type": "tool.execution.started",
                "payload": {"execution_id": "e1", "tool": "read_file", "args": {"path": "a.py"}},
            }
        )
        assert activity._pending["e1"] == {"tool": "read_file", "target": "a.py"}
        activity.on_tool_event(
            {
                "event_type": "tool.execution.completed",
                "payload": {"execution_id": "e1", "duration_ms": 12, "result": "1 line"},
            }
        )
        assert activity._pending == {}
        text = _log_text(activity)
        assert "Read File a.py" in text
        assert "12 ms" in text


async def test_a_completed_call_can_carry_its_own_args_and_a_failed_one_its_error():
    app = _Harness()
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        activity = app.query_one(ToolActivity)
        activity.on_tool_event(
            {
                "event_type": "tool.execution.completed",
                "payload": {
                    "execution_id": "e2",
                    "tool": "bash",
                    "args": {"command": "make test"},
                    "result": "ok",
                },
            }
        )
        activity.on_tool_event(
            {
                "event_type": "tool.execution.failed",
                "payload": {
                    "execution_id": "e3",
                    "tool": "exec",
                    "args": {"command": "false"},
                    "error": "exit 1",
                },
            }
        )
        activity.on_tool_event(
            {
                "event_type": "tool.execution.failed",
                "payload": {"execution_id": "e4", "tool": "exec"},
            }
        )
        text = _log_text(activity)
        assert "Bash(make test)" in text or "Bash (make test)" in text or "make test" in text
        assert "exit 1" in text
        assert "failed" in text, "an error with no words still says something"


async def test_an_unknown_or_malformed_envelope_is_ignored():
    app = _Harness()
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        activity = app.query_one(ToolActivity)
        before = _log_text(activity)
        activity.on_tool_event("not a dict")
        activity.on_tool_event({"event_type": "tool.execution.progress", "payload": {}})
        activity.on_tool_event(
            {"event_type": "tool.execution.started", "payload": "not a mapping"}
        )
        after = _log_text(activity)
        assert "Tool" in after, "a malformed payload still draws a row from its defaults"
        assert before == "" or before in after


async def test_clear_forgets_pending_calls_and_empties_the_log():
    app = _Harness()
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        activity = app.query_one(ToolActivity)
        activity.on_tool_event(
            {
                "event_type": "tool.execution.started",
                "payload": {"execution_id": "e5", "tool": "read", "args": {"path": "x"}},
            }
        )
        assert _log_text(activity)
        activity.clear()
        assert activity._pending == {}
        assert _log_text(activity) == ""


def test_events_without_a_mounted_log_are_dropped():
    activity = ToolActivity()
    activity.on_tool_event({"event_type": "tool.execution.started", "payload": {}})
    assert activity._pending == {}, "nothing was drawn, so nothing is pending"


def test_writing_a_row_that_the_log_refuses_does_not_raise():
    activity = ToolActivity()

    class _Refuses:
        def write(self, _row):
            raise RuntimeError("closed")

    activity._write(_Refuses(), [Text("x")])  # must not raise


def test_the_width_falls_back_when_nothing_has_been_laid_out():
    activity = ToolActivity()
    zero = SimpleNamespace(size=SimpleNamespace(width=0))
    assert activity._width(zero) == 80

    class _Broken:
        @property
        def size(self):
            raise RuntimeError("gone")

    assert activity._width(_Broken()) == 80
