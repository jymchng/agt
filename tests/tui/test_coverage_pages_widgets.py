"""Shared chrome widgets: rules, headings, badges, key/value rows, table styling.

These are the pieces every page composes, so the tests are about what they
*draw* (the rule's exact width, the heading's note, the aligned rows) rather
than about the constructors existing. ``RuleLine`` and ``SectionHeading``
repaint from ``on_mount``/``on_resize`` and from their setters, which is where
a change can silently stop reaching the screen, so each is driven inside a
real Textual app and read back from its renderable.
"""

from __future__ import annotations

from textual.app import App

from agt.tui.widgets import (
    RuleLine,
    SectionHeading,
    badge,
    fit,
    kv_rows,
    rule_text,
    style_table,
)


def _plain(renderable) -> str:
    return renderable.plain if hasattr(renderable, "plain") else str(renderable)


# ── fit ─────────────────────────────────────────────────────────────────────


def test_fit_returns_a_non_positive_width_as_empty() -> None:
    assert fit("anything", 0) == ""
    assert fit("anything", -3) == ""


def test_fit_leaves_text_that_already_fits_alone() -> None:
    assert fit("short", 10) == "short"
    assert fit("exactly10!", 10) == "exactly10!"


def test_fit_cuts_long_text_with_the_theme_ellipsis() -> None:
    from agt.tui.theme import glyphs

    out = fit("a much longer line", 8)
    assert out.endswith(glyphs().ellipsis)
    assert len(out) <= 8
    # The tail is dropped, never the head: a file path stays recognisable.
    assert out.startswith("a much")


def test_fit_is_cell_aware_for_wide_characters() -> None:
    from rich.cells import cell_len

    out = fit("日本語のテキストです", 7)
    assert cell_len(out) <= 7


# ── rule_text ──────────────────────────────────────────────────────────────


def test_rule_text_without_a_title_is_just_a_rule() -> None:
    from agt.tui.theme import glyphs

    line = rule_text(12)
    assert line.plain == glyphs().rule * 12


def test_rule_text_carries_title_and_note() -> None:
    line = rule_text(40, title="sessions", note="3 total")
    text = line.plain
    assert "sessions" in text
    assert " 3 total " in text
    assert text.endswith("─")
    assert len(text) <= 40


def test_rule_text_fills_to_its_width_when_the_parts_fit() -> None:
    line = rule_text(80, title="short", note="a note")
    assert len(line.plain) == 80


def test_rule_text_never_drops_a_part_to_make_the_width() -> None:
    """A width too small for the parts leaves no fill, but loses no words."""
    line = rule_text(5, title="a very long section title", note="a note")
    assert "a very long section title" in line.plain
    assert "a note" in line.plain


def test_rule_text_at_zero_width_still_draws_the_parts() -> None:
    line = rule_text(0, title="x")
    assert "x" in line.plain


# ── badge and kv_rows ───────────────────────────────────────────────────────


def test_badge_is_bold_text_in_the_named_token() -> None:
    text = badge("Safe")
    assert text.plain == "Safe"
    assert "bold" in str(text.style)


def test_kv_rows_with_no_pairs_is_empty() -> None:
    assert kv_rows([], 40).plain == ""


def test_kv_rows_align_values_under_one_label_column() -> None:
    rows = kv_rows([("id", "agt_1"), ("session", "web-refactor")], 40)
    first, second = rows.plain.split("\n")
    # Both labels sit in the same column, and both values start together.
    assert first.index("agt_1") == second.index("web-refactor")


def test_kv_rows_draw_an_em_dash_for_an_empty_value() -> None:
    rows = kv_rows([("model", ""), ("effort", "")], 40)
    assert rows.plain.count("—") == 2


# ── widgets inside an app ───────────────────────────────────────────────────


class _Chrome(App):
    def compose(self):
        yield RuleLine(title="sessions", note="2 total")
        yield SectionHeading("details", note="right")


async def test_rule_line_paints_on_mount_and_repaints_on_set_rule() -> None:
    app = _Chrome()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        rule = app.query_one(RuleLine)
        assert "sessions" in _plain(rule.render())
        rule.set_rule(title="agents", note="5")
        await pilot.pause()
        painted = _plain(rule.render())
        assert "agents" in painted and "5" in painted
        # Only the fields given are replaced; the note survives a title-only set.
        rule.set_rule(title="tasks")
        assert "tasks" in _plain(rule.render()) and "5" in _plain(rule.render())


async def test_rule_line_repaints_when_resized() -> None:
    app = _Chrome()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        rule = app.query_one(RuleLine)
        before = rule.render().plain
        await pilot.resize_terminal(40, 20)
        await pilot.pause()
        assert rule.render().plain != before


async def test_section_heading_paints_and_updates_its_note() -> None:
    app = _Chrome()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        heading = app.query_one(SectionHeading)
        assert "details" in _plain(heading.render())
        heading.set_note("changed")
        await pilot.pause()
        assert "changed" in _plain(heading.render())


async def test_rule_line_and_heading_repaint_when_the_window_resizes() -> None:
    app = _Chrome()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        heading = app.query_one(SectionHeading)
        before = heading.render().plain
        await pilot.resize_terminal(50, 20)
        await pilot.pause()
        assert heading.render().plain != before


async def test_style_table_sets_the_tui_look() -> None:
    from textual.widgets import DataTable

    class _Table(App):
        def compose(self):
            yield DataTable(id="t")

    app = _Table()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        table = app.query_one("#t", DataTable)
        style_table(table)
        assert table.show_header is True
        assert table.zebra_stripes is False
        assert table.cursor_type == "row"
        assert table.show_cursor is True
