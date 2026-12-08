"""The guards in ``tests/conftest.py`` that keep one stuck test from wedging a run.

Every test here is deterministic: its outcome never depends on how fast the
machine is. Where a guard is about *time*, the thing waited on is one that can
never finish (an ``Event`` nobody sets, a pipe nobody writes), so the guard is
the only way out and the result is the same on a loaded host. Where a guard is
about *processes*, the test blocks on the child's exit instead of polling for it.
"""

from __future__ import annotations

import asyncio
import os
import signal
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from tests import conftest as guards

REAL_CONFTEST = Path(guards.__file__).resolve()
REPO = REAL_CONFTEST.parents[1]


class _Item:
    """Just enough of a pytest item for ``_limit_for``."""

    def __init__(self, marker_args: tuple = ()) -> None:
        self._marker_args = marker_args

    def get_closest_marker(self, name: str):
        if name != "timeout" or not self._marker_args:
            return None
        return type("Marker", (), {"args": self._marker_args})()


# ── the per-test limit ───────────────────────────────────────────────────────


def test_the_limit_defaults_and_follows_the_environment(monkeypatch):
    monkeypatch.delenv("AGT_TEST_TIMEOUT", raising=False)
    assert guards._limit_for(_Item()) == guards.DEFAULT_TEST_TIMEOUT
    monkeypatch.setenv("AGT_TEST_TIMEOUT", "7")
    assert guards._limit_for(_Item()) == 7.0
    monkeypatch.setenv("AGT_TEST_TIMEOUT", "0")
    assert guards._limit_for(_Item()) == 0.0  # zero means off


def test_a_marker_beats_the_environment(monkeypatch):
    monkeypatch.setenv("AGT_TEST_TIMEOUT", "7")
    assert guards._limit_for(_Item((2,))) == 2.0


def test_a_test_that_hangs_fails_by_name_and_the_run_carries_on(tmp_path):
    """End to end, in a throwaway session that loads the repo's own conftest.

    The first test waits on an ``Event`` nobody sets, so it can only end through
    the guard. The second proves the run was not wedged behind it.
    """
    (tmp_path / "conftest.py").write_text(
        textwrap.dedent(
            f"""
            import importlib.util

            spec = importlib.util.spec_from_file_location("agt_real_conftest", {str(REAL_CONFTEST)!r})
            real = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(real)
            pytest_configure = real.pytest_configure
            pytest_runtest_call = real.pytest_runtest_call
            """
        ),
        encoding="utf-8",
    )
    (tmp_path / "test_probe.py").write_text(
        textwrap.dedent(
            """
            import asyncio
            import pytest

            @pytest.mark.timeout(0.2)
            async def test_waits_forever():
                await asyncio.Event().wait()

            def test_still_runs_after():
                assert True
            """
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
            "-o", "asyncio_mode=auto", "test_probe.py",
        ],
        cwd=tmp_path,
        env={**os.environ, "PYTHONPATH": str(REPO / "src")},
        capture_output=True,
        text=True,
        timeout=120,  # a backstop for the harness; the guard ends the hang in 0.2 s
    )
    out = result.stdout + result.stderr
    assert result.returncode == 1, out
    assert "1 failed, 1 passed" in out, out
    assert "test_probe.py::test_waits_forever was still running after 0.2s" in out, out
    assert "permission request no one answers" in out, out


# ── a permission request nobody answers ──────────────────────────────────────


async def test_an_unanswered_request_names_what_the_test_forgot():
    async def parked(*_args, **_kwargs):
        await asyncio.Event().wait()  # nobody will ever respond

    wrapped = guards._answer_deadline(parked, lambda: 0.01)
    with pytest.raises(AssertionError) as raised:
        await wrapped(operation="Bash", category="shell")
    message = str(raised.value)
    assert "'Bash'" in message and "'shell'" in message
    assert "was not answered within 0.01s" in message
    assert "bypassPermissions" in message


async def test_an_answered_request_passes_straight_through():
    async def approved(*_args, **_kwargs):
        return {"status": "approved"}

    wrapped = guards._answer_deadline(approved, lambda: 0.01)
    assert await wrapped(operation="Bash", category="shell") == {"status": "approved"}


async def test_the_runtime_fixture_installs_the_report(runtime):
    """The fixture wraps the real manager, so a parked request would be named."""
    assert runtime.permissions.request.__name__ == "request"
    assert runtime.permissions.request.__qualname__.startswith("_answer_deadline.")


# ── children that would outlive a killed run ────────────────────────────────


def _blocked_child() -> subprocess.Popen:
    """A child that waits on its stdin, so it ends only when something ends it."""
    return subprocess.Popen(
        [sys.executable, "-c", "import sys; sys.stdin.read()"],
        stdin=subprocess.PIPE,
        start_new_session=True,  # like an agent child: no shared process group
    )


def test_children_of_lists_a_direct_child():
    child = _blocked_child()
    try:
        assert child.pid in guards._children_of(os.getpid())
        assert os.getpid() not in guards._children_of(os.getpid())
    finally:
        child.kill()
        child.wait()


def test_stop_children_kills_what_the_run_started():
    child = _blocked_child()
    try:
        assert child.pid in guards._stop_children(os.getpid())
        # Blocks until the child is gone: no polling, no deadline to race.
        assert child.wait() == -signal.SIGKILL
    finally:
        if child.poll() is None:
            child.kill()
            child.wait()


def test_the_sigterm_handler_stops_children_then_chains_to_the_previous_handler(monkeypatch):
    """Drive the installed handler directly; no signal is delivered to the runner."""
    seen: list[int] = []
    original = signal.getsignal(signal.SIGTERM)
    signal.signal(signal.SIGTERM, lambda signum, frame: seen.append(signum))
    child = _blocked_child()
    try:
        guards._install_sigterm_cleanup()
        handler = signal.getsignal(signal.SIGTERM)
        handler(signal.SIGTERM, None)
        assert child.wait() == -signal.SIGKILL
        assert seen == [signal.SIGTERM], "the previous handler was not chained to"
    finally:
        signal.signal(signal.SIGTERM, original)
        if child.poll() is None:
            child.kill()
            child.wait()
