"""The working meter: OpenCode's marquee, and the row it sits in."""

from __future__ import annotations

from agt.tui.components.working_meter import (
    FRAME_INTERVAL,
    LIT_CELLS,
    METER_CELLS,
    _compact,
    interrupt_label,
    meter_cells_at,
    usage_segment,
    working_row,
)

FILLED = "\u25a0"  # ■
EMPTY = "\u2b1d"  # ⬝


def test_meter_is_eight_cells() -> None:
    assert METER_CELLS == 8
    for frame in range(12):
        assert len(meter_cells_at(frame)) == METER_CELLS


def test_meter_lights_a_constant_run() -> None:
    """It is a marquee: the run's length never changes as it travels."""
    for frame in range(24):
        assert meter_cells_at(frame).count(FILLED) == LIT_CELLS


def test_meter_travels_one_cell_per_frame_and_wraps() -> None:
    first = meter_cells_at(0)
    assert first == FILLED * LIT_CELLS + EMPTY * (METER_CELLS - LIT_CELLS)
    for frame in range(1, METER_CELLS):
        assert meter_cells_at(frame) != meter_cells_at(frame - 1)
        # The run advances one cell per frame, so the pattern is the one that
        # starts `frame` empty cells in and wraps around.
        expected = "".join(
            FILLED if (i - frame) % METER_CELLS < LIT_CELLS else EMPTY
            for i in range(METER_CELLS)
        )
        assert meter_cells_at(frame) == expected
    # After a full turn the pattern repeats.
    assert meter_cells_at(METER_CELLS) == first
    assert meter_cells_at(METER_CELLS * 3 + 2) == meter_cells_at(2)


def test_meter_of_a_full_run_is_full() -> None:
    """The degenerate case: a run as wide as the meter never moves."""
    assert meter_cells_at(0, cells=4, lit=4) == FILLED * 4
    assert meter_cells_at(3, cells=4, lit=4) == FILLED * 4


def test_meter_with_no_lit_cells_is_empty() -> None:
    assert meter_cells_at(5, cells=8, lit=0) == EMPTY * 8


def test_frame_interval_is_slower_than_a_typical_spinner() -> None:
    assert 0.1 <= FRAME_INTERVAL <= 0.2


def test_token_counts_use_opencode_units() -> None:
    assert _compact(0) == "0"
    assert _compact(999) == "999"
    assert _compact(15_900) == "15.9K"
    assert _compact(12_800) == "12.8K"
    assert _compact(20_000) == "20K"
    assert _compact(1_234_567) == "1.2M"


def test_usage_segment_reads_tokens_and_percent() -> None:
    assert usage_segment(15_900, 200_000) == "15.9K (8%)"
    assert usage_segment(12_800, 200_000) == "12.8K (6%)"
    # No window: the count alone, and nothing at all without a count.
    assert usage_segment(15_900, 0) == "15.9K"
    assert usage_segment(0, 0) == ""


def test_working_row_matches_opencode() -> None:
    row = working_row(3, 96, tokens=15_900, window=200_000).plain
    assert row.startswith(f" {EMPTY * 3}{FILLED * 5} esc interrupt")
    assert row.rstrip().endswith("15.9K (8%)  ctrl+p commands")
    assert len(row) == 96
    assert interrupt_label() == "esc interrupt"


def test_working_row_drops_the_right_half_before_the_label() -> None:
    """A narrow row keeps the meter and its words; the facts go first."""
    narrow = working_row(3, 30, tokens=15_900, window=200_000).plain
    assert narrow.startswith(f" {EMPTY * 3}{FILLED * 5} esc interrupt")
    assert "15.9K" not in narrow
    assert "ctrl+p" not in narrow


def test_working_row_never_overflows() -> None:
    for width in range(1, 40):
        row = working_row(2, width, tokens=15_900, window=200_000).plain
        assert len(row) <= width


def test_working_row_can_carry_another_label() -> None:
    row = working_row(0, 96, label="cancelling").plain
    assert f" {FILLED * LIT_CELLS}{EMPTY * 3} cancelling" in row


# ── the braille spinner on a running tool row ────────────────────────────────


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
    assert row.startswith("\u2717 Bash pytest -q")
