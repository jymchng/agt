"""Coverage of the plan-approval dialog's key handling (``plan_dialog``).

The dialog is chrome over :mod:`agt.tui.plan_prompt`, so what is tested here is
the wiring: a digit picks only an option that exists, a decision callback may
raise or be async, and the rejected-plan box paints at the width it is given.
"""

from __future__ import annotations

from textual.app import App, ComposeResult

from agt.tui.components.plan_dialog import PlanDialog, RejectedPlanBox


def test_width_and_paint_fall_back_without_an_app():
    dialog = PlanDialog("the plan")
    assert dialog.width_for_rows() == 80
    dialog._paint()  # no widgets to paint into: must not raise


def test_a_digit_out_of_range_picks_nothing():
    decisions: list = []
    dialog = PlanDialog("the plan", decide=decisions.append)
    dialog.action_pick(99)
    assert dialog.index == 0
    assert dialog.decision is None
    assert decisions == []


def test_a_digit_in_range_moves_the_marker_and_chooses(monkeypatch):
    decisions: list = []
    dialog = PlanDialog("the plan", decide=decisions.append)
    monkeypatch.setattr(dialog, "dismiss", lambda *_: None)
    dialog.action_pick(1)
    assert dialog.index == 1
    assert len(decisions) == 1
    assert dialog.decision is decisions[0]


def test_moving_wraps_between_the_options(monkeypatch):
    dialog = PlanDialog("the plan")
    monkeypatch.setattr(dialog, "dismiss", lambda *_: None)
    dialog.action_move(-1)
    assert dialog.index == dialog.option_count - 1


def test_a_callback_that_raises_still_closes_the_dialog(monkeypatch):
    dismissed: list = []

    def explode(_decision):
        raise RuntimeError("boom")

    dialog = PlanDialog("p", decide=explode)
    monkeypatch.setattr(dialog, "dismiss", dismissed.append)
    dialog.action_choose()
    assert dismissed == [dialog.decision]


def test_an_async_callback_is_scheduled_not_awaited_inline(monkeypatch):
    scheduled: list = []

    async def callback(_decision):
        return None

    dialog = PlanDialog("p", decide=callback)
    monkeypatch.setattr(dialog, "dismiss", lambda *_: None)
    monkeypatch.setattr(
        dialog,
        "run_worker",
        lambda awaitable, exclusive=False: (scheduled.append(awaitable), awaitable.close()),
    )
    dialog.action_choose()
    assert len(scheduled) == 1


def test_a_dialog_with_no_callback_still_records_the_decision(monkeypatch):
    dialog = PlanDialog("p")
    monkeypatch.setattr(dialog, "dismiss", lambda *_: None)
    dialog.action_choose()
    assert dialog.decision is not None


def test_edit_plan_hands_the_plan_to_the_editor_callback():
    calls: list = []
    dialog = PlanDialog("p", on_edit=lambda: calls.append("edit"))
    dialog.action_edit_plan()
    assert calls == ["edit"]
    PlanDialog("p").action_edit_plan()  # no callback: a no-op


def test_the_rejected_box_builds_its_rows_and_body():
    box = RejectedPlanBox("step one\nstep two", note="Plan rejected", assistant="Claude")
    rows = box.rows(80)
    assert any("Plan rejected" in row.plain for row in rows)
    body = box._body(80)
    assert "step one" in body.plain
    assert "step two" in body.plain


async def test_the_rejected_box_paints_when_mounted():
    class _Harness(App):
        def compose(self) -> ComposeResult:
            yield RejectedPlanBox("a plan", note="Plan rejected")

    app = _Harness()
    async with app.run_test(size=(80, 20)) as pilot:
        await pilot.pause()
        box = app.query_one(RejectedPlanBox)
        assert "a plan" in box.render().plain
        box.on_resize()
        assert "a plan" in box.render().plain


async def test_the_dialog_paints_its_rows_when_mounted():
    class _Harness(App):
        def on_mount(self) -> None:
            self.push_screen(PlanDialog("a plan to approve"))

    app = _Harness()
    async with app.run_test(size=(100, 30)) as pilot:
        await pilot.pause()
        from textual.widgets import Static

        body = app.screen.query_one("#plan-dialog-text", Static)
        assert "a plan to approve" in str(body.render())
