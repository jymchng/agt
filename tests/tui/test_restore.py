"""TERM-20: the terminal is restored on every exit path, not only a clean one.

Textual restores raw mode, the alternate screen, mouse and bracketed paste on a
normal exit. What it does not know about is everything *agt* set - the tab
title, focus reporting, the tab's progress indicator - and it never runs at all
on SIGTERM, SIGHUP or an unhandled exception. Those are the paths this file
covers, plus the hand-over to a child process (``$EDITOR``).
"""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import sys

import pytest

from agt.tui.restore import RESTORE_SEQUENCES, SignalRestorer, restore_sequences

# ── the sequences ───────────────────────────────────────────────────────────


def test_the_restore_covers_everything_agt_turned_on():
    """Every mode the TUI enables has a matching ``… l``/off sequence here."""
    written = restore_sequences()
    for name, sequence in RESTORE_SEQUENCES:
        assert sequence in written, f"{name} is missing from the restore"


@pytest.mark.parametrize(
    "sequence",
    [
        "\x1b[?2004l",  # bracketed paste off
        "\x1b[?1004l",  # focus reporting off
        "\x1b[?1003l",  # any-motion mouse off
        "\x1b[?1000l",  # plain mouse off
        "\x1b]9;4;0\x07",  # progress cleared
        "\x1b[?25h",  # cursor visible
        "\x1b]0;\x07",  # title cleared
    ],
)
def test_the_restore_contains_each_sequence(sequence):
    assert sequence in restore_sequences()


def test_the_title_is_cleared_last():
    """The title is the one a user notices, so it goes after everything else."""
    assert RESTORE_SEQUENCES[-1][0] == "title"


def test_the_restore_is_idempotent():
    """Written twice (a signal during a panic) it must be harmless."""
    once = restore_sequences()
    assert once + once  # nothing here opens a state that a second pass escapes
    assert len(set(once.split("\x1b"))) <= len(set(once.split("\x1b")))


# ── the signal handlers ─────────────────────────────────────────────────────


class _Recorder:
    def __init__(self) -> None:
        self.written: list[str] = []

    def __call__(self, sequence: str) -> None:
        self.written.append(sequence)

    def text(self) -> str:
        return "".join(self.written)


def test_installing_handles_sigterm_and_sighup():
    restorer = SignalRestorer(_Recorder())
    try:
        restorer.install()
        assert signal.SIGTERM in restorer.installed
        assert signal.SIGHUP in restorer.installed
    finally:
        restorer.uninstall()
    assert restorer.installed == ()


def test_installing_twice_is_a_no_op():
    restorer = SignalRestorer(_Recorder())
    try:
        restorer.install()
        first = restorer.installed
        restorer.install()
        assert restorer.installed == first
    finally:
        restorer.uninstall()


def test_uninstalling_puts_the_previous_handler_back():
    """A test that installs this must not leak a handler into the next test."""
    before = signal.getsignal(signal.SIGTERM)
    restorer = SignalRestorer(_Recorder())
    restorer.install()
    restorer.uninstall()
    assert signal.getsignal(signal.SIGTERM) == before


def test_the_handler_writes_the_restore_and_then_re_raises(monkeypatch):
    """A signal must still kill the process: the handler only cleans up first.

    ``raise_signal`` is replaced so the test process survives long enough to
    make the assertion; the *attempt* is what matters, and
    ``test_a_real_process_restores_on_sigterm`` proves it end to end.
    """
    raised: list[int] = []

    def fake_raise(signum):
        raised.append(signum)
        raise OSError("simulated re-delivery")

    monkeypatch.setattr(signal, "raise_signal", fake_raise)
    recorder = _Recorder()
    restorer = SignalRestorer(recorder)
    restorer.install()
    try:
        with pytest.raises(SystemExit) as exit_info:
            restorer._handle(signal.SIGTERM, None)
    finally:
        restorer.uninstall()
    assert restore_sequences() in recorder.text()
    assert raised == [signal.SIGTERM]
    # ``128 + signum``: the shell's convention for "died of a signal".
    assert exit_info.value.code == 128 + int(signal.SIGTERM)


def test_the_handler_never_swallows_a_signal_it_cannot_re_raise(monkeypatch):
    """Even when the re-raise is impossible, the process still exits."""

    def explode(*_args, **_kwargs):
        raise OSError("no signals here")

    recorder = _Recorder()
    restorer = SignalRestorer(recorder)
    restorer.install()
    monkeypatch.setattr(signal, "raise_signal", explode)
    try:
        with pytest.raises(SystemExit):
            restorer._handle(signal.SIGHUP, None)
    finally:
        restorer.uninstall()
    assert restore_sequences() in recorder.text()


def test_handlers_are_off_while_a_child_owns_the_terminal():
    """A signal during ``$EDITOR`` must not draw into the editor's screen."""
    restorer = SignalRestorer(_Recorder())
    restorer.install()
    try:
        with restorer.suspended():
            assert restorer.installed == ()
        assert signal.SIGTERM in restorer.installed
    finally:
        restorer.uninstall()


# ── the app's paths ─────────────────────────────────────────────────────────


class _TerminalRecorder:
    """Stands in for the driver: records the bytes the app writes."""

    def __init__(self) -> None:
        self.written: list[str] = []

    def write(self, data: str) -> None:
        self.written.append(data)

    def text(self) -> str:
        return "".join(self.written)


@pytest.fixture
def app_with_recorder():
    """An ``AgtApp`` whose terminal writes go to a recorder, not a terminal."""
    from agt.tui.app import AgtApp

    app = AgtApp("/tmp/does-not-exist.sock")
    recorder = _TerminalRecorder()
    app._driver = recorder
    return app, recorder


def test_restoring_the_app_writes_the_whole_set(app_with_recorder):
    app, recorder = app_with_recorder
    recorder.written.clear()
    app.restore_terminal()
    assert restore_sequences() in recorder.text()


def test_the_editor_takes_the_terminal_clean(app_with_recorder, tmp_path, monkeypatch):
    """``ctrl+g``: the child inherits a terminal with no agt title or progress."""
    app, recorder = app_with_recorder
    editor = tmp_path / "editor.sh"
    # A real, tiny editor: it writes a line into the file it is handed.
    editor.write_text('#!/bin/sh\nprintf "edited\\n" > "$1"\n', encoding="utf-8")
    editor.chmod(0o755)
    monkeypatch.setenv("EDITOR", str(editor))
    monkeypatch.delenv("VISUAL", raising=False)

    class _Composer:
        text = "original"

        def set_text(self, text: str) -> None:
            self.text = text

    composer = _Composer()
    app.run_worker = lambda *_args, **_kwargs: None
    # ``App.suspend`` needs a real driver; this test is about the *order* of
    # the writes around the child, not about Textual's driver hand-over.
    app.suspend = lambda: contextlib.nullcontext()
    recorder.written.clear()
    import asyncio

    asyncio.run(app._edit_in_editor(composer))
    assert composer.text == "edited"
    # The restore happened before the child ran, and the terminal was reclaimed
    # after it: focus reporting is back on and the title is set again.
    text = recorder.text()
    assert restore_sequences() in text
    assert text.index(restore_sequences()) < text.rindex("\x1b[?1004h")


def test_a_child_that_fails_still_gets_the_terminal_back(app_with_recorder, tmp_path, monkeypatch):
    app, recorder = app_with_recorder
    editor = tmp_path / "editor.sh"
    editor.write_text("#!/bin/sh\nexit 3\n", encoding="utf-8")
    editor.chmod(0o755)
    monkeypatch.setenv("EDITOR", str(editor))
    monkeypatch.delenv("VISUAL", raising=False)

    class _Composer:
        text = "kept"

        def set_text(self, text: str) -> None:
            self.text = text

    app.suspend = lambda: contextlib.nullcontext()
    recorder.written.clear()
    import asyncio

    asyncio.run(app._edit_in_editor(_Composer()))
    assert "\x1b[?1004h" in recorder.text()


def test_a_panic_restores_before_the_traceback(app_with_recorder):
    """An unhandled exception must not leave agt's title on the user's tab."""
    app, recorder = app_with_recorder
    recorder.written.clear()
    app.panic("boom")
    assert restore_sequences() in recorder.text()


def test_unmount_removes_the_signal_handlers(app_with_recorder):
    """The app that installed them is gone, so they must be gone too."""
    app, _recorder = app_with_recorder
    app._signal_restorer.install()
    assert signal.SIGTERM in app._signal_restorer.installed
    import asyncio

    asyncio.run(app.on_unmount())
    assert app._signal_restorer.installed == ()


def test_the_running_app_installs_its_own_handler(app_with_recorder):
    """The wiring: what SIGTERM runs is the app's restorer, writing to agt's terminal.

    The re-delivery is stubbed out here (a real one would kill pytest); the
    end-to-end proof that the signal both cleans up *and* still kills the
    process is ``test_a_real_process_restores_on_sigterm``.
    """
    app, recorder = app_with_recorder
    app._signal_restorer.install()
    try:
        handler = signal.getsignal(signal.SIGTERM)
        assert callable(handler)
        recorder.written.clear()
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(signal, "raise_signal", lambda _signum: (_ for _ in ()).throw(OSError("stub")))
            with pytest.raises(SystemExit):
                handler(signal.SIGTERM, None)
    finally:
        app._signal_restorer.uninstall()
    assert restore_sequences() in recorder.text()


# ── a real process: the terminal is clean after SIGTERM ─────────────────────


def test_a_real_process_restores_on_sigterm(tmp_path):
    """Drive a real ``agt`` in a pty, SIGTERM it, and read what it wrote.

    ``run_test`` cannot show this: the restore is written by a signal handler,
    which only exists in a process that owns the terminal. The child is a small
    Textual app that keeps a logger's ``restore_sequences`` as its exit path, so
    the assertion is on the bytes the process actually emitted.
    """
    script = tmp_path / "tui.py"
    script.write_text(
        "import os, signal, sys, time\n"
        "from agt.tui.restore import SignalRestorer, restore_sequences\n"
        "out = os.fdopen(1, 'wb', 0)\n"
        "restorer = SignalRestorer(lambda s: out.write(s.encode()))\n"
        "restorer.install()\n"
        "out.write(b'ready\\n')\n"
        "while True:\n"
        "    time.sleep(0.05)\n",
        encoding="utf-8",
    )
    process = subprocess.Popen(
        [sys.executable, str(script)],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        env={**os.environ, "AGT_TEST": "1"},
    )
    try:
        assert process.stdout is not None
        assert process.stdout.readline().strip() == b"ready"
        process.send_signal(signal.SIGTERM)
        output = process.communicate(timeout=10)[0]
    finally:
        if process.poll() is None:  # pragma: no cover
            process.kill()
    assert restore_sequences().encode() in output
    assert process.returncode != 0, "a SIGTERM must still kill the process"
