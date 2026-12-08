"""``_signal_group`` must never signal the group the daemon itself is in.

A child spawned with ``backend="thread"`` shares the daemon's process group even
when the daemon's default backend claims ``has_process_groups``. Stopping it with
``killpg`` then killed the daemon — under pytest, the test runner (exit 143),
which looked like a hang in teardown.
"""

from __future__ import annotations

import os
import signal

from agt.processes import supervisor


def test_a_child_in_our_own_group_is_not_group_signalled(monkeypatch):
    monkeypatch.setattr(supervisor, "get_backend", lambda: type("B", (), {"has_process_groups": True})())
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "killpg", lambda group, sig: calls.append((group, sig)))
    # Our own pid is, by definition, in our own group.
    assert supervisor._signal_group(os.getpid(), signal.SIGTERM) is False
    assert calls == []


def test_a_group_leader_is_still_group_signalled(monkeypatch):
    monkeypatch.setattr(supervisor, "get_backend", lambda: type("B", (), {"has_process_groups": True})())
    calls: list[tuple[int, int]] = []
    monkeypatch.setattr(os, "killpg", lambda group, sig: calls.append((group, sig)))
    monkeypatch.setattr(os, "getpgid", lambda pid: os.getpgrp() + 1)
    assert supervisor._signal_group(12345, signal.SIGTERM) is True
    assert calls == [(os.getpgrp() + 1, signal.SIGTERM)]
