"""Copying text to the user's clipboard, without assuming a desktop.

A terminal program cannot reach the clipboard directly, so it shells out to the
one helper the platform provides: ``pbcopy`` on macOS, ``wl-copy`` on Wayland,
``xclip``/``xsel`` on X11. Inside tmux there is a second route that needs no
helper at all — ``tmux set-buffer`` — and it is the one that works over ssh.
agt bundles none of them and installs nothing, so the honest answer when none
is present is "no clipboard tool is available" — not a silent failure, and
certainly not a claim that the text was copied.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

from agt.plugins import points

__all__ = [
    "CLIPBOARD_TOOLS",
    "TmuxCopy",
    "copy_to_clipboard",
    "copy_to_tmux_buffer",
    "find_clipboard_tool",
    "in_tmux",
]

#: The helpers that can take text on stdin, in the order they are preferred.
#: Wayland before X11 because a Wayland session usually also has XWayland and
#: ``xclip`` then writes to a clipboard nobody reads.
CLIPBOARD_TOOLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pbcopy", ()),
    ("wl-copy", ()),
    ("xclip", ("-selection", "clipboard")),
    ("xsel", ("--clipboard", "--input")),
)


COPY = points.declare(
    "tui.clipboard.copy", "around", "Copy text: (call_next, text, *, timeout) -> (copied, message)."
)


def find_clipboard_tool() -> tuple[str, tuple[str, ...]] | None:
    """The first available clipboard helper and its arguments, or ``None``."""
    for name, args in CLIPBOARD_TOOLS:
        if shutil.which(name):
            return name, args
    return None


def copy_to_clipboard(text: str, *, timeout: float = 5.0) -> tuple[bool, str]:
    """Copy *text*; return ``(ok, message)``. Plugins may take it over."""
    return points.call(COPY, _copy_to_clipboard, text, timeout=timeout)


def _copy_to_clipboard(text: str, *, timeout: float = 5.0) -> tuple[bool, str]:
    """Copy *text*; return ``(ok, message)`` where the message says which tool ran.

    Failures are reported, never raised: ``/copy`` is a convenience, and losing
    a clipboard helper must not take the composer down with it.
    """
    tool = find_clipboard_tool()
    if tool is None:
        names = ", ".join(name for name, _ in CLIPBOARD_TOOLS)
        return False, f"no clipboard tool is available (install one of: {names})"
    name, args = tool
    try:
        completed = subprocess.run(
            [name, *args],
            input=text.encode(),
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"{name} failed: {exc}"
    if completed.returncode != 0:
        detail = completed.stderr.decode(errors="replace").strip()
        return False, f"{name} failed: {detail or f'exit {completed.returncode}'}"
    return True, f"copied via {name}"


def in_tmux() -> bool:
    """Whether this process runs inside a tmux pane."""
    return bool(os.environ.get("TMUX"))


@dataclass(frozen=True)
class TmuxCopy:
    """The result of putting text on the tmux buffer."""

    ok: bool
    message: str


def copy_to_tmux_buffer(text: str, *, timeout: float = 5.0) -> TmuxCopy:
    """Put *text* on tmux's own buffer, so ``prefix + ]`` can paste it.

    Inside tmux this is the route that needs no clipboard helper, and the only
    one that reaches the user's terminal when agt runs over ssh. The text goes
    in on stdin (``tmux load-buffer -``) so it never has to be escaped into an
    argv the shell could re-interpret.
    """
    if not in_tmux() or shutil.which("tmux") is None:
        return TmuxCopy(False, "not inside tmux")
    try:
        completed = subprocess.run(
            ["tmux", "load-buffer", "-"],
            input=text.encode(),
            capture_output=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return TmuxCopy(False, f"tmux load-buffer failed: {exc}")
    if completed.returncode != 0:
        detail = completed.stderr.decode(errors="replace").strip()
        return TmuxCopy(False, f"tmux load-buffer failed: {detail or 'exit'}")
    return TmuxCopy(True, "copied to the tmux buffer (prefix + ] to paste)")
