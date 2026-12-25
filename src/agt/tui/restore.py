"""Terminal restoration on the paths Textual does not own (TERM-20).

Textual puts the terminal back on a normal exit and on ``Ctrl+C`` at the app
level: it leaves the alternate screen, shows the cursor and disables mouse,
bracketed paste and focus reporting. The rows that follow are the ones it does
*not* cover, and each of them leaves a user with a broken shell if the TUI has
already set a title or a progress indicator:

* **SIGTERM and SIGHUP** - ``kill``, a closed terminal window, a dropped ssh
  session. The default action kills the process where it stands, so the title
  the app set and the progress bar it started stay behind.
* **SIGINT while Textual is not running the loop** (a signal that arrives
  between the app's own setup and its driver) - the same result.
* **An unhandled exception** - the app exits through ``panic``, and the title
  and progress survive the traceback.
* **A suspend into ``$EDITOR`` or ``less``** - everything agt set has to be off
  before the child takes the terminal, or the child inherits a tab title of
  ``agt · fix the parser`` and a progress indicator that is still running.

The module is deliberately small and testable without a real terminal:
:func:`restore_sequences` returns the bytes, :class:`SignalRestorer` installs
and removes the handlers and calls a callback, and the app provides the callback
that writes them.
"""

from __future__ import annotations

import logging
import signal
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from types import FrameType
from typing import Any

from agt.plugins import registry

__all__ = ["RESTORE_SEQUENCES", "SignalRestorer", "restore_sequences"]

#: A signal disposition as :func:`signal.getsignal` reports it.
_Handler = Callable[[int, FrameType | None], Any] | int | None

logger = logging.getLogger(__name__)

#: What a restore always writes, in order. Each one is idempotent, so restoring
#: twice (a signal during a panic, an editor after a progress tick) is safe.
RESTORE_SEQUENCES: tuple[tuple[str, str], ...] = (
    # Bracketed paste off: otherwise the shell would keep receiving the
    # ``ESC [ 200 ~`` markers around everything pasted into it.
    ("bracketed paste", "\x1b[?2004l"),
    # Focus reporting off (TERM-18): a terminal still reporting focus to a dead
    # process is harmless, but reporting it to the *shell* is noise.
    ("focus reporting", "\x1b[?1004l"),
    # Mouse reporting off, both the plain and the any-motion variant. A shell
    # that inherits ``?1003h`` cannot select text with the mouse at all.
    ("mouse reporting", "\x1b[?1003l\x1b[?1006l\x1b[?1000l"),
    # The tab's progress indicator (TERM-15).
    ("progress", "\x1b]9;4;0\x07"),
    # Cursor visible (``DECTCEM``).
    ("cursor", "\x1b[?25h"),
    # Title cleared last: it is the one the user notices.
    ("title", "\x1b]0;\x07"),
)

#: The same, for a plugin that puts the terminal in a mode of its own to add how
#: to leave it. Read when the restore happens.
RESTORES = registry(
    "tui.terminal.restore", dict(RESTORE_SEQUENCES), "Written when the TUI gives the terminal back: name -> sequence."
)


def restore_sequences() -> str:
    """Every byte sequence a restore writes, in order."""
    return "".join(RESTORES.values())


class SignalRestorer:
    """Install signal handlers that restore the terminal, then re-raise.

    A handler that only writes and returns would *swallow* the signal - a
    ``kill`` on a TUI would stop being a kill, which is worse than a broken tab
    title. So the handler writes the restore bytes and then re-delivers the
    signal with the default disposition, which is exactly what the user asked
    for: the process dies, the terminal is clean.

    ``SIGKILL`` and ``SIGSTOP`` cannot be caught, and are not attempted.
    """

    #: The signals worth catching: a termination request and a hangup.
    SIGNALS: tuple[int, ...] = (signal.SIGTERM, signal.SIGHUP)

    def __init__(self, write: Callable[[str], None]) -> None:
        self._write = write
        self._installed: list[int] = []
        self._previous: dict[int, _Handler] = {}

    def install(self, extra: Iterable[int] = ()) -> None:
        """Install the handlers (idempotent; a second call is a no-op)."""
        if self._installed:
            return
        wanted = list(dict.fromkeys((*self.SIGNALS, *extra)))
        for signum in wanted:
            try:
                previous = signal.getsignal(signum)
                signal.signal(signum, self._handle)
            except (ValueError, OSError, RuntimeError):
                # Not the main thread, or a platform that has no such signal:
                # restore-on-signal is a safety net, never a requirement.
                logger.debug("could not install a handler for %s", signum, exc_info=True)
                continue
            self._installed.append(signum)
            self._previous[signum] = previous

    def uninstall(self) -> None:
        """Put the previous disposition back (a test must not leak handlers)."""
        for signum in self._installed:
            try:
                signal.signal(signum, self._previous.get(signum, signal.SIG_DFL))
            except (ValueError, OSError, RuntimeError):
                logger.debug("could not restore the handler for %s", signum, exc_info=True)
        self._installed.clear()
        self._previous.clear()

    @property
    def installed(self) -> tuple[int, ...]:
        """The signals currently handled (the test's window into the install)."""
        return tuple(self._installed)

    def _handle(self, signum: int, _frame) -> None:
        try:
            self._write(restore_sequences())
        except Exception:  # pragma: no cover - the terminal has already gone
            logger.debug("terminal restore on signal failed", exc_info=True)
        # Re-deliver with the default action so the process still dies.
        self.uninstall()
        try:
            signal.signal(signum, signal.SIG_DFL)
            signal.raise_signal(signum)
        except (ValueError, OSError, RuntimeError):  # pragma: no cover
            raise SystemExit(128 + signum) from None

    @contextmanager
    def suspended(self):
        """Hold the restore handlers off for the duration of a child process.

        The child owns the terminal while it runs (``$EDITOR``, ``less``); a
        signal to the *parent* during that window must not write escape
        sequences into the child's screen.
        """
        installed = list(self._installed)
        self.uninstall()
        try:
            yield
        finally:
            if installed:
                self.install(extra=installed)
