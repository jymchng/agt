"""What the seams cost when no plugin uses them: counted in calls, never timed."""

from __future__ import annotations

import subprocess
import sys
from collections import Counter
from collections.abc import Callable
from typing import Any

from agt.plugins import points
from agt.seams import operation
from agt.tui.statusline import StatusLine, StatusState
from agt.tui.transcript import Transcript

#: What drawing may ask: each of these is one dictionary lookup.
_ONE_LOOKUP = {
    "agt.plugins.points.Points.has",
    "agt.plugins.registry.Registry.layered",
    "agt.plugins.registry.Registry.own",
}


def _calls(fn: Callable[[], Any]) -> Counter[str]:
    """How often each Python function runs during ``fn()``, as ``module.qualname``."""
    fn()  # what is worked out once and kept is not a cost per use
    found: Counter[str] = Counter()

    def seen(frame: Any, event: str, _arg: Any) -> None:
        if event == "call":
            found[f"{frame.f_globals.get('__name__', '?')}.{frame.f_code.co_qualname}"] += 1

    before = sys.getprofile()
    sys.setprofile(seen)
    try:
        fn()
    finally:
        sys.setprofile(before)
    return found


def _kernel(found: Counter[str]) -> dict[str, int]:
    return {name: count for name, count in found.items() if name.startswith("agt.plugins.")}


def test_a_point_without_handlers_is_one_call() -> None:
    def work() -> int:
        return 1

    run = operation("test.fast_path")(work)
    try:
        assert _kernel(_calls(lambda: points.emit("test.fast_path", a=1))) == {"agt.plugins.points.Points.emit": 1}
        assert _kernel(_calls(lambda: points.apply("test.fast_path", 1, a=1))) == {
            "agt.plugins.points.Points.apply": 1
        }
        assert _kernel(_calls(run)) == {"agt.plugins.points.Points.call": 1}
    finally:
        points.declared.pop(("around", "test.fast_path"))


def test_drawing_asks_the_kernel_only_whether_anybody_is_there() -> None:
    """Rows and the footer never go through a layered lookup, a view or a filter."""
    transcript = Transcript()
    transcript.collapse_tools = False
    transcript.add_user("question")
    transcript.add_agent("An **answer** with `code`.", seconds=2.0)
    transcript.add_tool("Bash", "make test", output="ok", duration_ms=1200)
    transcript.add_notice("info", "note")
    footer = StatusLine(StatusState(mode="acceptEdits", model="gpt-6-luna"))

    rows = _calls(lambda: transcript.render(80))
    frame = _calls(lambda: footer.render(110))

    assert set(_kernel(rows)) <= _ONE_LOOKUP
    assert set(_kernel(frame)) <= _ONE_LOOKUP
    # The footer's table is put in order when it changes, not on every frame, and
    # agt's own colours are not parsed again to be checked.
    assert frame["agt.tui.parts.entries"] == 0
    assert rows["agt.tui.theme._active"] == frame["agt.tui.theme._active"] == 0
    assert rows["agt.tui.theme.Palette.get"] == frame["agt.tui.theme.Palette.get"] == 0


def test_the_patcher_is_loaded_by_the_first_patch() -> None:
    script = (
        "import sys, agt.plugins as p\n"
        "assert 'agt.plugins.patching' not in sys.modules\n"
        "assert p.patcher.active() == []\n"
        "assert p.host.report == p.points.report\n"
    )
    subprocess.run([sys.executable, "-c", script], check=True, timeout=120)
