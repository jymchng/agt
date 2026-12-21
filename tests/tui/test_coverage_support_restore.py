"""Coverage of the restore-on-signal paths that fail quietly (TERM-20).

``SignalRestorer`` is a safety net: a host that refuses a handler (not the main
thread, a platform without SIGHUP) must not turn a terminal cleanup into a
crash. These two tests make ``signal.signal`` refuse, once on install and once
on uninstall, and check the restorer keeps its promises anyway.
"""

from __future__ import annotations

import signal

from agt.tui.restore import SignalRestorer


class _Recorder:
    def __init__(self) -> None:
        self.written: list[str] = []

    def __call__(self, sequence: str) -> None:
        self.written.append(sequence)


def test_install_skips_a_signal_it_cannot_handle(monkeypatch):
    real_signal = signal.signal
    before = {signum: signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGHUP)}

    def flaky(signum, handler):
        if signum == signal.SIGTERM:
            raise ValueError("signal only works in the main thread")
        return real_signal(signum, handler)

    restorer = SignalRestorer(_Recorder())
    monkeypatch.setattr(signal, "signal", flaky)
    try:
        restorer.install()
        assert signal.SIGHUP in restorer.installed
        assert signal.SIGTERM not in restorer.installed
    finally:
        monkeypatch.undo()
        restorer.uninstall()
        for signum, handler in before.items():
            real_signal(signum, handler)


def test_uninstall_gives_up_quietly_when_the_handler_cannot_be_restored(monkeypatch):
    real_signal = signal.signal
    before = {signum: signal.getsignal(signum) for signum in (signal.SIGTERM, signal.SIGHUP)}
    restorer = SignalRestorer(_Recorder())
    restorer.install()
    assert signal.SIGTERM in restorer.installed

    def broken(_signum, _handler):
        raise OSError("the process is going away")

    monkeypatch.setattr(signal, "signal", broken)
    try:
        restorer.uninstall()
        assert restorer.installed == ()
    finally:
        monkeypatch.undo()
        for signum, handler in before.items():
            real_signal(signum, handler)
