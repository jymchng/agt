"""Unit tests: restart policies and backoff calculation."""

from __future__ import annotations

from agt.processes.models import ProcessExitKind
from agt.processes.policies import RestartCalculator


def make_calc(**kwargs) -> RestartCalculator:
    return RestartCalculator(max_attempts=3, backoff_base=0.5, backoff_max=8.0, **kwargs)


def test_never_policy():
    calc = make_calc()
    assert not calc.should_restart("never", exit_kind=ProcessExitKind.FAILURE, exit_code=1, explicitly_stopped=False)
    assert not calc.should_restart("never", exit_kind=ProcessExitKind.DISCONNECT, exit_code=None, explicitly_stopped=False)


def test_on_failure_restarts_failures_only():
    calc = make_calc()
    assert calc.should_restart("on_failure", exit_kind=ProcessExitKind.FAILURE, exit_code=1, explicitly_stopped=False)
    assert calc.should_restart("on_failure", exit_kind=ProcessExitKind.SIGNAL, exit_code=-9, explicitly_stopped=False)
    assert not calc.should_restart("on_failure", exit_kind=ProcessExitKind.NORMAL, exit_code=0, explicitly_stopped=False)


def test_on_disconnect_only():
    calc = make_calc()
    assert calc.should_restart("on_disconnect", exit_kind=ProcessExitKind.DISCONNECT, exit_code=None, explicitly_stopped=False)
    assert not calc.should_restart("on_disconnect", exit_kind=ProcessExitKind.FAILURE, exit_code=1, explicitly_stopped=False)


def test_always_restarts_even_normal_exit():
    calc = make_calc()
    assert calc.should_restart("always", exit_kind=ProcessExitKind.NORMAL, exit_code=0, explicitly_stopped=False)


def test_explicit_stop_never_restarts():
    calc = make_calc()
    for policy in ("never", "on_failure", "always", "on_disconnect"):
        assert not calc.should_restart(
            policy, exit_kind=ProcessExitKind.EXPLICIT, exit_code=0, explicitly_stopped=True
        )


def test_completed_work_not_restarted():
    calc = make_calc()
    assert not calc.should_restart(
        "always", exit_kind=ProcessExitKind.NORMAL, exit_code=0, explicitly_stopped=False, completed_ok=True
    )


def test_attempt_budget():
    calc = make_calc()
    assert not calc.should_restart(
        "on_failure", exit_kind=ProcessExitKind.FAILURE, exit_code=1, explicitly_stopped=False, attempts=3
    )
    assert calc.should_restart(
        "on_failure", exit_kind=ProcessExitKind.FAILURE, exit_code=1, explicitly_stopped=False, attempts=2
    )


def test_backoff_exponential_capped():
    calc = make_calc()
    assert calc.backoff_delay(1) == 0.5
    assert calc.backoff_delay(2) == 1.0
    assert calc.backoff_delay(3) == 2.0
    assert calc.backoff_delay(10) == 8.0  # capped at backoff_max
    assert calc.backoff_delay(0) == 0.5  # clamped to >= 1
