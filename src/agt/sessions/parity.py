"""Session-scoped parity services: modes, grants, todos, questions, trust.

These are the daemon-owned pieces that Claude Code keeps per session or per
workspace. Each one is small and independent; the runtime wires them into
:class:`agt.runtime.lifecycle.Runtime` and the API routes expose them.

* :class:`ModeService` — permission mode per session (``default``,
  ``acceptEdits``, ``plan``, ``dontAsk``, ``bypassPermissions``), validated and
  durable, with the tool-level policy that each mode implies.
* :class:`GrantService` — "don't ask again" rules at ``session``, ``workspace``
  or ``project`` scope, matched shell-awarely, with the reason a grant was
  refused.
* :class:`TodoService` — the todo checklist (PLAN-08).
* :class:`QuestionService` — ``AskUserQuestion`` requests and answers.
* :class:`TrustService` — workspace trust and project MCP-server approvals.
* :class:`CheckpointService` — pre-image file snapshots for rewind.
"""

from __future__ import annotations

import builtins
import inspect
import json
import logging
import os
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from agt.exceptions import NotFoundError, PathSafetyError, ProtocolError
from agt.instructions.external import confine
from agt.plugins import PluginVeto, points, registry
from agt.seams import operation as around
from agt.utils import iso_now, new_id

logger = logging.getLogger(__name__)

__all__ = [
    "PERMISSION_MODES",
    "CheckpointService",
    "GrantService",
    "ModeService",
    "PermissionMode",
    "QuestionService",
    "TodoService",
    "TrustService",
    "mode_cycle",
    "normalize_mode",
]

Emitter = Callable[..., Awaitable[None]]


@dataclass(frozen=True)
class PermissionMode:
    """What a permission mode lets a tool do without asking. The default asks for everything."""

    #: Place in the Shift+Tab order; ``None`` keeps the mode out of it.
    cycle: int | None = None
    #: Refuse everything that changes something (plan mode).
    read_only: bool = False
    #: Run everything except what touches a protected path.
    bypasses: bool = False
    #: Leave the mode out of the cycle where bypassing is not allowed.
    guarded: bool = False
    #: Categories that run without asking.
    allows: frozenset[str] = frozenset()
    #: Refuse instead of asking.
    denies_asks: bool = False
    #: ``(tool, args, **context) -> "allow" | "deny" | "ask" | None``, sync or
    #: async, asked first about every call, read-only ones too. ``None`` leaves
    #: the call to the fields above; ``"ask"`` asks whatever grants or policy say.
    decide: Callable[..., Any] | None = None


#: The modes Claude Code offers, in the order it accepts from ``--permission-mode``.
#: ``auto`` is Claude Code's classifier-driven mode. agt has no classifier, so it
#: is carried as a *name* and behaves exactly like ``bypassPermissions`` — a
#: documented divergence, see ``docs/differences-from-cc.md``. It is accepted so
#: a session started in auto (the hub's default) reports where it really is.
#:
#: Shift+Tab order, measured from Claude Code v2.1.337 on 2026-12-07: Shift+Tab
#: cycles ``auto → manual → accept edits → plan → auto``. ``bypass`` is always in
#: the cycle; the daemon may still refuse to enter it.
PERMISSION_MODES = registry(
    "permission.modes",
    {
        "default": PermissionMode(cycle=20),
        "auto": PermissionMode(cycle=10, bypasses=True),
        "acceptEdits": PermissionMode(cycle=30, allows=frozenset({"file_write"})),
        "plan": PermissionMode(cycle=40, read_only=True),
        "dontAsk": PermissionMode(denies_asks=True),
        "bypassPermissions": PermissionMode(
            cycle=50, bypasses=True, guarded=True, allows=frozenset({"file_write"})
        ),
    },
    "The permission modes a session can be in: name -> PermissionMode.",
)

_ALIASES = registry(
    "permission.mode_aliases",
    {
        "": "default",
        "manual": "default",
        "accept_edits": "acceptEdits",
        "acceptedits": "acceptEdits",
        "accept-edits": "acceptEdits",
        "plan": "plan",
        "dontask": "dontAsk",
        "dont_ask": "dontAsk",
        "bypass": "bypassPermissions",
        "bypasspermissions": "bypassPermissions",
        "yolo": "bypassPermissions",
    },
    "Other spellings of a permission mode, in lower case -> its name.",
)

#: A mode no plugin defines any more asks for everything.
_STRICT = PermissionMode()


def _rules(mode: str) -> PermissionMode:
    return PERMISSION_MODES.get(mode, _STRICT)


def mode_cycle(*, allow_bypass: bool = True) -> list[str]:
    """The Shift+Tab order."""
    places = [
        (rules.cycle, name)
        for name, rules in PERMISSION_MODES.items()
        if rules.cycle is not None and (allow_bypass or not rules.guarded)
    ]
    return [name for _place, name in sorted(places)]


def normalize_mode(value: str | None) -> str:
    """Map a user spelling to a canonical mode name; raise on an unknown one."""
    key = (value or "").strip()
    if key in PERMISSION_MODES:
        return key
    alias = _ALIASES.get(key.lower())
    if alias is None:
        raise ProtocolError(
            f"unknown permission mode {value!r}; expected one of {', '.join(PERMISSION_MODES)}"
        )
    return alias


class ModeService:
    """Durable per-session permission mode."""

    def __init__(self, db, emitter: Emitter | None = None) -> None:
        self.db = db
        self.emitter = emitter

    async def get(self, session_id: str) -> str:
        row = await self.db.fetch_one(
            "SELECT permission_mode FROM sessions WHERE id = ?", (session_id,)
        )
        if row is None:
            raise NotFoundError(f"session {session_id!r} not found")
        try:
            return normalize_mode(row["permission_mode"] or "default")
        except ProtocolError:
            # Set by a plugin that is gone. The session stays usable, and asks.
            return "default"

    @around("permission.mode.set", "(service, session_id, mode, *, by) -> name: change a session's mode.")
    async def set(self, session_id: str, mode: str, *, by: str = "user") -> str:
        canonical = normalize_mode(mode)
        await self.db.execute(
            "UPDATE sessions SET permission_mode = ?, updated_at = ? WHERE id = ?",
            (canonical, iso_now(), session_id),
        )
        if self.emitter is not None:
            await self.emitter(
                "session.mode_changed",
                session_id=session_id,
                mode=canonical,
                by=by,
            )
        return canonical

    async def cycle(self, session_id: str, *, allow_bypass: bool = True) -> str:
        """Advance to the next mode in Shift+Tab order."""
        current = await self.get(session_id)
        order = mode_cycle(allow_bypass=allow_bypass)
        try:
            index = order.index(current)
        except ValueError:
            index = -1
        return await self.set(session_id, order[(index + 1) % len(order)])

    @staticmethod
    def allows_edits(mode: str) -> bool:
        return "file_write" in _rules(mode).allows

    @staticmethod
    def denies_asks(mode: str) -> bool:
        return _rules(mode).denies_asks

    @staticmethod
    def is_plan(mode: str) -> bool:
        return _rules(mode).read_only

    @staticmethod
    def bypasses(mode: str) -> bool:
        """Whether the mode runs mutating calls without asking.

        ``auto`` is included deliberately: Claude Code's auto mode approves an
        action its classifier judges safe, and agt has no classifier, so the only
        honest local reading of "auto" is to approve everything bypass would.
        ``docs/differences-from-cc.md`` records the divergence — a reader must
        not believe agt is judging anything here.
        """
        return _rules(mode).bypasses


GRANT_SCOPES = registry(
    "permission.grant_scopes",
    {"session": False, "workspace": True, "project": True},
    "Scopes of a \"don't ask again\" rule -> whether it reaches past its own session.",
)


class GrantService:
    """Allow rules written by "don't ask again", at three scopes."""

    def __init__(self, db, emitter: Emitter | None = None) -> None:
        self.db = db
        self.emitter = emitter

    @around("permission.grant", "(service, **grant) -> row: record a \"don't ask again\" rule.")
    async def add(
        self,
        *,
        session_id: str | None,
        scope: str,
        kind: str,
        pattern: str,
        decision: str = "allow",
        expires_at: str | None = None,
    ) -> dict:
        if scope not in GRANT_SCOPES:
            raise ProtocolError(f"unknown grant scope {scope!r}")
        row = {
            "id": new_id("grant"),
            "session_id": session_id,
            "scope": scope,
            "kind": kind,
            "pattern": pattern,
            "decision": decision,
            "created_at": iso_now(),
            "expires_at": expires_at,
        }
        await self.db.execute(
            "INSERT INTO session_grants (id, session_id, scope, kind, pattern, decision,"
            " created_at, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                row["id"],
                session_id,
                scope,
                kind,
                pattern,
                decision,
                row["created_at"],
                expires_at,
            ),
        )
        if self.emitter is not None:
            await self.emitter(
                "permission.grant_recorded",
                grant_id=row["id"],
                session_id=session_id,
                scope=scope,
                kind=kind,
                pattern=pattern,
                decision=decision,
            )
        return row

    async def list(self, session_id: str | None = None) -> builtins.list[dict]:
        if session_id is None:
            rows = await self.db.fetch_all("SELECT * FROM session_grants ORDER BY created_at")
        else:
            shared = [scope for scope, reaches in GRANT_SCOPES.items() if reaches]
            marks = ", ".join("?" for _ in shared)
            rows = await self.db.fetch_all(
                f"SELECT * FROM session_grants WHERE session_id = ? OR scope IN ({marks})"
                " ORDER BY created_at",
                (session_id, *shared),
            )
        return rows

    @around("permission.grant_matches", "(service, *, session_id, kind, subject) -> grant or None: is this call already allowed?")
    async def matches(self, *, session_id: str, kind: str, subject: str) -> dict | None:
        """The first grant that covers *subject*, or ``None``."""
        rows = await self.list(session_id)
        for row in rows:
            if row["kind"] not in (kind, "any"):
                continue
            if _subject_matches(row["pattern"], subject):
                return row
        return None

    async def clear(self, *, session_id: str | None = None, scope: str | None = None) -> int:
        clauses, params = [], []
        if session_id is not None:
            clauses.append("session_id = ?")
            params.append(session_id)
        if scope is not None:
            clauses.append("scope = ?")
            params.append(scope)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = await self.db.fetch_all(f"SELECT COUNT(*) AS n FROM session_grants{where}", tuple(params))
        count = int(rows[0]["n"]) if rows else 0
        await self.db.execute(f"DELETE FROM session_grants{where}", tuple(params))
        return count


@around("permission.subject_matches", "(pattern, subject) -> bool: does a rule cover this text?")
def _subject_matches(pattern: str, subject: str) -> bool:
    """Shell-aware match: ``make test *`` covers ``make test -q``; exact otherwise."""
    pattern = (pattern or "").strip()
    subject = (subject or "").strip()
    if pattern in ("", "*"):
        return True
    if pattern == subject:
        return True
    if pattern.endswith(" *"):
        prefix = pattern[:-2]
        return subject == prefix or subject.startswith(prefix + " ")
    if pattern.endswith("*"):
        return subject.startswith(pattern[:-1])
    return False


TODO_STATUSES = registry(
    "todo.statuses",
    dict.fromkeys(("pending", "in_progress", "completed"), True),
    "The states of a todo item; only the keys count. Any other becomes pending.",
)


class TodoService:
    """The session's todo checklist (PLAN-08)."""

    def __init__(self, db, emitter: Emitter | None = None) -> None:
        self.db = db
        self.emitter = emitter

    @around("todos.replace", "(service, session_id, items, *, owner_agent_id) -> rows: write the checklist.")
    async def replace(self, session_id: str, items: builtins.list[dict], *, owner_agent_id: str | None = None) -> builtins.list[dict]:
        await self.db.execute("DELETE FROM todo_items WHERE session_id = ?", (session_id,))
        now = iso_now()
        rows: list[dict] = []
        for position, item in enumerate(items):
            status = str(item.get("status") or "pending")
            if status not in TODO_STATUSES:
                status = "pending"
            row = {
                "id": new_id("todo"),
                "session_id": session_id,
                "subject": str(item.get("subject") or item.get("content") or ""),
                "active_form": item.get("activeForm") or item.get("active_form"),
                "status": status,
                "position": position,
                "owner_agent_id": owner_agent_id,
                "created_at": now,
                "updated_at": now,
            }
            await self.db.execute(
                "INSERT INTO todo_items (id, session_id, subject, active_form, status, position,"
                " owner_agent_id, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    row["id"],
                    session_id,
                    row["subject"],
                    row["active_form"],
                    status,
                    position,
                    owner_agent_id,
                    now,
                    now,
                ),
            )
            rows.append(row)
        if self.emitter is not None:
            await self.emitter("todos.updated", session_id=session_id, todos=rows)
        return rows

    async def list(self, session_id: str) -> builtins.list[dict]:
        return await self.db.fetch_all(
            "SELECT * FROM todo_items WHERE session_id = ? ORDER BY position", (session_id,)
        )

    async def update_status(self, item_id: str, status: str) -> dict:
        await self.db.execute(
            "UPDATE todo_items SET status = ?, updated_at = ? WHERE id = ?",
            (status, iso_now(), item_id),
        )
        row = await self.db.fetch_one("SELECT * FROM todo_items WHERE id = ?", (item_id,))
        if row is None:
            raise NotFoundError(f"todo item {item_id!r} not found")
        if self.emitter is not None:
            await self.emitter("todos.updated", session_id=row["session_id"])
        return row


class QuestionService:
    """``AskUserQuestion`` requests, durable across clients."""

    def __init__(self, db, emitter: Emitter | None = None, timeout: float | None = 600.0) -> None:
        self.db = db
        self.emitter = emitter
        self.timeout = timeout
        self._waiters: dict[str, Any] = {}

    @around("question.ask", "(service, *, session_id, agent_id, questions, turn_id) -> answers: ask the user.")
    async def ask(
        self,
        *,
        session_id: str,
        agent_id: str | None,
        questions: list[dict],
        turn_id: str | None = None,
    ) -> dict:
        import asyncio

        question_id = new_id("q")
        await self.db.execute(
            "INSERT INTO questions (id, session_id, agent_id, turn_id, payload, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (question_id, session_id, agent_id, turn_id, json.dumps(questions), iso_now()),
        )
        if self.emitter is not None:
            await self.emitter(
                "question.requested",
                session_id=session_id,
                agent_id=agent_id,
                question_id=question_id,
                questions=questions,
            )
        loop = asyncio.get_running_loop()
        future: asyncio.Future = loop.create_future()
        self._waiters[question_id] = future
        try:
            if self.timeout is not None:
                return await asyncio.wait_for(future, timeout=self.timeout)
            return await future
        except TimeoutError:
            self._waiters.pop(question_id, None)
            await self.db.execute(
                "UPDATE questions SET status = 'expired', answered_at = ? WHERE id = ?",
                (iso_now(), question_id),
            )
            if self.emitter is not None:
                await self.emitter(
                    "question.expired", session_id=session_id, question_id=question_id
                )
            return {"question_id": question_id, "answers": [], "expired": True}

    @around("question.answer", "(service, question_id, answers, *, by) -> answers: the user's answer.")
    async def answer(
        self, question_id: str, answers: list[dict], *, by: str = "user"
    ) -> dict:
        row = await self.db.fetch_one("SELECT * FROM questions WHERE id = ?", (question_id,))
        if row is None:
            raise NotFoundError(f"question {question_id!r} not found")
        if row["status"] != "pending":
            raise ProtocolError(f"question {question_id!r} is already {row['status']}")
        payload = {"question_id": question_id, "answers": answers}
        await self.db.execute(
            "UPDATE questions SET status = 'answered', answer = ?, answered_at = ?, answered_by = ?"
            " WHERE id = ?",
            (json.dumps(payload), iso_now(), by, question_id),
        )
        future = self._waiters.pop(question_id, None)
        if future is not None and not future.done():
            future.set_result(payload)
        if self.emitter is not None:
            await self.emitter(
                "question.answered",
                session_id=row["session_id"],
                agent_id=row["agent_id"],
                question_id=question_id,
                answers=answers,
            )
        return payload

    async def pending(self, session_id: str | None = None) -> list[dict]:
        if session_id:
            rows = await self.db.fetch_all(
                "SELECT * FROM questions WHERE status = 'pending' AND session_id = ?", (session_id,)
            )
        else:
            rows = await self.db.fetch_all("SELECT * FROM questions WHERE status = 'pending'")
        for row in rows:
            row["questions"] = json.loads(row["payload"])
        return rows


@around("trust.path", "(workspace_path) -> str: the identity a workspace is trusted under.")
def normalize_workspace_path(workspace_path: str) -> str:
    """Return the canonical identity used for workspace trust."""
    return str(Path(workspace_path).expanduser().resolve())


EXTERNAL_IMPORTS = points.declare(
    "trust.external_imports",
    "around",
    "(service, workspace_path) -> approved, declined or pending: may a project's instruction files load others"
    " from outside it?",
)


def _external_answer(answer: Any) -> str:
    if answer not in ("approved", "declined", "pending"):
        raise ValueError(f"expected approved, declined or pending, got {answer!r}")
    return answer


class TrustService:
    """Workspace trust and project MCP-server approvals."""

    def __init__(self, db, emitter: Emitter | None = None) -> None:
        self.db = db
        self.emitter = emitter

    @around("trust.check", "(service, workspace_path) -> bool: may agt work here?")
    async def is_trusted(self, workspace_path: str) -> bool:
        workspace_path = normalize_workspace_path(workspace_path)
        row = await self.db.fetch_one(
            "SELECT trusted FROM workspace_trust WHERE workspace_path = ?", (workspace_path,)
        )
        return bool(row and row["trusted"])

    @around("trust.grant", "(service, workspace_path, *, by): trust a workspace.")
    async def trust(self, workspace_path: str, *, by: str = "user") -> dict:
        workspace_path = normalize_workspace_path(workspace_path)
        await self.db.execute(
            "INSERT INTO workspace_trust (workspace_path, trusted, recorded_at, recorded_by)"
            " VALUES (?, 1, ?, ?) ON CONFLICT(workspace_path) DO UPDATE SET"
            " trusted = 1, recorded_at = excluded.recorded_at, recorded_by = excluded.recorded_by",
            (workspace_path, iso_now(), by),
        )
        if self.emitter is not None:
            await self.emitter("workspace.trusted", workspace_path=workspace_path)
        return {"workspace_path": workspace_path, "trusted": True}

    @around("trust.revoke", "(service, workspace_path): stop trusting a workspace.")
    async def revoke(self, workspace_path: str) -> bool:
        workspace_path = normalize_workspace_path(workspace_path)
        await self.db.execute(
            "DELETE FROM workspace_trust WHERE workspace_path = ?", (workspace_path,)
        )
        return True

    # ── instruction files outside the project ────────────────────────────────
    async def external_imports(self, workspace_path: str) -> str:
        """The user's answer for a project: ``approved``, ``declined`` or ``pending``.

        A plugin's handler that fails, or answers anything else, counts as
        ``declined``: nothing loads, and nobody is asked for an answer that
        would not count.
        """
        try:
            answer = points.call_checked(
                EXTERNAL_IMPORTS, _external_answer, TrustService._external_imports, self, workspace_path
            )
            return await answer if inspect.isawaitable(answer) else answer
        except PluginVeto:
            return "declined"
        except Exception as exc:
            culprit = points.raised_by(exc, EXTERNAL_IMPORTS)
            if culprit is None:
                logger.exception("could not read the answer about external imports of %s", workspace_path)
            else:
                points.report(culprit, EXTERNAL_IMPORTS, exc)
            return "declined"

    async def _external_imports(self, workspace_path: str) -> str:
        row = await self._external_record(workspace_path)
        return row["decision"] if row is not None else "pending"

    async def _external_record(self, workspace_path: str) -> dict | None:
        return await self.db.fetch_one(
            "SELECT * FROM trust_records WHERE kind = 'external_imports' AND name = ?"
            " ORDER BY recorded_at DESC, id DESC LIMIT 1",
            (normalize_workspace_path(workspace_path),),
        )

    async def decide_external_imports(
        self, workspace_path: str, *, approve: bool, files: builtins.list[dict] | None = None
    ) -> str:
        """Remember the user's answer; *files* is what they were shown."""
        row = await self._external_record(workspace_path) or await self.record(
            kind="external_imports", name=normalize_workspace_path(workspace_path), payload={"files": files or []}
        )
        await self.decide(row["id"], "approved" if approve else "declined")
        return await self.external_imports(workspace_path)

    async def pending_records(self, kind: str | None = None) -> list[dict]:
        if kind:
            return await self.db.fetch_all(
                "SELECT * FROM trust_records WHERE decision = 'pending' AND kind = ?", (kind,)
            )
        return await self.db.fetch_all("SELECT * FROM trust_records WHERE decision = 'pending'")

    async def record(self, *, kind: str, name: str, payload: dict, decision: str = "pending") -> dict:
        row = {
            "id": new_id("trust"),
            "kind": kind,
            "name": name,
            "payload": json.dumps(payload),
            "decision": decision,
            "recorded_at": iso_now(),
        }
        await self.db.execute(
            "INSERT INTO trust_records (id, kind, name, payload, decision, recorded_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (row["id"], kind, name, row["payload"], decision, row["recorded_at"]),
        )
        return row

    @around("trust.decide", "(service, record_id, decision) -> row: answer a trust record.")
    async def decide(self, record_id: str, decision: str) -> dict:
        await self.db.execute(
            "UPDATE trust_records SET decision = ? WHERE id = ?", (decision, record_id)
        )
        row = await self.db.fetch_one("SELECT * FROM trust_records WHERE id = ?", (record_id,))
        if row is None:
            raise NotFoundError(f"trust record {record_id!r} not found")
        return row


@around(
    "checkpoint.place",
    "(workspace, path, *, resolved, existed) -> Path a rewind puts a file back to, or raise PathSafetyError to skip it.",
)
def place_snapshot(workspace: str, path: str, *, resolved: bool, existed: bool) -> Path:
    """Where the file recorded as *path* is now, if a rewind may touch it.

    *resolved*: the path was recorded with its links followed, so one found on
    it now has appeared since. Older checkpoints hold the path as the model wrote
    it; there a link may always have been part of it, and only has to stay
    inside the project.
    """
    try:
        target = confine(workspace, path)
    except PathSafetyError as exc:
        raise PathSafetyError("leads outside the project") from exc
    # Where there was no file there was no link to one either.
    if target != Path(path) and (resolved or (not existed and Path(path).is_symlink())):
        raise PathSafetyError("a link has taken its place")
    return target


class CheckpointService:
    """Pre-image file snapshots for rewind (WP4)."""

    def __init__(self, db, emitter: Emitter | None = None) -> None:
        self.db = db
        self.emitter = emitter

    @around("checkpoint.create", "(service, *, session_id, prompt, item_id, turn_id, files) -> row: snapshot files.")
    async def create(
        self,
        *,
        session_id: str,
        prompt: str,
        item_id: str | None = None,
        turn_id: str | None = None,
        files: builtins.list[str] | None = None,
    ) -> dict:
        checkpoint_id = new_id("ckpt")
        await self.db.execute(
            "INSERT INTO checkpoints (id, session_id, turn_id, item_id, prompt, prompt_at, created_at, files)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, '[]')",
            (checkpoint_id, session_id, turn_id, item_id, prompt, iso_now(), iso_now()),
        )
        captured: list[str] = []
        for path in files or []:
            snapshot = await self._snapshot(checkpoint_id, path)
            if snapshot is not None:
                captured.append(path)
        if captured:
            await self.db.execute(
                "UPDATE checkpoints SET files = ? WHERE id = ?", (json.dumps(captured), checkpoint_id)
            )
        return {
            "id": checkpoint_id,
            "session_id": session_id,
            "prompt": prompt,
            "files": captured,
        }

    async def _snapshot(self, checkpoint_id: str, path: str) -> dict | None:
        resolved = Path(path).resolve()
        existed = resolved.is_file()
        content = resolved.read_text(errors="replace") if existed else None
        await self.db.execute(
            "INSERT INTO file_snapshots (id, checkpoint_id, path, existed, content, created_at, resolved)"
            " VALUES (?, ?, ?, ?, ?, ?, 1)",
            (new_id("snap"), checkpoint_id, str(resolved), int(existed), content, iso_now()),
        )
        return {"path": str(resolved), "existed": existed}

    async def list(self, session_id: str) -> builtins.list[dict]:
        rows = await self.db.fetch_all(
            "SELECT * FROM checkpoints WHERE session_id = ? ORDER BY created_at", (session_id,)
        )
        for row in rows:
            row["files"] = json.loads(row["files"] or "[]")
        return rows

    async def preview(self, checkpoint_id: str) -> dict:
        """What :meth:`restore` would do: the files it puts back and those it skips."""
        checkpoint, files, skipped = await self._plan(checkpoint_id)
        return {"checkpoint": checkpoint, "files": [row["path"] for row, _ in files], "skipped": skipped}

    @around("checkpoint.restore", "(service, checkpoint_id, *, files_only): put files back.")
    async def restore(self, checkpoint_id: str, *, files_only: bool = False) -> dict:
        """Put the checkpoint's files back. One that cannot be is skipped, and named with the reason."""
        checkpoint, files, skipped = await self._plan(checkpoint_id)
        restored = 0
        for row, target in files:
            try:
                if row["existed"]:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(row["content"] or "")
                else:
                    target.unlink(missing_ok=True)
                restored += 1
            except OSError as exc:
                skipped.append({"path": row["path"], "reason": exc.strerror or str(exc)})
        return {"checkpoint": checkpoint, "files_restored": restored, "skipped": skipped}

    async def _plan(
        self, checkpoint_id: str
    ) -> tuple[dict, builtins.list[tuple[dict, Path]], builtins.list[dict]]:
        """``(checkpoint, [(snapshot, where it goes)], [{path, reason}])``."""
        checkpoint = await self.db.fetch_one("SELECT * FROM checkpoints WHERE id = ?", (checkpoint_id,))
        if checkpoint is None:
            raise NotFoundError(f"checkpoint {checkpoint_id!r} not found")
        workspace = await self.db.fetch_one(
            "SELECT w.path FROM workspaces w JOIN sessions s ON s.workspace_id = w.id WHERE s.id = ?",
            (checkpoint["session_id"],),
        )
        files: list[tuple[dict, Path]] = []
        skipped: list[dict] = []
        for row in await self.db.fetch_all(
            "SELECT * FROM file_snapshots WHERE checkpoint_id = ?", (checkpoint_id,)
        ):
            try:
                if workspace is None:
                    raise PathSafetyError("the session has no workspace")
                files.append((row, self._target(workspace["path"], row)))
            except Exception as exc:  # one file must not keep the others from coming back
                culprit = points.raised_by(exc, "checkpoint.place")
                if culprit is not None and not isinstance(exc, PathSafetyError | PluginVeto):
                    points.report(culprit, "checkpoint.place", exc)
                reason = exc.strerror if isinstance(exc, OSError) else None
                skipped.append({"path": row["path"], "reason": reason or str(exc)})
        return checkpoint, files, skipped

    @staticmethod
    def _target(workspace: str, row: dict) -> Path:
        target = place_snapshot(
            workspace, row["path"], resolved=bool(row["resolved"]), existed=bool(row["existed"])
        )
        if target.exists() and not target.is_file():
            raise PathSafetyError("is not a file any more")
        # Writing needs the file, making or removing one its folder.
        needed = target if row["existed"] else target.parent
        while not needed.exists():
            needed = needed.parent
        if (row["existed"] or target.exists()) and not os.access(needed, os.W_OK):
            raise PathSafetyError("is not writable")
        return target


def now_monotonic() -> float:  # pragma: no cover - convenience for callers
    return time.monotonic()
