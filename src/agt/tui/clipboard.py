"""Copying text to the user's clipboard, without assuming a desktop.

A terminal program cannot reach the clipboard directly, so it shells out to the
one helper the platform provides: ``pbcopy`` on macOS, ``wl-copy`` on Wayland,
``xclip``/``xsel`` on X11. agt bundles none of them and installs nothing, so the
honest answer when none is present is "no clipboard tool is available" — not a
silent failure, and certainly not a claim that the text was copied.
"""

from __future__ import annotations

import shutil
import subprocess

__all__ = ["CLIPBOARD_TOOLS", "copy_to_clipboard", "find_clipboard_tool"]

#: The helpers that can take text on stdin, in the order they are preferred.
#: Wayland before X11 because a Wayland session usually also has XWayland and
#: ``xclip`` then writes to a clipboard nobody reads.
CLIPBOARD_TOOLS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("pbcopy", ()),
    ("wl-copy", ()),
    ("xclip", ("-selection", "clipboard")),
    ("xsel", ("--clipboard", "--input")),
)


def find_clipboard_tool() -> tuple[str, tuple[str, ...]] | None:
    """The first available clipboard helper and its arguments, or ``None``."""
    for name, args in CLIPBOARD_TOOLS:
        if shutil.which(name):
            return name, args
    return None


def copy_to_clipboard(text: str, *, timeout: float = 5.0) -> tuple[bool, str]:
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
