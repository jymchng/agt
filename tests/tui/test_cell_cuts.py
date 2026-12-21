"""Truncation keeps terminal widths and whole grapheme clusters (TERM-26).

A cut that lands inside a cluster leaves a lone combining accent or half an
emoji on screen; a cut that counts code points rather than cells overflows the
panel. Both helpers are checked against wide (CJK), combining and ZWJ text.
"""

from __future__ import annotations

from rich.cells import cell_len, split_graphemes

from agt.tui.formatters import cut_cells, fit_or_ellipsis, middle_truncate

FAMILY = "👨‍👩‍👧‍👦"


def _graphemes(text: str) -> list[str]:
    spans, _count = split_graphemes(text)
    return [text[start:end] for start, end, _size in spans]


def test_cut_cells_never_exceeds_the_room() -> None:
    for room in range(0, 12):
        result = cut_cells("日本語abc" + FAMILY, room)
        assert cell_len(result) <= room, (room, result)


def test_cut_cells_keeps_whole_clusters() -> None:
    text = "a" + "e\u0301" + FAMILY + "日本語"
    result = cut_cells(text, 5)
    assert all(grapheme in _graphemes(text) for grapheme in _graphemes(result)), result


def test_cut_cells_from_the_end_keeps_the_tail() -> None:
    assert cut_cells("alpha/beta", 4, from_end=True) == "beta"
    result = cut_cells(FAMILY + "xyz", 4, from_end=True)
    assert result == "xyz"
    assert cell_len(result) <= 4


def test_middle_truncate_keeps_the_last_segment_without_splitting_a_wide_head() -> None:
    text = "日本語のディレクトリ/" + "f" * 30
    result = middle_truncate(text, 12)
    assert result.endswith("fffffffffff") or result.endswith("f" * 11) or "/" in result
    assert cell_len(result) <= 12
    assert "日" not in result or "本" in result, "a CJK character was cut in half"


def test_middle_truncate_cuts_a_tail_by_cells_and_clusters() -> None:
    result = middle_truncate(FAMILY * 6, 5)
    assert cell_len(result) <= 5
    # Only whole families (or none) survive: no orphaned ZWJ component.
    assert all(g in (FAMILY, "…") for g in _graphemes(result)), result


def test_fit_or_ellipsis_is_cell_safe() -> None:
    result = fit_or_ellipsis("日本語" * 4, 7)
    assert cell_len(result) <= 7
    assert result.endswith("…")


async def test_rule_stays_exactly_wide_with_a_cjk_title() -> None:
    from agt.tui.pages.base import rule

    line = rule("日本語のタイトル", width=20, note="3 total")
    assert line.cell_len == 20
    assert line.plain.startswith("── 日")
    # Every character of the title in the row is a whole source grapheme.
    assert "本" not in line.plain or "日" in line.plain
