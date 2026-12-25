"""Picking the session ``-c``/``-r`` and ``/resume`` continue from.

Claude Code's two resumption flags mean different things, and the difference is
what makes them safe (``LAUNCH-02``, ``HEAD-02``):

* ``-c``/``--continue`` — the *most recent* session in this directory. It is a
  convenience for "where was I", so it never needs an argument.
* ``-r``/``--resume [id]`` — a *named* session. With no argument Claude Code
  shows a picker; with an argument it must resolve, and an ambiguous or missing
  id is an error rather than a silent "start fresh".

Both refuse to guess when there is nothing to resume: creating a new session
and calling it a continuation would lose the conversation the user asked for.

The rules are pure and take the session rows the daemon already returns, so
they are testable without a runtime.
"""

from __future__ import annotations

from pathlib import Path

from agt.seams import operation

__all__ = [
    "ResumeError",
    "candidates_for_workspace",
    "resolve_continue",
    "resolve_resume",
]


class ResumeError(LookupError):
    """Nothing (or nothing unambiguous) to resume; the message is user-facing."""


def _cwd_of(row: dict, workspace_paths: dict[str, str] | None = None) -> str:
    """The workspace a session row records, resolved or empty.

    A session row carries a ``workspace_id``, not a path (the TUI resolves the
    path the same way), so the caller passes the ``{id: path}`` map it read from
    ``workspace.list``. ``workspace_path`` is still honoured for rows that
    carry one.
    """
    raw = row.get("workspace_path") or ""
    if not raw and workspace_paths:
        raw = workspace_paths.get(str(row.get("workspace_id") or ""), "")
    if not raw:
        return ""
    try:
        return str(Path(str(raw)).expanduser().resolve())
    except OSError:  # pragma: no cover - a path that cannot be resolved
        return str(raw)


@operation("session.candidates", "The sessions -c chooses from: (sessions, workspace, workspace_paths) -> rows.")
def candidates_for_workspace(
    sessions: list[dict],
    workspace: str | None,
    workspace_paths: dict[str, str] | None = None,
) -> list[dict]:
    """The sessions started in *workspace*, most recent first.

    ``-c`` is scoped to the directory the way Claude Code scopes it: resuming
    *some other project's* last conversation from this one is never what the
    user meant. ``workspace=None`` means "do not filter", which is what the TUI
    picker wants.
    """
    if workspace is None:
        return list(sessions)
    try:
        wanted = str(Path(workspace).expanduser().resolve())
    except OSError:  # pragma: no cover - a path that cannot be resolved
        wanted = str(workspace)
    return [row for row in sessions if _cwd_of(row, workspace_paths) == wanted]


@operation(
    "session.resolve_continue", "What -c continues: (sessions, workspace, workspace_paths) -> id, or raise ResumeError."
)
def resolve_continue(
    sessions: list[dict],
    workspace: str | None = None,
    workspace_paths: dict[str, str] | None = None,
) -> str:
    """The session id ``-c`` should continue."""
    candidates = candidates_for_workspace(sessions, workspace, workspace_paths)
    if not candidates:
        where = f" in {workspace}" if workspace else ""
        raise ResumeError(f"no session to continue{where}")
    return str(candidates[0]["id"])


@operation("session.resolve_resume", "What -r resumes: (sessions, argument) -> id, or raise ResumeError.")
def resolve_resume(sessions: list[dict], argument: str | None = None) -> str:
    """The session id ``-r`` should resume.

    An exact id wins, then a unique name, then a unique id prefix - the same
    order ``/resume`` uses inside the TUI, so the two agree. An empty argument
    means the most recent session anywhere (the picker's default choice, since
    a headless run has nobody to pick).
    """
    rows = list(sessions)
    if not rows:
        raise ResumeError("no sessions to resume")
    if not argument:
        return str(rows[0]["id"])
    needle = argument.strip()
    for row in rows:
        if str(row.get("id")) == needle:
            return str(row["id"])
    by_name = [row for row in rows if str(row.get("name") or "").lower() == needle.lower()]
    if len(by_name) == 1:
        return str(by_name[0]["id"])
    if len(by_name) > 1:
        raise ResumeError(f"{len(by_name)} sessions are named {needle!r}; resume one by id")
    by_prefix = [row for row in rows if str(row.get("id")).startswith(needle)]
    if len(by_prefix) == 1:
        return str(by_prefix[0]["id"])
    if len(by_prefix) > 1:
        raise ResumeError(f"{len(by_prefix)} sessions start with {needle!r}; use more characters")
    raise ResumeError(f"no session matches {needle!r}")
