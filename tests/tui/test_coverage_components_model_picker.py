"""Coverage of the ``/model`` picker screen's edges (``model_picker`` widget).

The picker's rows are covered by ``tests/tui/test_model_picker_widget.py``
against a real daemon; this file pins what that run cannot reach: a load that
fails, a state payload that is malformed, a cursor past the end, arrows with
nothing to move, a result callback that raises or returns an awaitable, and a
daemon answer that changed nothing.
"""

from __future__ import annotations

import pytest

from agt.tui.components.model_picker import ModelPicker


class _Client:
    def __init__(self, answer=None, error: Exception | None = None) -> None:
        self.answer = answer or {}
        self.error = error
        self.calls: list[tuple[str, dict]] = []

    async def request(self, kind: str, payload: dict):
        self.calls.append((kind, payload))
        if self.error is not None:
            raise self.error
        return self.answer


def _picker(**kwargs) -> ModelPicker:
    picker = ModelPicker(None, **kwargs)
    picker.dismiss = lambda *_: None  # not mounted: the screen stack is empty
    return picker


def test_a_malformed_models_payload_is_read_as_empty():
    assert ModelPicker(None, state={"models": "nope"}).models == []
    assert ModelPicker(None, state={}).models == []


def test_width_falls_back_without_an_app():
    assert ModelPicker(None).width_for_rows() == 80


def test_painting_without_widgets_does_nothing():
    ModelPicker(None, state={"models": [{"name": "a"}]})._paint()


async def test_a_load_failure_becomes_an_error_state():
    picker = _picker()
    picker.client = _Client(error=ConnectionError("daemon went away"))
    await picker._load()
    assert picker.state["error"] == "daemon went away"
    assert picker.models == []
    assert picker.index == 0


def test_a_highlight_past_the_end_is_none():
    picker = _picker(state={"models": [{"name": "a"}]})
    picker.index = 5
    assert picker.highlighted() is None


def test_arrows_with_nothing_to_move_do_nothing():
    picker = _picker(state={"models": [], "levels": []})
    picker.action_move(1)
    picker.action_effort(1)
    assert picker.index == 0
    assert picker.effort is None


def test_applying_with_no_model_says_so():
    picker = _picker(state={"models": []})
    picker.action_save()
    assert picker.result == {"changed": False, "message": "no model to switch to"}


async def test_a_choice_that_changed_nothing_keeps_the_current_name():
    client = _Client(answer={"current": {"model": "gpt-6-luna", "effort": "auto"}, "changed": {}})
    picker = _picker(state={"models": [{"name": "gpt-6-luna"}]})
    picker.client = client
    await picker._submit("user", "", "auto")
    assert picker.result is not None
    assert picker.result["changed"] is False
    assert picker.result["message"] == "Kept gpt-6-luna"
    assert picker.result["effort"] == "auto"


async def test_an_already_current_model_says_so():
    client = _Client(answer={"current": {"model": "gpt-6-luna"}, "changed": {}})
    picker = _picker(state={"models": [{"name": "gpt-6-luna"}]})
    picker.client = client
    await picker._submit("user", "gpt-6-luna", "auto")
    assert picker.result["message"] == (
        "gpt-6-luna is already the model (saved as your default for new sessions)"
    )


async def test_a_switch_reports_what_the_daemon_applied():
    client = _Client(answer={"current": {"model": "new-model", "effort": "high"}, "changed": {"model": True}})
    picker = _picker(state={"models": [{"name": "new-model"}]})
    picker.client = client
    await picker._submit("session", "new-model", "high")
    assert picker.result["changed"] is True
    assert picker.result["model"] == "new-model"
    assert picker.result["effort"] == "high"
    assert picker.result["message"] == "Switched to new-model (this session only)"


async def test_a_daemon_error_is_reported_not_raised():
    picker = _picker(state={"models": [{"name": "a"}]})
    picker.client = _Client(error=ValueError("unknown model"))
    await picker._submit("user", "a", "auto")
    assert picker.result["changed"] is False
    assert picker.result["error"] == "unknown model"
    assert picker.result["message"] == "Couldn't switch: unknown model"


def test_a_result_callback_that_raises_does_not_escape():
    def explode(_result):
        raise RuntimeError("callback bug")

    picker = _picker(state={"models": []}, on_done=explode)
    picker._finish({"changed": False})
    assert picker.result == {"changed": False}


def test_an_async_result_callback_is_scheduled():
    scheduled: list = []

    async def callback(_result):
        return None

    picker = _picker(state={"models": []}, on_done=callback)
    picker.run_worker = lambda awaitable, exclusive=False: (
        scheduled.append(awaitable),
        awaitable.close(),
    )
    picker._finish({"changed": False})
    assert len(scheduled) == 1


@pytest.mark.parametrize("delta", [-1, 1])
def test_effort_arrows_arm_a_level_from_the_current_one(delta):
    picker = _picker(state={"models": [], "levels": ["low", "medium", "high"], "current": {"effort": "medium"}})
    picker.action_effort(delta)
    assert picker.effort == 1 + delta


def test_effort_arrows_start_at_the_bottom_when_the_level_is_auto():
    picker = _picker(state={"models": [], "levels": ["low", "medium"], "current": {"effort": "auto"}})
    picker.action_effort(1)
    assert picker.effort == 1
    picker.action_effort(-1)
    assert picker.effort == 0
