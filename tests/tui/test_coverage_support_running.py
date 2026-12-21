"""Coverage of the running-turn line's tip rotation (``agt.tui.running``)."""

from __future__ import annotations

from agt.tui import running


def test_a_turn_with_no_tips_configured_draws_none(monkeypatch):
    """The empty batch is a real state (a build with no tips), not a crash."""
    monkeypatch.setattr(running, "RUNNING_TIPS", ())
    assert running.tip_for(99) == ""
    rows = running.running_row(99, verb="Working", turn_seed="x")
    assert len(rows) == 1, "only the running line, no tip row"
    assert "Tip:" not in rows[0].plain
