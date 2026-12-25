"""Plan mode's two pieces of chrome: the header and the approval dialog.

Two traceability rows, one module, because both are the same question asked at
different moments — *what is this session's plan, and where does it live?*

**PLAN-02, the header.** While a session is in plan mode, Claude Code draws a
row above the composer naming the plan file (``captures/claude-code/27-plan-mode-
ask-user-question.txt``)::

    ────────────────────────────────────────────────────────────
     Planning: <plan path>
    ────────────────────────────────────────────────────────────

agt draws the same three rows, with the path the daemon reports. The path is
never derived here: if the daemon cannot name a file that exists, the row says
``Planning`` alone, because a path that does not exist is worse than no path.
(The footer's ``⏸ plan mode on`` pill is a separate surface — PLAN-02's second
half — and lives in :mod:`agt.tui.statusline`.)

**PLAN-04, the approval dialog.** ``captures/tui/47-plan-approval-dialog.txt``
is the anatomy, verbatim::

    ────────────────────────────────────────────────────────────
     Ready to code?

     Here is Claude's plan:
    ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌
     Plan: Add power operation
    ...
    ╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌╌

    ────────────────────────────────────────────────────────────
     Claude has written up a plan and is ready to execute. Would you like to proceed?

     ❯ 1. Yes, and use auto mode
       2. Yes, manually approve edits
       3. Tell Claude what to change
          shift+tab to approve with this feedback

     ctrl+g to edit in Vim · <generated-name>.md

agt adapts two things and keeps the rest: option 1 reads ``Yes, and accept
edits`` because agt has no auto-mode classifier (design D5), and an optional
fourth option clears the context first (Claude Code's
``showClearContextOnPlanAccept``). Focus starts on option 1.

Everything here is pure: functions returning ``list[rich.text.Text]`` at a
width, with no Textual import, so the dialog is testable at 40×12 as well as
120×40. The widget that draws them is
:mod:`agt.tui.components.plan_dialog`; the decision mapping
(:func:`decision_for`) is what an *answer* becomes, and Esc's answer is
:func:`reject_decision`.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from rich.cells import cell_len
from rich.text import Text

from agt.plugins import points
from agt.tui.markdown import markdown_rows
from agt.tui.parts import filtered, part
from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs, style

__all__ = [
    "DIALOG_INDENT",
    "OPTION_ACCEPT_EDITS",
    "OPTION_ACCEPT_MANUAL",
    "OPTION_CLEAR_CONTEXT",
    "OPTION_FEEDBACK",
    "PlanDecision",
    "PlanOption",
    "PlanState",
    "assistant_name",
    "closing_question",
    "decision_for",
    "dialog_title",
    "editor_name",
    "editor_row",
    "options_for",
    "plan_decision_row",
    "plan_dialog_rows",
    "plan_text",
    "planning_header",
    "planning_state",
    "reject_decision",
    "rejected_plan_rows",
]

#: How far every dialog row sits from its left edge (Claude Code indents by one
#: cell; the composer's ``❯`` column is the frame's own and is not used here).
DIALOG_INDENT = " "

#: Option 1: approve and switch to ``acceptEdits`` (Claude Code: "use auto mode";
#: agt has no auto mode, design D5).
OPTION_ACCEPT_EDITS = "Yes, and accept edits"
#: Option 2: approve, but keep asking before each edit (mode ``default``).
OPTION_ACCEPT_MANUAL = "Yes, manually approve edits"
#: Option 3: free text — the plan is revised and planning continues.
OPTION_FEEDBACK = "Tell {assistant} what to change"
#: The optional fourth option: approve into a fresh context.
OPTION_CLEAR_CONTEXT = "Yes, and clear context"

#: The hint under option 3, verbatim from the capture.
FEEDBACK_HINT = "shift+tab to approve with this feedback"


# ── the plan state the daemon reports ────────────────────────────────────────


@dataclass(frozen=True)
class PlanState:
    """What a session's plan is, as much as the daemon will say.

    *active* is the session's permission mode, not a guess: a session holding a
    plan but working in another mode draws no ``Planning:`` row.
    """

    active: bool = False
    path: str = ""
    content: str = ""
    approved: bool = False

    def header_text(self) -> str:
        """``Planning: <path>``, or ``Planning`` when the daemon named no file."""
        if self.path:
            return f"Planning: {self.path}"
        return "Planning"


def planning_state(payload: Mapping[str, Any] | None, *, mode: str = "") -> PlanState:
    """Read :class:`PlanState` out of a ``session.plan`` result.

    The route returns ``{"plan": {"content", "approved", "updated_at", "path"} |
    None, "mode": ...}``. A payload with no mode falls back to *mode*, and a
    payload of another shape (a bare plan dict, the raw plan text, ``None``)
    still yields an honest state rather than an exception: this runs on a
    render path.
    """
    if payload is None:
        return PlanState(active=mode == "plan")
    if isinstance(payload, str):
        return PlanState(active=mode == "plan", content=sanitize(payload))
    if not isinstance(payload, Mapping):
        return PlanState(active=mode == "plan")

    plan = payload.get("plan")
    effective_mode = str(payload.get("mode") or mode or "")
    if isinstance(plan, str):
        return PlanState(active=effective_mode == "plan", content=sanitize(plan))
    if not isinstance(plan, Mapping):
        return PlanState(active=effective_mode == "plan")
    path = str(plan.get("path") or "")
    return PlanState(
        active=effective_mode == "plan",
        # The daemon hands back an absolute path or nothing; an empty string is
        # "no file", which the header words as ``Planning`` alone.
        path=sanitize(path) if path else "",
        content=sanitize(str(plan.get("content") or "")),
        approved=bool(plan.get("approved", False)),
    )


# ── small pure helpers ───────────────────────────────────────────────────────


def _fit(text: str, width: int) -> str:
    """*text* cut to *width* cells with the theme's ellipsis."""
    if width <= 0:
        return ""
    if cell_len(text) <= width:
        return text
    ellipsis = glyphs().ellipsis
    room = width - cell_len(ellipsis)
    if room <= 0:
        return ellipsis[:width]
    return text[:room].rstrip() + ellipsis


def _middle_fit(text: str, width: int) -> str:
    """*text* cut to *width* cells, keeping its start and its last path segment."""
    if width <= 0:
        return ""
    if cell_len(text) <= width:
        return text
    ellipsis = glyphs().ellipsis
    room = max(width, cell_len(ellipsis) + 1)
    head, separator, tail = text.rpartition("/")
    last = f"{separator}{tail}" if separator else text
    if cell_len(last) + cell_len(ellipsis) >= room:
        return ellipsis + last[-(room - cell_len(ellipsis)) :]
    keep = room - cell_len(last) - cell_len(ellipsis)
    return (head[:keep] + ellipsis + last) if head else last[:room]


def _rule_row(width: int, *, dashed: bool = False) -> Text:
    """A full-width rule; *dashed* is the fence the plan sits between."""
    glyph = glyphs()
    mark = glyph.dashed if dashed else glyph.rule
    return Text(mark * max(0, width), style=style("subtle" if dashed else "muted"))


def _blank() -> Text:
    return Text("")


def _indent(width: int) -> str:
    """The dialog's left indent (``""`` on a one-cell-wide surface)."""
    return DIALOG_INDENT if width > 1 else ""


def _wrapped(label: str, width: int, *, indent: str = DIALOG_INDENT, token: str = "text") -> list[Text]:
    """*label* wrapped to *width* cells, words never cut below a cell each."""
    room = max(1, width - cell_len(indent))
    out: list[Text] = []
    line = ""
    for word in label.split():
        candidate = f"{line} {word}".strip()
        if cell_len(candidate) <= room:
            line = candidate
            continue
        if line:
            out.append(Text(indent + line, style=style(token)))
        while cell_len(word) > room:
            out.append(Text(indent + word[:room], style=style(token)))
            word = word[room:]
        line = word
    out.append(Text(indent + line, style=style(token)))
    return out


# ── PLAN-02: the planning header ─────────────────────────────────────────────


@part("plan.header")
def planning_header(
    plan_state: PlanState | Mapping[str, Any] | None,
    session_id: str = "",
    *,
    width: int = 80,
    mode: str = "",
) -> list[Text]:
    """The rows above the composer while planning; ``[]`` when not planning.

    Three rows, as in the capture: a rule, ``Planning: <plan path>``, a rule.
    *session_id* is accepted so a page can pass the whole context it has, but
    it is deliberately **not** used to build a path — the path comes from the
    daemon or it does not appear at all.
    """
    _ = session_id  # deliberately unused: a client never derives a plan path
    state = plan_state if isinstance(plan_state, PlanState) else planning_state(plan_state, mode=mode)
    if not state.active or width <= 0:
        return []
    lead = "Planning: " if state.path else "Planning"
    room = max(1, width - cell_len(DIALOG_INDENT) - cell_len(lead))
    row = Text(no_wrap=True, overflow="crop")
    row.append(DIALOG_INDENT if width > 1 else "")
    row.append(lead, style=style("info", bold=True))
    if state.path:
        # Only the path is shortened (from its middle, so the file name
        # survives); the word ``Planning:`` is the row's reason to exist.
        row.append(_middle_fit(state.path, room), style=style("subtle"))
    return [_rule_row(width), row, _rule_row(width)]


# ── PLAN-04: the approval dialog ─────────────────────────────────────────────


@dataclass(frozen=True)
class PlanOption:
    """One numbered row of the dialog."""

    key: str
    """``accept_edits``, ``accept_manual``, ``feedback`` or ``clear_context``."""
    label: str
    hint: str = ""
    """A hint row drawn under the option (option 3's ``shift+tab …``)."""
    decide: PlanDecision | Callable[[str], Any] | None = None
    """A plugin's own option: the decision it stands for, or ``fn(plan)``, sync or
    async, returning one. ``None`` from it goes on asking; anything else that is
    not a decision, an exception included, answers nothing."""


@dataclass(frozen=True)
class PlanDecision:
    """What an answer to the dialog *means*, independent of any widget.

    *approve* is what the daemon's permission request is answered with;
    *mode* is the permission mode the session should hold afterwards — the
    daemon applies it, this is only the intent; *feedback* is the revised-plan
    text for option 3, and *clear_context* asks the coordinator to carry the
    plan into a fresh session.
    """

    key: str
    approve: bool
    mode: str = ""
    feedback: str = ""
    clear_context: bool = False
    label: str = field(default="", compare=False)

    @property
    def rejects(self) -> bool:
        return not self.approve


OPTIONS = points.declare(
    "tui.plan.options",
    "filter",
    "The options of the plan dialog, a tuple of PlanOption (context: assistant). Return your own sequence.",
)


def _usable_options(value: Any) -> tuple[PlanOption, ...]:
    if not isinstance(value, list | tuple) or not value or len(value) > 9:
        raise TypeError("expected one to nine PlanOptions")
    for option in value:
        if not isinstance(option, PlanOption) or not option.label:
            raise TypeError(f"not a PlanOption with a label: {option!r}")
        if option.decide is None and option.key not in _OWN_KEYS:
            raise TypeError(f"option {option.key!r} says nothing about what it decides")
        if isinstance(option.decide, PlanDecision) and not isinstance(option.decide.approve, bool):
            raise TypeError(f"approve must be a bool: {option.decide!r}")
    return tuple(value)


_OWN_KEYS = frozenset({"accept_edits", "accept_manual", "feedback", "clear_context"})


def options_for(assistant: str = "Claude", *, clear_context: bool = False) -> list[PlanOption]:
    """The dialog's options in order: focus starts on index 0."""
    options = [
        PlanOption("accept_edits", OPTION_ACCEPT_EDITS),
        PlanOption("accept_manual", OPTION_ACCEPT_MANUAL),
        PlanOption("feedback", OPTION_FEEDBACK.format(assistant=assistant), FEEDBACK_HINT),
    ]
    if clear_context:
        options.append(PlanOption("clear_context", OPTION_CLEAR_CONTEXT))
    return list(filtered(OPTIONS, tuple(options), _usable_options, assistant=assistant))


def decision_for(
    index: int,
    *,
    feedback: str = "",
    clear_context: bool = False,
    assistant: str = "Claude",
    options: Sequence[PlanOption] | None = None,
) -> PlanDecision:
    """The decision a numbered option maps to (out-of-range → option 1).

    Claude Code's own mapping: option 1 approves and switches to ``acceptEdits``,
    option 2 approves but keeps asking per edit (``default``), option 3 keeps
    planning so the model can revise. *options* are the ones on screen, when the
    caller holds them.
    """
    if options is None:
        options = options_for(assistant, clear_context=clear_context)
    chosen = options[index] if 0 <= index < len(options) else options[0]
    if isinstance(chosen.decide, PlanDecision):
        return chosen.decide
    if chosen.key == "accept_edits":
        return PlanDecision("accept_edits", True, "acceptEdits", label=chosen.label)
    if chosen.key == "accept_manual":
        return PlanDecision("accept_manual", True, "default", label=chosen.label)
    if chosen.key == "clear_context":
        return PlanDecision(
            "clear_context", True, "acceptEdits", clear_context=True, label=chosen.label
        )
    return PlanDecision(
        "feedback", False, "plan", feedback=sanitize(feedback).strip(), label=chosen.label
    )


def reject_decision() -> PlanDecision:
    """Esc: reject the plan and stay in plan mode so the model revises it."""
    return PlanDecision("reject", False, "plan")


@part("plan.title", "text")
def dialog_title() -> str:
    """The dialog's title row, verbatim."""
    return "Ready to code?"


def assistant_name(value: str | None = None, *, default: str = "Claude") -> str:
    """The name the dialog uses for the agent; *default* when it has none."""
    name = sanitize(str(value or "")).strip()
    return name or default


def editor_name(value: str | None = None, *, default: str = "vi") -> str:
    """The editor's display name: ``$VISUAL``/``$EDITOR``'s basename.

    Claude Code prints the editor it would launch (``ctrl+g to edit in Vim``),
    so ``/usr/bin/nvim`` reads ``nvim`` rather than the whole path.
    """
    raw = sanitize(str(value or "")).strip()
    if not raw:
        return default
    base = raw.rstrip("/").rpartition("/")[2] or raw
    return base


@part("plan.question", "text")
def closing_question(assistant: str = "Claude") -> str:
    """The sentence under the plan, verbatim from the capture."""
    return (
        f"{assistant} has written up a plan and is ready to execute. "
        "Would you like to proceed?"
    )


@part("plan.editor_row")
def editor_row(editor: str = "vi", plan_path: str = "", *, width: int = 80) -> list[Text]:
    """``ctrl+g to edit in <editor> · <plan path>`` — the dialog's last row.

    With no path the row stops after the editor: naming a file that does not
    exist would be a lie, and Claude Code's own row shows an empty path in that
    case. A path too long for the row is cut from its *middle* (the file name
    is the readable end), never by cropping the row, so ``ctrl+g`` always
    survives — it is the key the row exists to teach.
    """
    lead = f"ctrl+g to edit in {editor}"
    room = max(1, width - cell_len(DIALOG_INDENT))
    shown = lead
    if plan_path:
        tail = f" {glyphs().sep} {plan_path}"
        if cell_len(lead) + cell_len(tail) > room:
            path_room = max(1, room - cell_len(lead) - cell_len(f" {glyphs().sep} "))
            tail = f" {glyphs().sep} {_middle_fit(plan_path, path_room)}"
        shown = lead + tail
    shown = _fit(shown, room)
    row = Text(no_wrap=True, overflow="crop")
    row.append(_indent(width))
    key_at = shown.find("ctrl+g")
    if key_at < 0:
        row.append(shown, style=style("muted"))
        return [row]
    row.append(shown[:key_at], style=style("muted"))
    row.append("ctrl+g", style=style("accent", bold=True))
    row.append(shown[key_at + len("ctrl+g") :], style=style("muted"))
    return [row]


def plan_text(request_or_plan: Any) -> str:
    """The plan's Markdown from whatever the caller has.

    Accepted, because the dialog is opened from three places and each holds a
    different object: the permission request (``{"args": {"plan": ...}}`` or
    ``{"plan": ...}``), the item payload, or the plan text itself.
    """
    if request_or_plan is None:
        return ""
    if isinstance(request_or_plan, str):
        return sanitize(request_or_plan)
    if isinstance(request_or_plan, Mapping):
        for holder in (request_or_plan.get("args"), request_or_plan):
            if isinstance(holder, Mapping) and holder.get("plan") is not None:
                return plan_text(holder.get("plan"))
        content = request_or_plan.get("content")
        if content is not None:
            return plan_text(content)
    return ""


@part("plan.rows")
def plan_dialog_rows(
    request_or_plan: Any,
    width: int,
    *,
    focused: int = 0,
    assistant: str = "Claude",
    editor: str = "vi",
    plan_path: str = "",
    clear_context: bool = False,
    options: Sequence[PlanOption] | None = None,
) -> list[Text]:
    """The whole ``Ready to code?`` dialog as rows of at most *width* cells.

    The shape is the capture's, top to bottom: a rule, the title, a blank,
    ``Here is <assistant>'s plan:``, the plan as Markdown between two dashed
    rules, a blank, a rule, the closing question, the numbered options with
    ``❯`` on the focused one, and the ``ctrl+g`` row naming the editor and the
    plan file. Every row honours *width*; nothing is padded, so the caller owns
    the background.
    """
    width = max(1, int(width))
    name = assistant_name(assistant)
    plan = plan_text(request_or_plan)
    if options is None:
        options = options_for(name, clear_context=clear_context)
    focus = focused if 0 <= focused < len(options) else 0

    rows: list[Text] = [_rule_row(width)]
    rows.extend(_wrapped(dialog_title(), width, token="text"))
    rows.append(_blank())

    header = Text(_indent(width))
    header.append(_fit(f"Here is {name}'s plan:", max(1, width - cell_len(DIALOG_INDENT))), style=style("text"))
    rows.append(header)

    inner = max(1, width - cell_len(DIALOG_INDENT))
    rows.append(_rule_row(width, dashed=True))
    if plan.strip():
        for line in markdown_rows(plan, inner):
            row = Text(_indent(width))
            row.append_text(line)
            rows.append(row)
    rows.append(_rule_row(width, dashed=True))

    rows.append(_blank())
    rows.append(_rule_row(width))
    rows.extend(_wrapped(closing_question(name), width))
    rows.append(_blank())

    g = glyphs()
    marker_room = cell_len(f"{g.prompt} ")
    for index, option in enumerate(options):
        row = Text(_indent(width))
        if index == focus:
            row.append(f"{g.prompt} ", style=style("accent", bold=True))
            row.append(
                _fit(f"{index + 1}. {option.label}", max(1, width - cell_len(DIALOG_INDENT) - marker_room)),
                style=style("text", bold=True),
            )
        else:
            row.append(" " * marker_room)
            row.append(
                _fit(f"{index + 1}. {option.label}", max(1, width - cell_len(DIALOG_INDENT) - marker_room)),
                style=style("muted"),
            )
        rows.append(row)
        if option.hint:
            # The hint sits under the option's *text*, as in the capture:
            # ``   3. Tell Claude what to change`` / ``      shift+tab …``.
            hint_lead = " " * (cell_len(f"{index + 1}. "))
            hint = Text(_indent(width) + " " * marker_room + hint_lead)
            hint.append(
                _fit(option.hint, max(1, width - cell_len(DIALOG_INDENT) - marker_room - cell_len(hint_lead))),
                style=style("subtle"),
            )
            rows.append(hint)

    rows.append(_blank())
    rows.extend(editor_row(editor, plan_path, width=width))
    return rows


# ── the rejected plan, in a rounded box ──────────────────────────────────────


@part("plan.box")
def rejected_plan_rows(
    plan: str,
    width: int,
    *,
    note: str = "Plan rejected",
    assistant: str = "Claude",
) -> list[Text]:
    """The plan kept in the transcript in a rounded box, under its decision.

    Claude Code leaves the plan in the transcript after the decision (capture
    ``07-modes-agt.txt``: the box is followed by ``⎿ Plan approved · accept edits
    on``), so the model's next revision is read against what was turned down.
    The box uses the theme's glyph set, so the ASCII set draws ``+---+``.

    *note* is that closing line and nothing else — ``Plan rejected`` for a
    rejection, :func:`plan_decision_row` for an approval, ``""`` while the plan
    is still *awaiting* an answer (a pending plan is not a rejected one).
    """
    glyph = glyphs()
    top_left, top_right, bottom_left, bottom_right, horizontal, vertical = glyph.box
    width = max(4, int(width))
    inner = width - 4  # "│ " … " │"
    rows: list[Text] = []
    rows.append(Text(top_left + horizontal * (width - 2) + top_right, style=style("muted")))
    body = markdown_rows(plan, max(1, inner))
    for line in body or [Text("")]:
        padded = Text(f"{vertical} ", style=style("muted"))
        padded.append_text(line)
        pad = max(0, inner - cell_len(line.plain))
        padded.append(" " * pad + f" {vertical}", style=style("muted"))
        rows.append(padded)
    rows.append(Text(bottom_left + horizontal * (width - 2) + bottom_right, style=style("muted")))
    if note:
        label = Text(glyph.elbow + " ", style=style("muted"))
        label.append(_fit(sanitize(note), max(1, width - 2)), style=style("warning"))
        rows.append(label)
    return rows


#: The footer pill each approving mode wears, as the closing row spells it
#: (``accept edits on``, ``manual mode on``) — the same words as the status line.
_DECISION_MODES = {"acceptEdits": "accept edits on", "default": "manual mode on"}


@part("plan.decided", "text")
def plan_decision_row(
    *,
    approved: bool,
    decision: str = "",
    width: int = 80,
    awaiting: bool = False,
) -> str:
    """The ``⎿`` line under a decided plan; ``""`` when nothing is decided yet.

    Claude Code's row is ``⎿ Plan approved · accept edits on`` (capture
    ``07-modes-agt.txt``). agt says the same thing, and says *nothing* while the
    plan is still waiting for an answer: an unanswered plan is not a rejected
    one, and a transcript that claims otherwise is the screen lying about the
    daemon's state.
    """
    if awaiting:
        return ""
    if not approved:
        return "Plan rejected"
    pill = _DECISION_MODES.get(decision, "")
    if not pill and decision in {"accept_edits", "clear_context"}:
        pill = _DECISION_MODES["acceptEdits"]
    if not pill and decision in {"accept_manual", "approve"}:
        pill = _DECISION_MODES["default"]
    return f"Plan approved · {pill}" if pill else "Plan approved"
