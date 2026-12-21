"""Coverage of the shared presentation formatters (``agt.tui.formatters``).

Every function here is pure, so the assertions are on the exact strings the
TUI draws: a status colour, a compact count, a cut path. The edge cases are the
ones the status line and the resume picker really meet -- an unknown status, a
count past a thousand, a stamp from another clock, a path with no directory.
"""

from __future__ import annotations

from datetime import UTC, datetime

from rich.cells import cell_len

from agt.tui.formatters import (
    compact_duration,
    compact_token_count,
    context_band,
    context_percent,
    cost_text,
    fit_or_ellipsis,
    human_size,
    meter_cells,
    middle_truncate,
    relative_time,
    short_model,
    status_token,
    wrap_display_text,
)

# ── status vocabulary ───────────────────────────────────────────────────────


def test_a_known_status_maps_to_its_token_and_anything_else_is_muted():
    assert status_token("running") == "success"
    assert status_token("  RUNNING ") == "success", "the lookup is trimmed and lowered"
    assert status_token("Failed") == "danger"
    assert status_token("idle") == "info"
    assert status_token("something-new") == "muted", "an unknown status is never guessed at"


# ── compact counts and durations ────────────────────────────────────────────


def test_a_count_past_a_thousand_climbs_one_unit_per_thousand():
    assert compact_token_count(0) == "0"
    assert compact_token_count(-5) == "0", "a negative count is clamped, not printed"
    assert compact_token_count(999) == "999"
    assert compact_token_count(1_500) == "1.5k"
    assert compact_token_count(1_000_000) == "1M", "a whole unit drops its .0"
    assert compact_token_count(2_500_000) == "2.5M"


def test_a_count_past_the_last_unit_stays_in_it():
    """``Q`` is the last unit, so a huge count stops climbing rather than crash."""
    huge = compact_token_count(10**60)
    assert huge.endswith("Q")
    assert huge.startswith("1")


def test_a_duration_shows_only_the_units_it_has():
    assert compact_duration(0) == "0s"
    assert compact_duration(59) == "59s"
    assert compact_duration(60) == "1m", "a whole minute carries no 0s"
    assert compact_duration(3600) == "1h"
    assert compact_duration(3661) == "1h 1m 1s"
    assert compact_duration(-3) == "0s"


# ── model names ─────────────────────────────────────────────────────────────


def test_a_model_without_a_provider_prefix_is_still_shortened():
    assert short_model("claude-opus-4-8") == "opus-4.8"
    assert short_model("claude-3-5") == "3-5", "only a trailing -N-N pair becomes a version"


def test_the_provider_is_kept_only_when_it_is_not_the_default():
    assert short_model("anthropic/claude-sonnet-4-5-20250929") == "sonnet-4.5"
    assert short_model("openai/gpt-4o") == "openai/gpt-4o"
    assert short_model("openai/gpt-4o", "openai") == "gpt-4o"


# ── cutting to cells ───────────────────────────────────────────────────────


def test_cutting_cells_handles_both_ends_and_an_empty_room():
    from agt.tui.formatters import cut_cells

    assert cut_cells("abcdef", 0) == ""
    assert cut_cells("abc", 10, from_end=True) == "abc", "everything fits: the tail order is restored"
    assert cut_cells("abcdef", 3, from_end=True) == "def"
    assert cut_cells("abcdef", 3) == "abc"


def test_fit_or_ellipsis_keeps_the_head_and_marks_the_cut():
    assert fit_or_ellipsis("short", 10) == "short"
    assert fit_or_ellipsis("anything", 0) == ""
    cut = fit_or_ellipsis("web-refactor-a", 8)
    assert cut.endswith("…")
    assert cell_len(cut) <= 8
    assert cut.startswith("web-")


def test_middle_truncate_keeps_the_last_segment_when_that_is_all_that_fits():
    cut = middle_truncate("src/verylongfilename.py", 10)
    assert cut.startswith("…")
    assert cut.endswith(".py")
    assert cell_len(cut) <= 10


def test_middle_truncate_cuts_the_head_before_the_filename():
    cut = middle_truncate("verylongdirectoryname/file.py", 20)
    assert "…" in cut
    assert cut.endswith("/file.py")
    assert cell_len(cut) <= 20
    assert middle_truncate("a/b.py", 40) == "a/b.py", "it fits: nothing is cut"


def test_wrapping_plain_text_never_drops_a_word():
    rows = wrap_display_text("one two three four", 9)
    assert " ".join(rows).split() == ["one", "two", "three", "four"]


# ── the context meter ──────────────────────────────────────────────────────


def test_context_percent_needs_both_numbers():
    assert context_percent(0, 200_000) is None
    assert context_percent(1_000, 0) is None
    assert context_percent(50_000, 200_000) == 25


def test_the_context_band_changes_at_sixty_and_eighty_five():
    assert context_band(0) == "success"
    assert context_band(59) == "success"
    assert context_band(60) == "warning"
    assert context_band(84) == "warning"
    assert context_band(85) == "danger"
    assert context_band(100) == "danger"


def test_the_meter_never_draws_a_filled_cell_for_nothing():
    assert meter_cells(0) == 0
    assert meter_cells(1) == 1, "any use fills at least one cell"
    assert meter_cells(80) == 4
    assert meter_cells(100) == 5
    assert meter_cells(150) == 5, "it is capped at the bar's width"


# ── cost and time ─────────────────────────────────────────────────────────


def test_a_cost_is_drawn_only_when_the_daemon_priced_it():
    assert cost_text(0.4, "unknown") == ""
    assert cost_text(0.4, "authoritative") == "$0.40"
    assert cost_text(0.4, "estimated") == "~$0.40", "an estimate says so"


def test_a_naive_stamp_is_read_as_utc_and_a_future_one_as_just_now():
    now = datetime(2026, 12, 21, 12, 0, tzinfo=UTC)
    assert relative_time("2026-12-21T11:00:00", now=now) == "1 hour ago"
    assert relative_time("2026-12-21T11:59:30Z", now=now) == "30 seconds ago"
    assert relative_time("2026-12-21T12:00:04+00:00", now=now) == "just now"
    assert relative_time("2026-12-19T12:00:00+00:00", now=now) == "2 days ago"
    assert relative_time("2026-12-21T11:30:00+00:00", now=now) == "30 minutes ago"


def test_an_unreadable_stamp_is_omitted_not_guessed():
    assert relative_time("") == ""
    assert relative_time("not a date") == ""


def test_a_size_uses_decimal_units_with_no_space():
    assert human_size(0) == "0B"
    assert human_size(812) == "812B"
    assert human_size(23_100) == "23.1KB"
    assert human_size(1_200_000) == "1.2MB"
    assert human_size(2_500_000_000) == "2.5GB"
