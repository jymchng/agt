"""Transcript truncation preserves extended grapheme clusters."""

from rich.cells import cell_len

from agt.tui.transcript import _cut


def test_cut_does_not_split_combining_character():
    result = _cut("a\u0301bcdef", 3)
    assert result == "a\u0301b…"
    assert cell_len(result) <= 3


def test_cut_does_not_split_zwj_emoji():
    family = "👨‍👩‍👧‍👦"
    result = _cut(f"x{family}yz", 3)
    assert result == "x…"
    assert family not in result
    assert cell_len(result) <= 3
