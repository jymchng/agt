"""Lifecycle hooks: the daemon runs a command at named points in a turn (EXT-01).

Claude Code's hooks are the extension point a user reaches for first, and the
contract is small enough to state exactly. It was measured against a real
Claude Code session on 2026-12-03 (the harness in
``claude-code-parity/docs/research/tui/source-notes/tmux-harness/mksandbox.sh``
writes the config and the helper that logs every invocation), and this module
implements what that measurement showed:

* **Configuration** is a ``hooks`` table keyed by event name, each value a list
  of matcher groups: ``{ "PreToolUse": [ { "matcher": "Bash", "hooks": [ {
  "type": "command", "command": "…" } ] } ] }``. A missing matcher means the
  group matches every tool.
* **Matching** is an exact tool name or a ``|``-separated alternation
  (``"Bash|Edit|Write"``), which is the form the measured config used.
* **Input** is one JSON object on the hook's stdin: ``hook_event_name``,
  ``session_id``, ``cwd``, ``tool_name`` and ``tool_input`` for a tool event.
* **Exit codes** are the control channel. ``0`` succeeds, and anything the hook
  wrote to stdout becomes *added context* for the model (bounded, because an
  accidental ``cat`` of a log file must not become the conversation). ``2``
  **blocks**: stdout/stderr go back to the model as the reason, and for
  ``PreToolUse`` the tool does not run — the measured capture
  (``14-hook-deny-pretooluse.txt``) shows ``● Blocked: commands containing
  forbidden-word are blocked.`` and no permission prompt. Any other code is a
  non-blocking hook error, reported and ignored.

What this module deliberately does not do yet: the ``http``/``prompt``/
``agent``/``mcp_tool`` handler types are *read and reported* (``/hooks`` names
them) but not executed, and there is no per-event async execution or
OpenCode-style ``state.<id>`` trust hashes.

A plugin adds events, handler types and hooks of its own, Python functions
included (``docs/plugins/permissions.md``).

:func:`agt.runtime.lifecycle.Runtime.hooks_for` is the daemon's entry point: it
merges ``config.toml``'s ``[hooks]`` with ``<workspace>/.agt/hooks.json``, and
the turn engine fires ``UserPromptSubmit``, ``PreToolUse`` (where exit ``2``
denies the call), ``PostToolUse`` and ``Stop``.
"""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
import os
import shlex
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from agt.plugins import PluginVeto, points, registry
from agt.seams import operation as around
from agt.seams import table_limit as limit

logger = logging.getLogger(__name__)

__all__ = [
    "EVENTS",
    "Hook",
    "HookOutcome",
    "HookRegistry",
    "build_registry",
    "command_argv",
    "load_registry",
    "payload_for",
    "permission_mode_for_hooks",
    "run_event",
    "run_hook",
]

#: agt's stored permission mode -> the word Claude Code puts in a hook payload.
#: CC reports the *session* mode as one of ``default``/``auto``/``acceptEdits``/
#: ``plan``/``bypassPermissions``/``dontAsk``; agt's internal keys differ only in
#: spelling ``default`` as the manual mode, so this is a translation of the two
#: agt-only names rather than a second vocabulary.
_HOOK_PERMISSION_MODE = registry(
    "hooks.mode_names",
    {
        "auto": "auto",
        "acceptEdits": "acceptEdits",
        "plan": "plan",
        "bypassPermissions": "bypassPermissions",
        "dontAsk": "dontAsk",
    },
    "Permission mode -> the word a hook payload calls it. Any other is default.",
)


def permission_mode_for_hooks(mode: str) -> str:
    """The word a hook payload calls agt's permission *mode*.

    ``auto`` is agt's own extra mode, so it passes through; anything unknown is
    reported as ``default``, which is the mode CC itself calls "manual" and is
    the honest answer for a mode a hook has no name for (ARCH-04: a wrong name
    would make a policy hook branch on a lie).
    """
    return _HOOK_PERMISSION_MODE.get(str(mode or "").strip(), "default")

#: The events this runtime fires, with the wording the claude-code browser uses
#: for them, so ``/hooks`` can describe a row without a second table.
EVENTS = registry(
    "hooks.events",
    {
        "PreToolUse": "Before a tool executes",
        "PostToolUse": "After a tool executes",
        "UserPromptSubmit": "When the user submits a prompt",
        "Stop": "Right before the agent ends its turn",
        "SubagentStop": "Right before a subagent ends its turn",
        "SessionStart": "When a new session starts",
        "SessionEnd": "Right before a session ends",
        "PreCompact": "Before context compaction",
        "PostCompact": "After context compaction",
        "Notification": "When a notification is raised",
    },
    "Hook event -> when it fires.",
)

#: How much a hook may add to the model's context, in characters. A hook that
#: prints more than this is truncated rather than allowed to flood the turn.
MAX_CONTEXT_CHARS = 10_000
#: How long one hook may run before it is killed. Claude Code's default.
DEFAULT_TIMEOUT = 60.0
#: ``stdout``/``stderr`` kept for a non-blocking failure, so the transcript row
#: can name what went wrong without carrying a whole log.
MAX_ERROR_CHARS = 2_000

LIMITS = registry(
    "hooks.limits",
    {"context_chars": MAX_CONTEXT_CHARS, "error_chars": MAX_ERROR_CHARS, "timeout": DEFAULT_TIMEOUT},
    "Sizes and the default timeout of hooks.",
)

PAYLOAD = points.declare("hooks.payload", "filter", "What a hook receives (context: event).")

#: Events that can refuse something. A Python hook that fails there refuses it:
#: a guard that is broken must not wave calls through.
_GATES = frozenset({"PreToolUse"})


@dataclass(frozen=True)
class Hook:
    """One configured hook: an event, an optional matcher, a command."""

    event: str
    command: str
    matcher: str = ""
    #: ``command`` is the only handler type wired today (EXT-02 is the rest).
    type: str = "command"
    timeout: float = DEFAULT_TIMEOUT
    #: Where the group came from: ``user``/``project``/``plugin``, for ``/hooks``.
    source: str = "user"
    #: The function of a ``python`` hook: ``run(data)``, sync or async. It
    #: returns None, text for the model or a :class:`HookOutcome`, and raises
    #: :class:`~agt.plugins.PluginVeto` to block.
    run: Callable[[dict[str, Any]], Any] | None = field(default=None, compare=False)
    #: The hook's whole table as configured, for handler types agt does not know.
    options: dict[str, Any] = field(default_factory=dict, compare=False)

    @around("hooks.match", "(hook, subject) -> bool: does a hook run for this tool?")
    def matches(self, subject: str) -> bool:
        """Does this hook run for *subject* (a tool name)?

        An empty matcher matches everything, ``Bash`` matches only ``Bash`` and
        ``Bash|Edit|Write`` matches any of the three — the alternation form the
        measured Claude Code config used.
        """
        if not self.matcher:
            return True
        wanted = [part.strip() for part in self.matcher.split("|") if part.strip()]
        if not wanted:
            return True
        return subject in wanted


@dataclass
class HookOutcome:
    """What one hook run decided."""

    blocked: bool = False
    #: Text the hook wrote that should reach the model (bounded).
    context: str = ""
    #: The reason shown for a block, or the description of a failure.
    message: str = ""
    exit_code: int | None = None
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    hook: Hook | None = None

    @property
    def failed(self) -> bool:
        """A non-blocking failure: the exit code was neither 0 nor 2."""
        return not self.blocked and bool(self.exit_code not in (None, 0))

    def describe(self) -> str:
        """The one line a transcript row or a test can assert on."""
        if self.blocked:
            return self.message or "blocked by a hook"
        if self.timed_out:
            return f"hook timed out: {self.hook.command if self.hook else ''}".strip()
        if self.failed:
            detail = (self.stderr or self.stdout).strip()
            name = f"{self.hook.event}:{self.hook.matcher}".rstrip(":") if self.hook else "hook"
            return f"{name} hook error: {detail}" if detail else f"{name} hook failed"
        return self.context


@dataclass
class HookRegistry:
    """The hooks that apply to one workspace, indexed by event."""

    hooks: dict[str, list[Hook]] = field(default_factory=dict)
    #: Why a project hook file could not be read, if it could not.
    load_error: str = ""

    def add(self, hook: Hook) -> None:
        self.hooks.setdefault(hook.event, []).append(hook)

    def for_event(self, event: str, subject: str = "") -> list[Hook]:
        return [hook for hook in self.hooks.get(event, ()) if hook.matches(subject)]

    def count(self) -> int:
        return sum(len(items) for items in self.hooks.values())

    def events(self) -> dict[str, int]:
        """``event -> how many hooks``, for ``/hooks``' ``N hooks on M events``."""
        return {event: len(items) for event, items in self.hooks.items() if items}

    def rows(self) -> list[dict[str, Any]]:
        """One row per hook, in Claude Code's ``--hooks`` reading order."""
        rows: list[dict[str, Any]] = []
        for event in EVENTS:
            for hook in self.hooks.get(event, ()):
                rows.append(
                    {
                        "event": event,
                        "when": EVENTS[event],
                        "matcher": hook.matcher or "*",
                        "type": hook.type,
                        "command": hook.command,
                        "source": hook.source,
                    }
                )
        return rows


def _groups(raw: Any) -> list[Hook]:
    """Read one event's matcher groups into :class:`Hook` values."""
    out: list[Hook] = []
    if not isinstance(raw, list):
        return out
    for group in raw:
        if isinstance(group, str):
            # Claude Code also accepts the flat ``["cmd"]`` shorthand.
            out.append(Hook(event="", command=group))
            continue
        if not isinstance(group, dict):
            continue
        matcher = str(group.get("matcher") or "")
        for hook in group.get("hooks") or ():
            if not isinstance(hook, dict):
                continue
            command = str(hook.get("command") or "")
            kind = str(hook.get("type") or "command")
            # Only a handler type that a plugin added can do without a command.
            if not command and (kind == "command" or kind not in HANDLER_TYPES):
                continue
            out.append(
                Hook(
                    event="",
                    command=command,
                    matcher=matcher,
                    type=kind,
                    timeout=float(hook.get("timeout") or limit(LIMITS, "timeout", DEFAULT_TIMEOUT)),
                    options=hook,
                )
            )
    return out


def build_registry(section: Any, source: str = "user") -> HookRegistry:
    """Build the registry from a ``hooks`` mapping (``config.toml`` or a file).

    Only the events in :data:`EVENTS` are kept: an event this runtime never
    fires would be a hook that silently never runs, and reporting it as
    configured would be a lie the user only discovers by waiting.
    """
    registry = HookRegistry()
    if not isinstance(section, dict):
        return registry
    for event, raw in section.items():
        if event not in EVENTS:
            continue
        for hook in _groups(raw):
            registry.add(
                Hook(
                    event=event,
                    command=hook.command,
                    matcher=hook.matcher,
                    type=hook.type,
                    timeout=hook.timeout,
                    source=source,
                    options=hook.options,
                )
            )
    return registry


HOOKS = registry("hooks", doc="Hooks that plugins add: any name -> Hook. They run after the configured ones.")


@around("hooks.load", "(workspace, section) -> HookRegistry: the hooks in effect.")
def load_registry(workspace: str | Path | None, section: Any = None) -> HookRegistry:
    """The effective hooks: the configured ones, then those of plugins."""
    registry = _load_configured(workspace, section)
    for name, hook in HOOKS.items():
        registry.add(replace(hook, command=hook.command or name, source="plugin"))
    return registry


def _load_configured(workspace: str | Path | None, section: Any = None) -> HookRegistry:
    """The configured hooks: ``config.toml`` plus the workspace's own files.

    Claude Code merges hook sources the way it merges settings, so a project can
    add a hook without editing the user's file. agt reads the same two places
    the instruction loader already knows: the ``hooks`` table of
    ``config.toml`` and ``<workspace>/.agt/hooks.json``. A project file that is
    not valid JSON is *named* rather than silently ignored, because a hook the
    user wrote and agt skipped is the worst of both worlds.
    """
    registry = build_registry(section, source="user")
    if not workspace:
        return registry
    project_file = Path(workspace) / ".agt" / "hooks.json"
    try:
        text = project_file.read_text(encoding="utf-8")
    except OSError:
        return registry
    try:
        data = json.loads(text)
    except ValueError:
        # Not silently ignored: a hook file the user wrote and agt skipped is a
        # hook they believe is running. ``/hooks`` shows this note.
        registry.load_error = f"{project_file} is not valid JSON"
        return registry
    hooks = data.get("hooks") if isinstance(data, dict) else None
    if not isinstance(hooks, dict) and isinstance(data, dict):
        # A file written without the ``{"hooks": {…}}`` wrapper is the same
        # table; accepting both means a hand-written file is not silently
        # "valid JSON with no hooks", which is the failure this whole function
        # is careful to name rather than swallow.
        hooks = data
    project = build_registry(hooks if isinstance(hooks, dict) else {}, source="project")
    for items in project.hooks.values():
        for hook in items:
            registry.add(hook)
    return registry


def payload_for(
    event: str,
    *,
    session_id: str = "",
    cwd: str = "",
    tool_name: str = "",
    tool_input: dict | None = None,
    tool_result: str | dict = "",
    prompt: str = "",
    permission_mode: str = "",
    prompt_id: str = "",
    tool_use_id: str = "",
    duration_ms: int | None = None,
    effort: str = "",
    model: str = "",
    source: str = "",
    stop_hook_active: bool | None = None,
    last_assistant_message: str = "",
    **extra: Any,
) -> dict[str, Any]:
    """The JSON a hook receives on stdin, in Claude Code v2.1.337's exact shape.

    Measured 2026-12-07 against a live session (``/tmp/cc-hooks/out``, recorded
    with a ``command`` hook on every event); the fields below are the ones that
    capture wrote, in its order, and each is emitted only when it applies —
    Claude Code omits a key rather than sending an empty one, and a hook that
    saw ``permission_mode: ""`` would have to guess whether that meant "manual"
    or "unknown".

    Common to every event: ``session_id``, ``transcript_path``, ``cwd`` and
    ``hook_event_name``. ``prompt_id`` is present from the turn's
    ``UserPromptSubmit`` onward, ``permission_mode`` likewise (CC's value is the
    *session mode*, e.g. ``auto`` — not agt's internal mode key, see
    :func:`permission_mode_for_hooks`). Tool events add ``tool_name``,
    ``tool_input``, ``tool_use_id`` and — on ``PostToolUse`` — ``tool_response``
    and ``duration_ms``; ``effort`` rides along in the same block. ``Stop``
    carries ``stop_hook_active``, ``last_assistant_message``,
    ``background_tasks`` and ``session_crons``. ``SessionStart`` carries
    ``source`` and ``model``.

    ``tool_response`` is a **structured** value in CC (``{"type": "text",
    "file": {...}}`` for a ``Read``), so a dict is passed through untouched and
    a string is wrapped as ``{"type": "text", "content": …}`` — which at least
    keeps the key's type stable for a hook that parses it.
    """
    data: dict[str, Any] = {
        "session_id": session_id,
        "transcript_path": (
            str(Path(cwd) / ".agt" / f"{session_id}.jsonl") if cwd and session_id else ""
        ),
        "cwd": cwd,
        "hook_event_name": event,
    }
    if prompt_id:
        data["prompt_id"] = prompt_id
    if permission_mode:
        data["permission_mode"] = permission_mode
    if effort:
        data["effort"] = {"level": effort}
    if tool_name:
        data["tool_name"] = tool_name
        data["tool_input"] = tool_input or {}
        if tool_use_id:
            data["tool_use_id"] = tool_use_id
    if tool_result:
        if isinstance(tool_result, dict):
            data["tool_response"] = tool_result
        else:
            data["tool_response"] = {"type": "text", "content": str(tool_result)}
        if duration_ms is not None:
            data["duration_ms"] = int(duration_ms)
    if prompt:
        data["prompt"] = prompt
    if stop_hook_active is not None:
        data["stop_hook_active"] = bool(stop_hook_active)
    if last_assistant_message:
        data["last_assistant_message"] = last_assistant_message
    if source:
        data["source"] = source
    if model:
        data["model"] = model
    data.update(extra)
    return points.apply(PAYLOAD, data, event=event)


def _env(workspace: str | Path | None) -> dict[str, str]:
    env = dict(os.environ)
    if workspace:
        # Claude Code exports the project directory so a hook can address files
        # relative to the workspace even though its own cwd may differ.
        env["CLAUDE_PROJECT_DIR"] = str(workspace)
        env["AGT_WORKSPACE"] = str(workspace)
    return env


async def run_hook(hook: Hook, data: dict[str, Any], *, workspace: str | Path | None = None) -> HookOutcome:
    """Run one hook with the handler of its type."""
    handler = HANDLER_TYPES.get(hook.type, _run_command)
    if handler is _run_command:
        return await _run_command(hook, data, workspace=workspace)
    try:
        outcome = await handler(hook, data, workspace=workspace)
        if not isinstance(outcome, HookOutcome):
            raise TypeError(f"expected a HookOutcome, got {type(outcome).__name__}")
        return replace(outcome, hook=hook)
    except PluginVeto as exc:
        reason = str(exc) or f"{hook.event} blocked by a hook"
        return HookOutcome(hook=hook, blocked=True, exit_code=2, message=reason)
    except Exception as exc:
        logger.warning("%s hook %s failed", hook.event, hook.command, exc_info=True)
        reason = f"hook {hook.command} failed: {exc or type(exc).__name__}"
        if hook.event in _GATES:
            return HookOutcome(hook=hook, blocked=True, exit_code=2, message=reason)
        return HookOutcome(hook=hook, exit_code=1, stderr=str(exc) or type(exc).__name__)


async def _run_python(
    hook: Hook, data: dict[str, Any], *, workspace: str | Path | None = None
) -> HookOutcome:
    """Call a plugin's function in this process."""
    if hook.run is None:
        raise TypeError("a python hook needs run=")
    # Its own copy: what one hook does to the payload must not reach the tool.
    result = hook.run(copy.deepcopy(data))
    if inspect.isawaitable(result):
        result = await asyncio.wait_for(result, timeout=hook.timeout)
    if result is None or isinstance(result, str):
        text = (result or "")[: limit(LIMITS, "context_chars", MAX_CONTEXT_CHARS)]
        return HookOutcome(exit_code=0, stdout=text, context=text)
    return result


async def _run_command(
    hook: Hook, data: dict[str, Any], *, workspace: str | Path | None = None
) -> HookOutcome:
    """Run one command hook and interpret its exit code.

    The command is run through a shell (``shlex`` is only used to decide whether
    it *looks* like a pipeline for the error message; the shell does the work),
    with the payload on stdin, the workspace as cwd and a timeout. A hook that
    hangs is killed and reported rather than blocking the turn forever.
    """
    payload = json.dumps(data)
    cwd = str(workspace) if workspace else None
    try:
        process = await asyncio.create_subprocess_shell(
            hook.command,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd,
            env=_env(workspace),
        )
    except (OSError, ValueError) as exc:
        return HookOutcome(hook=hook, stderr=str(exc), exit_code=-1, message=str(exc))

    try:
        stdout_b, stderr_b = await asyncio.wait_for(
            process.communicate(payload.encode()), timeout=hook.timeout
        )
    except TimeoutError:
        with_suppress = getattr(process, "kill", None)
        if with_suppress is not None:
            process.kill()
        try:
            await asyncio.wait_for(process.wait(), timeout=5.0)
        except (TimeoutError, ProcessLookupError):  # pragma: no cover - kill raced
            pass
        return HookOutcome(hook=hook, timed_out=True, message=f"hook timed out after {hook.timeout:g}s")

    stdout = stdout_b.decode(errors="replace").strip()
    stderr = stderr_b.decode(errors="replace").strip()
    code = process.returncode
    context_chars = limit(LIMITS, "context_chars", MAX_CONTEXT_CHARS)
    error_chars = limit(LIMITS, "error_chars", MAX_ERROR_CHARS)
    if code == 2:
        # Blocking. Claude Code shows the reason and hands it to the model; the
        # measured capture is ``⎿ Error: PreToolUse:Bash hook error: [cmd]: …``
        # for the variant that exits 2 without a message, and a plain
        # ``● Blocked: <message>`` when the hook wrote one.
        reason = (stderr or stdout or "").strip()
        return HookOutcome(
            hook=hook,
            blocked=True,
            exit_code=code,
            stdout=stdout,
            stderr=stderr,
            context=stdout[:context_chars],
            message=reason[:context_chars] or f"{hook.event} blocked by a hook",
        )
    if code != 0:
        return HookOutcome(
            hook=hook,
            exit_code=code,
            stdout=stdout[:error_chars],
            stderr=stderr[:error_chars],
            context=stdout[:context_chars],
        )
    return HookOutcome(
        hook=hook,
        exit_code=code,
        stdout=stdout,
        stderr=stderr,
        context=stdout[:context_chars],
    )


HANDLER_TYPES = registry(
    "hooks.types",
    {"command": _run_command, "python": _run_python},
    "How a hook of each type runs: type -> async (hook, data, *, workspace) -> HookOutcome.",
)


@around("hooks.run", "(registry, event, data, *, workspace, subject) -> outcomes: run every hook of an event.")
async def run_event(
    registry: HookRegistry | None,
    event: str,
    data: dict[str, Any],
    *,
    workspace: str | Path | None = None,
    subject: str = "",
) -> list[HookOutcome]:
    """Run every hook for *event* in order, stopping at the first block.

    Sequential on purpose: a ``PostToolUse`` hook that formats a file and the
    next one that lints it are a pipeline the user wrote in order, and running
    them concurrently would make the order unspecified.
    """
    if registry is None:
        return []
    outcomes: list[HookOutcome] = []
    for hook in registry.for_event(event, subject):
        outcome = await run_hook(hook, data, workspace=workspace)
        outcomes.append(outcome)
        if outcome.blocked:
            break
    return outcomes


def command_argv(command: str) -> list[str]:
    """The argv a command hook would run, for a test or a ``/hooks`` detail row."""
    try:
        return shlex.split(command)
    except ValueError:  # pragma: no cover - an unbalanced quote
        return [command]
