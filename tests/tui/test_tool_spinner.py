"""The braille spinner in front of a running tool row."""

from __future__ import annotations


def test_tool_spinner_is_opencode_s_ten_frames() -> None:
    from agt.tui.theme import UNICODE_GLYPHS

    assert UNICODE_GLYPHS.tool_spinner == (
        "\u280b", "\u2819", "\u2839", "\u2838", "\u283c",
        "\u2834", "\u2826", "\u2827", "\u2807", "\u280f",
    )


def test_a_running_tool_row_spins_instead_of_a_bullet() -> None:
    from agt.tui.transcript import tool_row

    seen = set()
    for frame in range(10):
        row = tool_row("read_file", "src/a.py", frame=frame, width=70)[0].plain
        marker = row.split(" ", 1)[0]
        assert marker != "\u25cf"  # not the finished bullet
        assert marker != "\u2717"  # and not the failure cross
        seen.add(marker)
    # Ten frames, ten distinct glyphs: it really is animated, not a still mark.
    assert len(seen) == 10


def test_a_finished_tool_row_keeps_the_bullet_and_its_duration() -> None:
    from agt.tui.transcript import tool_row

    row = tool_row("read_file", "src/a.py", frame=3, duration_ms=12, width=70)[0].plain
    assert row.startswith("\u25cf Read src/a.py")
    assert row.rstrip().endswith("12 ms")


def test_a_failed_tool_row_never_spins() -> None:
    from agt.tui.transcript import tool_row

    row = tool_row("bash", "pytest -q", ok=False, frame=4, width=70)[0].plain
    # Claude Code brackets a command: ``✗ Bash(pytest -q)``.
    assert row.startswith("\u2717 Bash(pytest -q)")
