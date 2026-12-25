"""What the approval prompt offers, and what a keystroke does to it (PERM-01..09).

The prompt is a *decision surface*: it replaces the composer while a request is
pending, and every option it draws must be one agt can actually carry out. This
module is the decision model behind those rows — pure, no Textual, no IPC — so
the numbering, the focused option, the amend field and the key handling are
testable without a terminal, and the widget that draws them cannot drift from
what pressing a key really does.

The options, per request kind (``permission_prompt.prompt_options`` draws the
labels):

``shell`` / ``monitor``
    ``1. Yes`` · ``2. Yes, and don't ask again for: <command> *`` · ``3. No``
    The grant is the one agt really keeps (``grant.add`` → ``GrantService``),
    and its pattern is the command with a trailing `` *`` wildcard, so
    ``make test *`` covers ``make test -q``.
``edit`` / ``create``
    ``1. Yes`` · ``2. Yes, and switch to accept edits … (shift+tab)`` · ``3. No``
    The second option is a mode change (``acceptEdits``), not a grant: Claude
    Code does not remember per-file edits, and neither does agt.
``tool`` / ``mcp`` / anything else
    ``1. Yes`` · ``2. No``

Claude Code's captures also list ``Yes, and switch to auto mode``. agt's ``auto``
is bypass under another name — no classifier runs (``docs/differences-from-cc.md``)
— so a row offering to "switch to auto mode" would imply a judgement that never
happens. It is not drawn: an option that misrepresents what will happen is worse
than one that is missing. ``auto`` is reachable with Shift+Tab, whose pill says
only ``auto mode on``.

Keys
----
* ``1``–``9`` choose that option outright, with no Enter needed.
* ``↑``/``↓`` (and ``ctrl+p``/``ctrl+n``) move the focus; ``Enter`` decides the
  focused option.
* ``Esc`` cancels: the request is rejected, the call does not run.
* ``Tab`` amends the *rejection*: the ``No`` row becomes a one-line field and
  what is typed there is sent as the decision's ``note``, so the model reads
  ``No, keep the file, just say ok`` rather than a bare refusal (capture
  ``19-deny-with-comment.txt``). ``Tab`` on an approving row does nothing,
  because there is no comment to attach to a yes.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, replace
from typing import Any

from agt.plugins import PluginVeto, points, registry
from agt.tui.parts import filtered, lookup, report_point
from agt.tui.permission_prompt import prompt_options
from agt.tui.sanitize import sanitize

__all__ = [
    "Decision",
    "PromptAction",
    "amend_target",
    "answer_of",
    "decision_for",
    "grant_pattern",
    "mode_option",
    "move_focus",
    "prompt_actions",
    "prompt_for",
    "refusal",
]

#: Digits 1..9 pick an option; more than nine options is not a prompt.
MAX_OPTIONS = 9


@dataclass(frozen=True)
class PromptAction:
    """One numbered option, and what choosing it does.

    Every field is *optional in the honest sense*: a ``grant`` is ``None`` when
    the request kind has no rememberable rule, a ``mode`` is ``None`` when the
    option does not change the session's mode, and ``amendable`` marks the one
    row ``Tab`` may turn into a field.
    """

    label: str
    approve: bool
    #: The mode to switch the session to, if choosing this option changes it.
    mode: str | None = None
    #: The rule to record with ``grant.add`` ("don't ask again *"), if any.
    grant: str | None = None
    #: Whether ``Tab`` may turn this row into a rejection comment.
    amendable: bool = False
    #: A plugin's own choice: ``handler(request)``, sync or async, instead of the
    #: fields above. It returns ``True`` or ``False`` to answer the request, a
    #: :class:`Decision` to say more, or ``None`` to go on asking. Anything else,
    #: an exception included, answers nothing.
    handler: Callable[[dict], Any | Awaitable[Any]] | None = None

    @property
    def switches_mode(self) -> bool:
        return self.mode is not None

    @property
    def remembers(self) -> bool:
        return self.grant is not None


@dataclass(frozen=True)
class Decision:
    """What the prompt resolved to: what to send, and in which order.

    The caller sends the grant first (so the rule is durable before the call
    proceeds), then the mode, then the answer — a rejection that carries a
    ``note`` is the "No, keep the file, just say ok" row.
    """

    request_id: str
    approve: bool
    note: str | None = None
    mode: str | None = None
    grant: str | None = None
    #: The tool category the grant applies to (``shell``, ``monitor``, …).
    category: str | None = None
    #: Where the grant is recorded. A shell rule is per *repository*
    #: (``workspace``), which is what Claude Code's "don't ask again" means for
    #: a command; a file-edit rule would be session-lifetime, but agt offers
    #: the mode switch for edits instead, so no edit grant is ever written.
    scope: str = "workspace"

    @property
    def decided(self) -> bool:
        return True


#: The category a grant is recorded against, per request kind.
_GRANT_CATEGORY = registry(
    "tui.permission.grants",
    {"shell": "shell", "monitor": "monitor", "edit": "file_write", "create": "file_write"},
    "Kind of request → the category its \"don't ask again\" rule is recorded under.",
)

ACTIONS = points.declare(
    "tui.permission.actions",
    "filter",
    "The options of a permission prompt, a tuple of PromptAction (context: request, kind). Return your own sequence.",
)
DECISION = points.declare(
    "tui.permission.decision",
    "filter",
    "The Decision the user made (context: request). It may be made stricter, never turned into an approval.",
)


def grant_pattern(request: Mapping) -> str:
    """The rule ``don't ask again`` would record for *request*, or ``""``.

    A shell request remembers its command with a trailing `` *`` wildcard
    (``make test`` → ``make test *``), which is the shape Claude Code shows in
    capture ``15-permission-bash-manual.txt``. The pattern is only offered when
    there is a real command to remember; an empty command is not a rule.
    """
    args = request.get("args")
    args = args if isinstance(args, Mapping) else {}
    command = str(args.get("command") or "").strip()
    if not command:
        return ""
    # One line only: a multi-line script is not a rule anyone can read back.
    command = command.splitlines()[0].strip()
    if not command:
        return ""
    return sanitize(f"{command} *")


def _kind(request: Mapping) -> str:
    """The request's kind, as the prompt's own dispatch decides it."""
    from agt.tui.permission_prompt import _kind as kind_of

    return kind_of(request)


def prompt_actions(request: Mapping) -> list[PromptAction]:
    """The options for *request*, in order, matching ``prompt_options``.

    The two lists are built from the same two facts (the kind and the command)
    and a test asserts that the labels line up one for one, so a drawn label
    and a carried-out action can never point at different things.
    """
    kind = _kind(request)
    labels = prompt_options(request)
    actions: list[PromptAction] = []
    if kind in ("shell", "monitor") and len(labels) == 3:
        pattern = grant_pattern(request)
        actions = [
            PromptAction(labels[0], approve=True),
            PromptAction(labels[1], approve=True, grant=pattern or None),
            PromptAction(labels[2], approve=False, amendable=True),
        ]
    elif kind in ("edit", "create") and len(labels) == 3:
        actions = [
            PromptAction(labels[0], approve=True),
            PromptAction(labels[1], approve=True, mode="acceptEdits"),
            PromptAction(labels[2], approve=False, amendable=True),
        ]
    else:
        actions = [PromptAction(label, approve=index == 0) for index, label in enumerate(labels)]
        for index, action in enumerate(actions):
            if not action.approve:
                actions[index] = PromptAction(action.label, approve=False, amendable=True)
    own = actions[:MAX_OPTIONS]
    if not points.has("filter", ACTIONS):
        return own
    return list(filtered(ACTIONS, tuple(own), _usable, request=dict(request), kind=kind))


def _refuses(action: PromptAction) -> bool:
    """Whether choosing *action* is, by itself, a no."""
    return action.handler is None and not action.approve


def _usable(value: Any) -> tuple[PromptAction, ...]:
    """A plugin's options as they can be offered; raises when they cannot.

    There is always a way to say no: agt's own row is put back when a plugin left
    none, and kept when there are more options than digits.
    """
    if not isinstance(value, list | tuple):
        raise TypeError("expected a sequence of PromptAction")
    options: list[PromptAction] = []
    for action in value:
        if not isinstance(action, PromptAction) or not isinstance(action.label, str) or not action.label.strip():
            raise TypeError(f"not a PromptAction with a label: {action!r}")
        if not isinstance(action.approve, bool) or not (action.handler is None or callable(action.handler)):
            raise TypeError(f"approve must be a bool and handler a function: {action!r}")
        options.append(replace(action, label=sanitize(action.label)))
    if not any(_refuses(action) for action in options[:MAX_OPTIONS]):
        no = next((action for action in options if _refuses(action)), PromptAction("No", False, amendable=True))
        options = [*options[: MAX_OPTIONS - 1], no]
    return tuple(options[:MAX_OPTIONS])


def mode_option(actions: list[PromptAction]) -> int | None:
    """The index of the option that changes the session's mode, or ``None``.

    Claude Code selects that option with Shift+Tab inside the prompt
    (``confirm:cycleMode``): the key does not cycle the mode behind the prompt,
    it *picks* the "approve and switch" row, so one keystroke says both what the
    session should become and that this call is allowed.
    """
    for index, action in enumerate(actions):
        if action.mode:
            return index
    return None


def move_focus(focused: int, step: int, count: int) -> int:
    """The focused index after *step* rows, wrapping at both ends."""
    if count <= 0:
        return 0
    return (focused + step) % count


def amend_target(actions: list[PromptAction], focused: int) -> int | None:
    """The row ``Tab`` may amend from *focused*, or ``None``.

    Claude Code amends the option already focused when it is a rejection; when
    an approving row is focused there is nothing to amend (a yes carries no
    comment), so ``Tab`` is a no-op rather than a jump to some other row.
    """
    if 0 <= focused < len(actions) and actions[focused].amendable:
        return focused
    return None


def _clean_note(text: str) -> str | None:
    """The rejection comment as it will be sent, or ``None`` when empty."""
    note = sanitize(" ".join(text.split())).strip()
    return note or None


def prompt_for(requests, session_id: str) -> dict | None:
    """The request that should hold this session page's composer, or ``None``.

    The prompt replaces *this session's* composer, so only a request raised in
    this session (or by the daemon with no session at all) may take it. When
    several are waiting, the first one in the store's order wins — the same
    order the approvals page lists — and answering it re-runs this function, so
    the next one appears rather than the composer coming back early.
    """
    for request in requests or ():
        if not isinstance(request, Mapping):
            continue
        owner = request.get("session_id")
        if owner == session_id or owner is None:
            return dict(request)
    return None


def decision_for(
    request: Mapping,
    actions: list[PromptAction],
    index: int,
    *,
    note: str = "",
) -> Decision:
    """The decision choosing *index* produces.

    *note* is the amended rejection comment; it is only attached to a rejection,
    because a yes with a comment is a yes whose comment nobody will read.
    """
    request_id = str(request.get("id") or request.get("request_id") or "")
    if not 0 <= index < len(actions):
        # An index off the end cannot approve anything: the honest fallback is
        # the rejection the prompt closes with.
        action = next((action for action in actions if _refuses(action)), PromptAction("No", approve=False))
    else:
        action = actions[index]
    kind = _kind(request)
    decision = Decision(
        request_id=request_id,
        approve=action.approve,
        note=None if action.approve else _clean_note(note),
        mode=action.mode,
        # A grant is recorded as "allow", so it never goes with a no.
        grant=action.grant if action.approve else None,
        category=lookup(_GRANT_CATEGORY, kind, None, str) if action.grant and action.approve else None,
        scope="workspace" if kind in ("shell", "monitor") else "session",
    )
    return _reviewed(request, decision)


def refusal(request: Mapping, note: str = "") -> Decision:
    """No to *request*, whatever the options were."""
    return decision_for(request, [], 0, note=note)


def answer_of(request: Mapping, answer: Any) -> Decision | None:
    """What a handler's *answer* decides; ``None`` when it decided nothing.

    Only ``True`` itself approves: a handler that returned something else truthy
    made a mistake, and a mistake must not run a tool.
    """
    if answer is None:
        return None
    if isinstance(answer, bool):
        return decision_for(request, [PromptAction("", approve=answer)], 0)
    if isinstance(answer, Decision) and isinstance(answer.approve, bool):
        if answer.request_id != str(request.get("id") or request.get("request_id") or ""):
            raise ValueError("a Decision about another request")
        return _reviewed(request, answer)
    raise TypeError(f"expected True, False, None or a Decision, got {type(answer).__name__}")


def _reviewed(request: Mapping, decision: Decision) -> Decision:
    """*decision* after the plugins that review it."""
    if not points.has("filter", DECISION):
        return decision
    try:
        changed = points.apply(DECISION, decision, request=dict(request))
        if not isinstance(changed, Decision) or not isinstance(changed.approve, bool):
            raise TypeError(f"expected a Decision, got {type(changed).__name__}")
        if changed.request_id != decision.request_id:
            raise ValueError("a Decision about another request")
        if changed.approve and not decision.approve:
            raise ValueError("a refusal cannot be turned into an approval")
        return changed
    except PluginVeto as veto:
        return replace(decision, approve=False, grant=None, category=None, mode=None, note=_clean_note(str(veto)))
    except Exception as exc:
        report_point(DECISION, exc)
        return decision
