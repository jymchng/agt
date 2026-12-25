"""Where a session's plan lives on disk (PLAN-02, PLAN-03).

Claude Code keeps a plan in a file the user can open in ``$EDITOR``; agt does
the same, and the design fixes the location (``plan.md`` D21): the plan is
``<session-id>.md``, daemon-owned, saved back when it is edited. This module is
that location and nothing else.

Why a file at all, when ``sessions.plan_state`` already holds the plan text:
because two surfaces *name* the file — the ``Planning: <plan path>`` header
above the composer (PLAN-02) and the approval dialog's closing row
``ctrl+g to edit in <editor> · <plan path>`` (PLAN-04) — and a path a client
prints must be a path that exists. So the daemon writes the plan to disk at the
moment it stores it, and reports the path only when the file is really there
(:func:`plan_path_if_exists`): a header that cannot name a real file says
``Planning`` alone rather than inventing one.

The directory is derived from the configured database path rather than from a
new setting, so a daemon whose state lives in a temporary directory keeps its
plans beside that state (tests depend on it, and so does ``--config``).
"""

from __future__ import annotations

import re
from pathlib import Path

from agt.plugins import registry
from agt.seams import operation as around

__all__ = [
    "PLAN_TITLE_LIMIT",
    "is_placeholder_name",
    "plan_file",
    "plan_path_if_exists",
    "plans_dir",
    "read_plan_file",
    "title_from_plan",
    "write_plan_file",
]

#: How long a session name taken from a plan may be, in characters.
PLAN_TITLE_LIMIT = 60

#: What a filename-safe session id may contain. Session ids are
#: ``session_<ulid>``, but a client may hand the daemon anything, and this path
#: is derived from it, so anything else is replaced rather than trusted.
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")

#: Session names that are not a name yet: a launch-time placeholder is exactly
#: the case where naming the session from its plan is an improvement.
_PLACEHOLDER_NAMES = registry(
    "plan.placeholder_names",
    dict.fromkeys(("", "session", "new session", "untitled", "idle"), True),
    "Session names a plan's title replaces, in lower case; only the keys count.",
)


def plans_dir(config) -> Path:
    """The directory a session's plan files live in (``<data dir>/plans``)."""
    return Path(config.runtime.database_path).parent / "plans"


@around("plan.file", "(config, session_id) -> Path: where a plan is kept.")
def plan_file(config, session_id: str) -> Path:
    """The plan file of *session_id*: ``<data dir>/plans/<session-id>.md``.

    The path is derived, never looked up, so a client can be told where its
    plan *would* be written without a file having to exist first.
    """
    safe = _UNSAFE.sub("_", str(session_id)).strip("._") or "session"
    return plans_dir(config) / f"{safe}.md"


def write_plan_file(config, session_id: str, content: str) -> Path:
    """Write the plan to its file and return the path that now exists.

    Raises ``OSError`` when the file cannot be written: a caller that prints
    the path must not carry on believing it wrote something.
    """
    path = plan_file(config, session_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(content or ""), encoding="utf-8")
    return path


def read_plan_file(config, session_id: str) -> str | None:
    """The plan text on disk, or ``None`` when there is no file."""
    try:
        return plan_file(config, session_id).read_text(encoding="utf-8")
    except OSError:
        return None


def plan_path_if_exists(config, session_id: str) -> str | None:
    """The plan's absolute path when the file exists, else ``None``.

    This is what a client shows: a path that does not exist would be a lie, so
    the honest answer for a session with no plan file is "no path".
    """
    path = plan_file(config, session_id)
    return str(path) if path.is_file() else None


def is_placeholder_name(name: str) -> bool:
    """Whether *name* is a launch-time placeholder rather than a real title."""
    return str(name or "").strip().casefold() in _PLACEHOLDER_NAMES


@around("plan.title", "(plan) -> str or None: the session name a plan gives.")
def title_from_plan(plan: str) -> str | None:
    """A session name taken from *plan*, or ``None`` when it has no words.

    The plan's first heading is Claude Code's own title in the approval capture
    (``Plan: Add power operation``), so that is preferred; a plan with no
    heading falls back to its first non-empty line with Markdown markers
    stripped. The result is cut to :data:`PLAN_TITLE_LIMIT` characters.
    """
    for raw in str(plan or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        line = line.lstrip("#").strip() if line.startswith("#") else line.lstrip("-*+> ").strip()
        line = line.strip("*`_ ")
        if not line:
            continue
        if len(line) > PLAN_TITLE_LIMIT:
            line = line[: PLAN_TITLE_LIMIT - 1].rstrip() + "\u2026"
        return line
    return None
