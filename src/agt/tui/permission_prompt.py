"""The approval prompt: a pending permission request, drawn as rows (PERM-01).

Claude Code does not ask for permission with a list of rows and a status line:
it opens a *prompt* in place of the composer, and the prompt has a fixed
anatomy. This module is that anatomy, as pure data — a list of
:class:`rich.text.Text` rows at a given width — so it can be unit-tested at any
size and drawn by any surface (the approvals page today, the composer's slot
once the session page adopts it)::

    Bash command · from the Explore agent
    Find function declarations in requested files
    ────────────────────────────────────────────────────────────
     │ grep -nE 'def [A-Za-z_]+' -r src
    ────────────────────────────────────────────────────────────
    This command requires approval

    Do you want to proceed?
    ❯ 1. Yes
      2. Yes, and don't ask again for: grep -nE 'def [A-Za-z_]+' -r src
      3. No

    agent main · risk medium · expires in 42s
    Esc to cancel · Tab to amend

The order is the requirement's: title (with the child-agent attribution),
optional tip, the tool call's one-line intent, a rule, the exact subject, a
rule, a reason, the question, numbered options, the hint. The subject is
chosen by operation: a shell command (wrapped under a ``│`` gutter, never
truncated — the user is approving *that* text), a diff, a new file's numbered
content, an MCP call, or a generic tool call's arguments.

Honesty rules
-------------
Everything here is derived from the request or omitted. Risk is drawn only
when the request carries ``risk``; the expiry countdown only when it carries an
``expires_at``; other attached clients only when the caller passes them. The
tip is drawn only when the request carries one — agt's ``auto`` mode runs no
classifier (``docs/differences-from-cc.md``), so the capture's
``Tip: auto mode …`` line is *not* invented. No colour is named and no row is
built from a raw daemon string without :func:`agt.tui.sanitize`.

There is no Textual import here, exactly like :mod:`agt.tui.transcript` and
:mod:`agt.tui.markdown`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, datetime

from rich.cells import cell_len
from rich.console import Console
from rich.text import Text

from agt.plugins import registry
from agt.tui.formatters import compact_duration
from agt.tui.parts import as_rows, lookup, part, report
from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs, style

__all__ = [
    "prompt_intent",
    "prompt_options",
    "prompt_question",
    "prompt_reason",
    "prompt_rows",
    "prompt_title",
]

#: Operations the daemon uses for a shell command (the tool schema says
#: ``Bash``; older tool executors say ``exec``/``shell``).
_SHELL_OPERATIONS = frozenset({"bash", "exec", "shell", "run_command", "command"})

#: The hint that closes every prompt (requirement item 7).
_HINT = "Esc to cancel \u00b7 Tab to amend"

#: A shell word that makes a command impossible to check before it runs: a
#: variable, a command substitution or a backtick.
_VARIABLE = re.compile(r"\$[A-Za-z_{(]|\$\d|`")

#: The daemon's own rule ids leak into ``reason`` ("Bash requested by main");
#: they are not a human reason and are not drawn as one (REND-25 tracks the
#: daemon sending a human reason per rule).
_INTERNAL_REASON = re.compile(r"requested by|^(plan|tool execution)\b", re.I)


# ── wrapping ─────────────────────────────────────────────────────────────────


def _wrap(text: str, width: int) -> list[str]:
    """*text* folded to *width* cells (never truncated), one entry per row."""
    width = max(1, width)
    if not text:
        return [""]
    console = Console(width=width, color_system=None, force_terminal=False)
    rows = [line.plain.rstrip() for line in Text(text).wrap(console, width=width, overflow="fold")]
    return rows or [""]


def _padded(text: str, *, first: str = "", rest: str = "", width: int) -> list[tuple[str, str]]:
    """Wrap *text* under *first*/*rest* indents; returns ``(indent, chunk)`` pairs.

    The wider of the two indents is kept out of the wrap width, so every row —
    the first one included — is at most *width* cells and a wrapped label hangs
    under itself instead of running to the edge.
    """
    rest_indent = rest or first
    room = max(1, width - max(cell_len(first), cell_len(rest_indent)))
    return [
        (first if index == 0 else rest_indent, chunk) for index, chunk in enumerate(_wrap(text, room))
    ]


def _text_row(chunks: list[tuple[str, str]], token: str, *, bold: bool = False) -> list[Text]:
    """One :class:`Text` per ``(indent, chunk)`` pair, all in *token*."""
    return [
        Text(f"{indent}{chunk}", style=style(token, bold=bold), no_wrap=True, overflow="crop")
        for indent, chunk in chunks
    ]


def _rule(width: int, token: str = "muted") -> Text:
    """A full-width dashed rule (the prompt's section divider).

    ``agt.tui.pages.base.rule`` draws the same shape, but it lives behind a
    Textual ``Screen``; this module has no Textual dependency, so it draws the
    rule from the same glyph and token instead of importing the page layer.
    """
    g = glyphs()
    return Text(g.rule * max(0, width), style=style(token), no_wrap=True, overflow="crop")


# ── the title, the intent, the reason, the question ──────────────────────────


def _operation(request: Mapping) -> str:
    """The request's operation, lowercased, for the operation dispatch."""
    return str(request.get("operation") or "").strip()


def _args(request: Mapping) -> dict:
    args = request.get("args")
    return args if isinstance(args, dict) else {}


def _first_line(value: str) -> str:
    """A multi-line string's first non-blank line (titles and options use one)."""
    for line in value.splitlines():
        if line.strip():
            return line.strip()
    return ""


def _is_mcp(request: Mapping) -> bool:
    operation = _operation(request)
    return operation.startswith("mcp__") or operation.startswith("mcp://")


def _mcp_parts(request: Mapping) -> tuple[str, str]:
    """``(server, tool title)`` for an MCP call.

    ``mcp__toy__echo_upper`` → ``("toy", "Echo Upper")``; the daemon may also
    send ``server``/``tool_title`` outright, which wins.
    """
    server = str(request.get("server") or "")
    title = str(request.get("tool_title") or "")
    operation = _operation(request)
    if operation.startswith("mcp__"):
        parts = operation.split("__")
        if len(parts) >= 2 and not server:
            server = parts[1]
        if len(parts) >= 3 and not title:
            title = parts[2]
    if not title:
        title = server or "Tool"
    return server or "mcp", _title_case(title)


def _title_case(name: str) -> str:
    """``echo_upper`` → ``Echo Upper``; a name that is already prose is kept."""
    if any(character.isupper() for character in name) and " " in name:
        return name
    words = re.split(r"[_\-\s]+", name.strip())
    return " ".join(word[:1].upper() + word[1:] for word in words if word)


def _kind(request: Mapping) -> str:
    """Where the request goes in the title/option dispatch.

    ``shell``, ``monitor``, ``edit``, ``create``, ``mcp`` or ``tool``.
    """
    operation = _operation(request)
    assigned = lookup(KINDS, operation, "", str)
    if assigned:
        return assigned
    lowered = operation.lower()
    args = _args(request)
    if _is_mcp(request):
        return "mcp"
    if lowered == "monitor":
        return "monitor"
    if lowered in _SHELL_OPERATIONS or (request.get("category") == "shell" and "command" in args):
        return "shell"
    if lowered in {"edit", "multiedit", "str_replace"}:
        return "edit"
    if lowered in {"write", "create", "write_file"}:
        return "create"
    if "diff" in args:
        return "edit"
    if "content" in args and ("file_path" in args or "path" in args):
        return "create"
    if "command" in args and request.get("category") == "shell":
        return "shell"
    return "tool"


KINDS = registry(
    "tui.permission.kinds",
    {},
    "Tool name → the kind of request it is prompted as: shell, monitor, edit, create, mcp, tool, or a new one.",
)

TITLES = registry(
    "tui.permission.titles",
    {
        "shell": "Bash command",
        "monitor": "Monitor",
        "edit": "Edit file",
        "create": "Create file",
        "mcp": "Tool use",
        "tool": "Tool use",
    },
    "Kind of request → the title of its prompt.",
)

SUBJECTS = registry(
    "tui.permission.subjects",
    {},
    "Tool name, kind or * → fn(request, width) -> rows: what the user is asked to approve.",
)


def _agent_name(agents: Mapping | None, agent_id: str) -> str:
    """The agent's display name from an agents mapping, else its id."""
    if not agents or not agent_id:
        return agent_id
    entry = agents.get(agent_id)
    if isinstance(entry, Mapping):
        return str(entry.get("name") or entry.get("id") or agent_id)
    if isinstance(entry, str):
        return entry
    return agent_id


def _is_child(request: Mapping, agents: Mapping | None) -> bool:
    """True when a child agent (not the session's root) asked.

    The request says so outright when it carries ``parent_agent_id``; otherwise
    the agents mapping does, through the agent's own ``parent_id``.
    """
    if request.get("parent_agent_id"):
        return True
    agent_id = str(request.get("agent_id") or "")
    entry = (agents or {}).get(agent_id)
    return isinstance(entry, Mapping) and bool(entry.get("parent_id"))


@part("permission.title", "text")
def prompt_title(request: Mapping, agents: Mapping | None = None) -> str:
    """The title line's words (requirement item 1).

    ``Bash command`` / ``Edit file`` / ``Create file`` / ``Tool use`` /
    ``Monitor``, plus ``· from the <name> agent`` when a child asks.
    """
    title = lookup(TITLES, _kind(request), "Tool use", str)
    if not _is_child(request, agents):
        return title
    agent_id = str(request.get("agent_id") or "")
    name = _agent_name(agents, agent_id) or "child"
    return f"{title} \u00b7 from the {name} agent"


@part("permission.intent", "text")
def prompt_intent(request: Mapping) -> str:
    """The tool call's one-line intent (requirement item 2), or ``""``.

    The daemon puts it in the tool call's ``description``; agt's tool schema
    carries one for ``Bash`` and ``Monitor`` (PERM-21). No description, no line:
    a prompt without an intent is honest, a made-up one is not.
    """
    args = _args(request)
    for value in (request.get("intent"), args.get("description"), request.get("description")):
        if isinstance(value, str) and value.strip():
            return sanitize(_first_line(value))
    return ""


@part("permission.reason", "text")
def prompt_reason(request: Mapping, *, kind: str | None = None) -> str:
    """The reason line (requirement item 4), or ``""`` when there is none.

    Claude Code's shell prompt says ``This command requires approval``, or the
    variable wording when the command cannot be checked before it runs. An
    edit/create prompt shows no reason at all unless the daemon sends one. The
    daemon's internal rule ids are filtered out rather than shown to the user.
    """
    kind = kind or _kind(request)
    reason = str(request.get("reason") or "").strip()
    if reason and not _INTERNAL_REASON.search(reason):
        return sanitize(reason)
    if kind == "shell":
        command = str(_args(request).get("command") or "")
        if _VARIABLE.search(command):
            return "A variable in this command can't be checked before it runs"
        return "This command requires approval"
    if kind == "monitor":
        return "This command requires approval"
    return ""


@part("permission.question", "text")
def prompt_question(request: Mapping) -> str:
    """The question (requirement item 5), in Claude Code's words."""
    kind = _kind(request)
    args = _args(request)
    path = str(args.get("file_path") or args.get("path") or "").strip()
    if kind == "edit":
        return f"Do you want to make this edit to {path}?" if path else "Do you want to make this edit?"
    if kind == "create":
        return f"Do you want to create {path}?" if path else "Do you want to create this file?"
    return "Do you want to proceed?"


def prompt_options(request: Mapping) -> list[str]:
    """The numbered options, in order (requirement item 6).

    Claude Code's captures list a ``switch to auto mode`` option; agt's ``auto``
    is bypass under another name (see ``docs/differences-from-cc.md``), so the
    option is not offered — it would promise a classifier decision that never
    runs. What is offered is what exists here: a plain yes, the "don't ask again
    for <command>" grant agt really keeps, and no.
    """
    kind = _kind(request)
    args = _args(request)
    if kind in ("edit", "create"):
        return [
            "Yes",
            "Yes, and switch to accept edits (auto-approve file edits and common file commands)"
            " for this session (shift+tab)",
            "No",
        ]
    if kind in ("shell", "monitor"):
        command = _first_line(str(args.get("command") or ""))
        if command:
            return ["Yes", f"Yes, and don't ask again for: {sanitize(command)}", "No"]
        return ["Yes", "No"]
    return ["Yes", "No"]


# ── the subject (requirement item 3) ─────────────────────────────────────────


def _shell_subject(command: str, width: int) -> list[Text]:
    """The exact command under a ``│`` gutter, wrapped and never truncated."""
    g = glyphs()
    gutter = f" {g.pipe} "
    body = max(1, width - cell_len(gutter))
    rows: list[Text] = []
    lines = command.splitlines() or [""]
    for line in lines:
        for chunk in _wrap(sanitize(line), body):
            row = Text(gutter, style=style("frame"), no_wrap=True, overflow="crop")
            row.append(chunk, style=style("text"))
            rows.append(row)
    # A trailing blank line inside the command must not vanish silently.
    return rows or [Text(gutter, style=style("frame"))]


#: Lines a unified diff starts with that are not the diff itself.
_DIFF_HEADERS = ("diff --git", "index ", "--- ", "+++ ", "new file mode", "old mode", "new mode")


def _diff_rows_from_text(diff: str, width: int) -> list[Text]:
    """A unified diff as numbered rows: `` {n} +content`` / `` {n} -content``.

    Numbering follows the file the user will end up with: a context line and an
    added line take the new-file number, a removed line the old-file number, so
    a replaced line shows the same number twice — which is the shape Claude
    Code's edit prompt uses. Hunk headers and git headers are dropped: the
    viewer wants the lines, not the bookkeeping.
    """
    rows: list[Text] = []
    old_no = new_no = 1
    seen_hunk = False
    for raw in diff.splitlines():
        if raw.startswith("@@ "):
            match = re.search(r"-(\d+)(?:,\d+)?\s+\+(\d+)", raw)
            if match:
                old_no, new_no = int(match.group(1)), int(match.group(2))
            seen_hunk = True
            continue
        if raw.startswith(_DIFF_HEADERS):
            continue
        if raw.startswith("\\"):
            continue
        marker, body, number = "", raw, new_no
        if raw[:1] in ("+", "-"):
            marker, body = raw[0], raw[1:]
            if marker == "+":
                number = new_no
                new_no += 1
            else:
                number = old_no
                old_no += 1
        elif raw[:1] == " ":
            body = raw[1:]
            old_no += 1
            new_no += 1
        else:
            number = new_no
            old_no += 1
            new_no += 1
        if not seen_hunk and not rows and not raw.strip():
            continue
        # An added/removed row reads `` 16 +def mod(a, b):`` — the marker is
        # glued to the content, exactly as Claude Code's edit prompt draws it.
        prefix = f" {number} {marker}" if marker else f" {number} "
        room = max(1, width - cell_len(prefix))
        token = "diff_add" if marker == "+" else "diff_del" if marker == "-" else "text"
        for index, chunk in enumerate(_wrap(sanitize(body), room)):
            head = prefix if index == 0 else " " * cell_len(prefix)
            if index == 0 and not chunk:
                head = head.rstrip()
            row = Text(head, style=style("muted"), no_wrap=True, overflow="crop")
            row.append(chunk, style=style(token))
            rows.append(row)
    return rows


def _synthetic_diff(args: Mapping) -> str:
    """A one-hunk unified diff from an ``Edit`` call's old/new strings.

    The request carries the replacement, not the file, so the hunk is the
    replacement itself with line numbers starting at 1. That is honest: it
    shows exactly what will be removed and what will be added.
    """
    old = str(args.get("old_string") or "").splitlines()
    new = str(args.get("new_string") or "").splitlines()
    header = f"@@ -1,{max(1, len(old))} +1,{max(1, len(new))} @@"
    body = [f"-{line}" for line in old] + [f"+{line}" for line in new]
    return "\n".join([header, *body])


def _diff_subject(request: Mapping, width: int) -> list[Text]:
    """The diff, via :func:`_diff_rows_from_text`.

    NOTE — seam: ``agt.tui.diff`` (a fuller diff renderer with word-level
    changes and the transcript's own colours) does not exist yet. When it
    lands, only this function changes: call it here instead of the local
    row builder, and keep the numbered-line contract.
    """
    args = _args(request)
    diff = args.get("diff") or request.get("diff")
    if isinstance(diff, str) and diff.strip():
        rows = _diff_rows_from_text(diff, width)
        if rows:
            return rows
    return _diff_rows_from_text(_synthetic_diff(args), width)


def _numbered_content(content: str, width: int) -> list[Text]:
    """A new file's content as numbered rows (``Create file``'s subject)."""
    rows: list[Text] = []
    for number, line in enumerate(sanitize(content).splitlines() or [""], start=1):
        prefix = f" {number} "
        room = max(1, width - cell_len(prefix))
        for index, chunk in enumerate(_wrap(line, room)):
            head = prefix if index == 0 else " " * cell_len(prefix)
            row = Text(head, style=style("muted"), no_wrap=True, overflow="crop")
            row.append(chunk, style=style("text"))
            rows.append(row)
    return rows


def _value(value) -> str:
    """An argument value as one line: strings quoted, the rest as JSON."""
    if isinstance(value, str):
        return json.dumps(value)
    try:
        return json.dumps(value, ensure_ascii=False)
    except (TypeError, ValueError):
        return str(value)


def _argument_rows(args: Mapping, width: int) -> list[Text]:
    """``key: value`` rows for a tool call's arguments, wrapped with an indent."""
    rows: list[Text] = []
    for key, value in args.items():
        chunks = _padded(f"{key}: {sanitize(_value(value))}", rest="  ", width=width)
        rows.extend(_text_row(chunks, "text"))
    return rows


def _mcp_subject(request: Mapping, width: int) -> list[Text]:
    """``<server> — <Tool Title>: (MCP)`` then the arguments."""
    server, title = _mcp_parts(request)
    head = f"{server} \u2014 {title}: (MCP)"
    rows = _text_row(_padded(sanitize(head), width=width), "text", bold=True)
    rows.extend(_argument_rows(_args(request), width))
    return rows


def _mcp_about(request: Mapping, width: int) -> list[Text]:
    """``About the <server> — <Tool Title>:`` and the tool's own description."""
    description = request.get("tool_description") or _args(request).get("tool_description")
    if not isinstance(description, str) or not description.strip():
        return []
    server, title = _mcp_parts(request)
    g = glyphs()
    rows = _text_row(
        _padded(f"About the {server} \u2014 {title}:", width=width), "muted"
    )
    body = _padded(sanitize(description.strip()), first=f" {g.pipe} ", rest=f" {g.pipe} ", width=width)
    rows.extend(_text_row(body, "text"))
    return rows


def _generic_subject(request: Mapping, width: int) -> list[Text]:
    """A tool call: the tool's name, then its arguments pretty-printed."""
    operation = _operation(request) or "tool"
    rows = _text_row(_padded(sanitize(operation), width=width), "text", bold=True)
    rows.extend(_argument_rows(_args(request), width))
    return rows


def _plugin_subject(request: Mapping, kind: str, width: int) -> list[Text]:
    """The subject as a plugin draws it; ``[]`` for agt's own.

    An empty answer is not an answer: the user must see what they approve. Rows
    wider than the prompt are folded, never cut, for the same reason.
    """
    console = Console(width=width, color_system=None, force_terminal=False)
    for key in (_operation(request), kind, "*"):
        if key not in SUBJECTS._layers:
            continue
        try:
            rows = [
                piece
                for row in as_rows(SUBJECTS.resolve(key)(dict(request), width), width)
                for piece in (row.wrap(console, width, overflow="fold") if cell_len(row.plain) > width else [row])
            ]
            if any(row.plain.strip() for row in rows):
                return rows
            raise ValueError("drew nothing")
        except KeyError as exc:
            if key in SUBJECTS:
                report(SUBJECTS, key, exc)
        except Exception as exc:
            report(SUBJECTS, key, exc)
    return []


def _subject(request: Mapping, width: int) -> list[Text]:
    """The exact subject of the request, chosen by operation."""
    kind = _kind(request)
    if SUBJECTS._layers:
        rows = _plugin_subject(request, kind, width)
        if rows:
            return rows
    args = _args(request)
    if kind in ("shell", "monitor"):
        # A Monitor request is a command too: the prompt shows the command it
        # would run, under the same gutter.
        command = str(args.get("command") or "")
        if command:
            return _shell_subject(command, width)
        return _generic_subject(request, width)
    if kind == "edit":
        return _diff_subject(request, width)
    if kind == "create":
        content = args.get("content")
        if isinstance(content, str):
            return _numbered_content(content, width)
        return _diff_subject(request, width)
    if kind == "mcp":
        return _mcp_subject(request, width)
    return _generic_subject(request, width)


# ── the agt additions ────────────────────────────────────────────────────────


def _expiry_text(request: Mapping, now: datetime | None) -> str:
    """``expires in 42s`` — only when the request carries an ``expires_at``."""
    raw = request.get("expires_at")
    if raw in (None, ""):
        return ""
    moment = _as_datetime(raw)
    if moment is None:
        return ""
    reference = now or datetime.now(UTC)
    if reference.tzinfo is None:
        reference = reference.replace(tzinfo=UTC)
    remaining = (moment - reference).total_seconds()
    if remaining <= 0:
        return "expired"
    return f"expires in {compact_duration(remaining)}"


def _as_datetime(value) -> datetime | None:
    """``expires_at`` as an aware datetime (ISO 8601 string or epoch seconds)."""
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=UTC)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value, tz=UTC)
    if isinstance(value, str):
        text = value.strip().replace("Z", "+00:00")
        try:
            parsed = datetime.fromisoformat(text)
        except ValueError:
            return None
        return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
    return None


@part("permission.meta", "text")
def _meta_text(request: Mapping, agents: Mapping | None, now: datetime | None, clients: Iterable) -> str:
    """The agt-only line under the options: requester, risk, expiry, clients.

    Every field is drawn only when the data is there: a missing risk is
    omitted, never shown as ``risk —`` or as ``risk low``.
    """
    g = glyphs()
    parts: list[str] = []
    agent_id = str(request.get("agent_id") or "")
    if agent_id:
        parts.append(f"agent {_agent_name(agents, agent_id)}")
    risk = str(request.get("risk") or "").strip()
    if risk:
        parts.append(f"risk {risk}")
    expiry = _expiry_text(request, now)
    if expiry:
        parts.append(expiry)
    others = [str(client) for client in clients if client]
    if others:
        parts.append("also attached: " + ", ".join(others))
    return f" {g.sep} ".join(parts)


# ── the whole prompt ─────────────────────────────────────────────────────────


@part("permission.rows")
def prompt_rows(
    request: Mapping,
    width: int,
    *,
    agents: Mapping | None = None,
    focused: int = 0,
    now: datetime | None = None,
    clients: Iterable[str] = (),
    amend: str | None = None,
    options: Sequence[str] | None = None,
) -> list[Text]:
    """A pending request as the rows of the approval prompt (PERM-01).

    *width* is the widest row in cells; every row returned is at most that. A
    subject longer than the width wraps inside itself — a shell command under
    its gutter, a diff under its line numbers — and is never cut, because the
    user is approving the exact text. *focused* indexes :func:`prompt_options`;
    *now* is injected so the expiry countdown is testable. *amend*, when not
    ``None``, is the rejection comment being typed: the focused option's row
    becomes that text after ``No,`` so the user sees the note they are about to
    send (capture ``19-deny-with-comment.txt``). *options* are the labels of the
    actions the caller will carry out, when it holds them; drawing exactly those
    is what keeps a row and its effect from ever disagreeing.
    """
    width = max(1, width)
    rows: list[Text] = []

    rows.extend(_text_row(_padded(prompt_title(request, agents), width=width), "text", bold=True))

    tip = request.get("tip")
    if isinstance(tip, str) and tip.strip():
        rows.extend(_text_row(_padded(f"Tip: {sanitize(tip.strip())}", width=width), "muted"))

    intent = prompt_intent(request)
    if intent:
        rows.extend(_text_row(_padded(intent, width=width), "text"))

    rows.append(_rule(width))
    rows.extend(_subject(request, width))
    rows.append(_rule(width))
    rows.extend(_mcp_about(request, width))

    reason = prompt_reason(request)
    if reason:
        rows.extend(_text_row(_padded(reason, width=width), "muted"))
        rows.append(Text(""))

    rows.extend(_text_row(_padded(prompt_question(request), width=width), "text"))

    for index, label in enumerate(prompt_options(request) if options is None else options):
        number = f"{index + 1}. "
        marker = glyphs().prompt if index == focused else " "
        first = f"{marker} {number}"
        rest = " " * (2 + cell_len(number))
        if amend is not None and index == focused:
            # The row *is* the field while it is being amended: what is typed
            # is what will be sent, so it is drawn where the label was.
            label = f"No, {amend.strip()}" if amend.strip() else "No, "
        for position, (indent, chunk) in enumerate(
            _padded(label, first=first, rest=rest, width=width)
        ):
            row = Text(no_wrap=True, overflow="crop")
            if position == 0:
                row.append(marker, style=style("accent"))
                row.append(indent[len(marker) :], style=style("text"))
            else:
                row.append(indent, style=style("text"))
            row.append(chunk, style=style("text"))
            rows.append(row)

    meta = _meta_text(request, agents, now, clients)
    if meta:
        rows.append(Text(""))
        rows.extend(_text_row(_padded(meta, width=width), "muted"))

    rows.append(Text(""))
    rows.extend(_text_row(_padded(_HINT, width=width), "muted"))
    return [_fit(row, width) for row in rows]


def _fit(row: Text, width: int) -> Text:
    """Cut *row* to *width* cells (a safety net: rows are built to fit already)."""
    if cell_len(row.plain) <= width:
        return row
    trimmed = row.copy()
    trimmed.truncate(max(1, width), overflow="crop")
    return trimmed
