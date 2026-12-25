"""The one-line session recap (SESS-19, CMD-29).

Claude Code's ``/recap`` posts ``※ recap: <one line>`` — a summary of what the
session has been about, so a reader who came back to a terminal after a day
away knows what they were doing. Two ways to build it:

1. **Ask a model to summarise.** That is what Claude Code does, and that is why
   its recap reads like prose. It costs a second provider call, it can invent
   something the session never said, and agt has no summariser at all.
2. **Describe the durable record.** The item log already holds every prompt,
   every tool call and every turn summary. A recap built from it can be exactly
   true, costs nothing, and cannot hallucinate — but it is a *report*, not a
   summary, and it says so.

agt takes the second path, on purpose. The row's own note records the reason:
agt's job here is to be honest about what it can do without a summariser, and a
recap that names real files and real turn counts is useful in a way a
paraphrase of them is not. The recap therefore always has the same shape:

    ※ recap: 3 turns in agt — edited 2 files, ran 5 commands; last: "fix the
      flaky test"

and never claims more. It is composed from the item log, so a session with no
turns says exactly that rather than inventing a description of nothing.

The daemon owns the composition because the item log is daemon state
(ARCH-01..05); the TUI asks ``session.recap`` and prints what it gets.
"""

from __future__ import annotations

import re
from typing import Any

from agt.plugins import registry
from agt.seams import limit as limit_of
from agt.seams import operation as around

__all__ = ["RECAP_MARK", "RECAP_NOTE", "compose_recap", "recap_from_items"]

#: The mark Claude Code puts in front of the line.
RECAP_MARK = "※"

#: The one sentence a reader needs when a recap is all they get: this is a
#: description of the record, not a model's summary of it.
RECAP_NOTE = "composed from the session record, not summarised"

#: How long a quoted prompt may be before it is cut. A recap is one line; the
#: transcript above it already has the prompt in full.
PROMPT_CHARS = 60

#: The tools whose use is worth naming in a recap, and how to count them.
TOOL_CLAUSES = registry(
    "recap.tools",
    {
        **dict.fromkeys(
            ("write", "write_file", "edit", "edit_file", "patch", "create_file"), ("edited", "file")
        ),
        **dict.fromkeys(("read", "read_file", "view"), ("read", "file")),
        **dict.fromkeys(("bash", "shell", "run_command", "execute"), ("ran", "command")),
    },
    "Tools a recap counts: lower-case name -> (verb, noun), as in 'edited 2 files'.",
)


def _one_line(text: str, limit: int | None = None) -> str:
    """*text* as a single quoted phrase, cut with an ellipsis when long."""
    limit = limit_of("recap.prompt_chars", PROMPT_CHARS) if limit is None else limit
    flat = re.sub(r"\s+", " ", str(text or "")).strip()
    if len(flat) > limit:
        flat = flat[: max(1, limit - 1)].rstrip() + "…"
    return flat


def _plural(count: int, singular: str, plural: str | None = None) -> str:
    """``1 file`` / ``3 files`` — the recap reads as English, not as a log."""
    word = singular if count == 1 else (plural or f"{singular}s")
    return f"{count} {word}"


@around("recap.compose", "(items, *, session_name) -> str: the recap of a session.")
def recap_from_items(items: list[dict[str, Any]], *, session_name: str = "") -> str:
    """Compose the recap line from a session's conversation items.

    Every number comes from an item, so a count of zero is *true* rather than
    missing: a session with no tool calls reports ``no tool calls`` instead of
    dropping the clause and reading as if it did some. The clauses are ordered
    the way a reader wants them — how much happened, then what, then the most
    recent request — and each one is dropped when it has nothing true to say.
    """
    prompts = [item for item in items if str(item.get("kind") or "") == "user"]
    summaries = [item for item in items if str(item.get("kind") or "") == "turn_summary"]
    tools: list[str] = []
    for item in items:
        if str(item.get("kind") or "") != "tool_use":
            continue
        payload = item.get("payload") or {}
        name = str(payload.get("tool") or payload.get("name") or "").strip().casefold()
        if name:
            tools.append(name)

    if not prompts and not summaries:
        return "No turns yet — nothing has been asked in this session."

    turns = len(summaries) or len(prompts)
    # In the table's order: edited, read, ran, then what a plugin counts.
    done = dict.fromkeys(TOOL_CLAUSES.values(), 0)
    for name in tools:
        if name in TOOL_CLAUSES:
            done[TOOL_CLAUSES[name]] += 1

    clauses: list[str] = [f"{_plural(turns, 'turn')} in {session_name}" if session_name else _plural(turns, "turn")]
    work = [f"{verb} {_plural(count, noun)}" for (verb, noun), count in done.items() if count]
    if work:
        clauses.append(", ".join(work))
    elif prompts:
        # A session that only talked did something too, and saying "no tool
        # calls" is more use than leaving the clause out.
        clauses.append("no tool calls")
    last = _last_prompt(prompts)
    if last:
        clauses.append(f'last: "{last}"')
    return "; ".join(clauses) + "."


def _last_prompt(prompts: list[dict[str, Any]]) -> str:
    """The newest user prompt's text, one line, cut — or ``""``."""
    for item in reversed(prompts):
        text = _one_line(str(item.get("content") or ""))
        if text:
            return text
    return ""


@around("recap.line", "(recap) -> str: the recap as it is printed.")
def compose_recap(line: str) -> str:
    """The line as Claude Code prints it: ``※ recap: <line>``."""
    return f"{RECAP_MARK} recap: {line}"
