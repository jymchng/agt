#!/usr/bin/env python3
"""Regenerate ``traceability.md`` from ``traceability.json`` and validate it.

The JSON file is the source of truth for the matrix; the markdown is a reading
view of the same rows. Running this script keeps them in step and fails loudly
when a row is malformed, so the two files cannot drift.

Usage::

    .venv/bin/python claude-code-parity/docs/tui/traceability.py --check
    .venv/bin/python claude-code-parity/docs/tui/traceability.py --write
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
JSON_PATH = HERE / "traceability.json"
MD_PATH = HERE / "traceability.md"

STATUSES = ("done", "partial", "gap", "planned", "n.a.")

#: Prefix → (section heading, one-line description).
SECTIONS = {
    "ARCH": "1.1 ARCH — cross-cutting rules",
    "LAUNCH": "1.2 LAUNCH — launch, onboarding, trust, exit",
    "TERM": "1.3 TERM — terminal, renderer, scrolling, mouse, clipboard, tmux",
    "A11Y": "1.4 A11Y — accessibility and motion",
    "COMP": "1.5 COMP — composer",
    "CMD": "1.6 CMD — slash commands and the command mechanism",
    "KEY": "1.7 KEY — keybindings",
    "REND": "1.8 REND — conversation, tools, diffs, streaming, animation",
    "PERM": "1.9 PERM — approvals, modes, rules",
    "PLAN": "1.10 PLAN — plan mode, questions, todo checklist",
    "SESS": "1.11 SESS — sessions, context, compaction, rewind, usage",
    "BG": "1.12 BG — background processes, Monitor, scheduling, goal",
    "AGENT": "1.13 AGENT — subagents (child agents are child sessions)",
    "HUB": "1.14 HUB — agent hub (all sessions)",
    "MSG": "1.15 MSG — messaging between agents and sessions",
    "MEM": "1.16 MEM — instruction files and memory",
    "EXT": "1.17 EXT — hooks, skills, custom commands, MCP, output styles, plugins, IDE",
    "CFG": "1.18 CFG — configuration, themes, keybinding file, status line",
    "HEAD": "1.19 HEAD — headless, CLI, SDK, models, providers",
    "STANCE": "STANCE — stance differences from the reference",
}

PRIORITY_HINTS = {}


def load() -> dict:
    with JSON_PATH.open(encoding="utf-8") as handle:
        return json.load(handle)


def validate(rows: dict) -> list[str]:
    """Structural problems with *rows* (empty list means valid)."""
    problems: list[str] = []
    seen: set[str] = set()
    for row_id, row in rows.items():
        if row_id in seen:
            problems.append(f"{row_id}: duplicate id")
        seen.add(row_id)
        prefix = row_id.split("-")[0]
        if prefix not in SECTIONS:
            problems.append(f"{row_id}: unknown prefix {prefix!r}")
        status = row.get("status")
        if status not in STATUSES:
            problems.append(f"{row_id}: status {status!r} is not one of {STATUSES}")
        if status == "done" and not row.get("tests"):
            problems.append(f"{row_id}: done rows must name their tests")
        if status == "n.a." and not (row.get("notes") or row.get("impl")):
            problems.append(f"{row_id}: n.a. rows need a concrete justification")
        for field in ("impl", "notes", "tests"):
            value = row.get(field)
            if value is not None and not isinstance(value, str):
                problems.append(f"{row_id}: {field} must be a string")
        problems.extend(_missing_tests(row_id, row.get("tests") or ""))
    return problems


#: The repository root, two directories above this script's own ``docs/tui``.
ROOT = HERE.parent.parent.parent

_TEST_REF = re.compile(r"(tests/[\w/]+\.py)::([\w:]+)")


def _missing_tests(row_id: str, tests: str) -> list[str]:
    """Cited test nodes that do not exist in the tree.

    A ``tests`` field is the evidence behind a ``done`` row, so a name that no
    longer resolves — renamed, removed, or a pytest *class* written as a
    function — is a claim nobody can check. Four had drifted before this check
    existed, which is why it is part of ``--check`` rather than a one-off script.
    """
    problems: list[str] = []
    for path, name in _TEST_REF.findall(tests):
        file = ROOT / path
        if not file.is_file():
            problems.append(f"{row_id}: tests: no such file {path}")
            continue
        text = file.read_text(encoding="utf-8")
        for part in name.split("::"):
            if not re.search(rf"\b(?:class|(?:async )?def) {re.escape(part)}\b", text):
                problems.append(f"{row_id}: tests: {path}::{name} does not exist")
                break
    return problems


def summary_rows(rows: dict) -> dict[str, Counter]:
    """Count statuses per priority bucket (all rows live in one bucket here)."""
    counts: Counter = Counter(row.get("status") for row in rows.values())
    return {"all": counts}


def _first_sentence(text: str, limit: int = 110) -> str:
    """A short table cell: the row's own words, cut at a word boundary."""
    flat = " ".join((text or "").split())
    if not flat:
        return ""
    if len(flat) <= limit:
        return flat
    cut = flat[:limit].rsplit(" ", 1)[0]
    return cut + "…"


def render(rows: dict) -> str:
    """The markdown view of *rows*."""
    counts = summary_rows(rows)["all"]
    total = len(rows)
    out: list[str] = [
        "# agt requirements traceability matrix",
        "",
        "One row per Claude Code feature: what the feature is, and whether agt has it.",
        "",
        "Status: `done` implemented and tested · `partial` implemented with a stated limit ·",
        "`gap` not implemented · `n.a.` not applicable to agt · `planned` not yet started.",
        "",
        "This file is generated from `traceability.json` by `traceability.py`; edit the",
        "JSON and run `.venv/bin/python claude-code-parity/docs/tui/traceability.py --write`.",
        "",
        "## Summary",
        "",
        "| Priority | done | partial | gap | planned | n.a. | total |",
        "|---|---|---|---|---|---|---|",
        "| all | {} | {} | {} | {} | {} | {} |".format(
            counts["done"],
            counts["partial"],
            counts["gap"],
            counts["planned"],
            counts["n.a."],
            total,
        ),
        "",
    ]
    by_prefix: dict[str, list[tuple[str, dict]]] = {}
    for row_id in sorted(rows, key=_sort_key):
        by_prefix.setdefault(row_id.split("-")[0], []).append((row_id, rows[row_id]))
    for prefix, heading in SECTIONS.items():
        entries = by_prefix.get(prefix)
        if not entries:
            continue
        out.append(f"## {heading}")
        out.append("")
        out.append("| ID | Feature | Status |")
        out.append("|---|---|---|")
        for row_id, row in entries:
            impl = " ".join((row.get("impl") or "").split())
            note = " ".join((row.get("notes") or "").split())
            status = row.get("status", "")
            # A row with no implementation has only its notes to say what the
            # feature is; printing them twice (cell + suffix) reads like a bug.
            if not impl:
                feature = _first_sentence(note)
            else:
                feature = _first_sentence(impl)
                # Skip a note that merely restates the implementation line.
                repeated = note[:40] and note[:40] in impl
                if note and not repeated and status in {"partial", "gap", "n.a.", "planned"}:
                    feature = f"{feature} — {_first_sentence(note, 90)}"
            out.append(f"| {row_id} | {feature.replace('|', '/')} | {status} |")
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def _sort_key(row_id: str) -> tuple[int, int]:
    prefix, _, number = row_id.partition("-")
    order = list(SECTIONS).index(prefix) if prefix in SECTIONS else 99
    try:
        return (order, int(number))
    except ValueError:  # pragma: no cover - ids are always numeric
        return (order, 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="validate and compare, exit 1 on drift")
    group.add_argument("--write", action="store_true", help="rewrite traceability.md")
    args = parser.parse_args(argv)

    rows = load()
    problems = validate(rows)
    for problem in problems:
        print(f"problem: {problem}", file=sys.stderr)
    rendered = render(rows)
    if args.write:
        MD_PATH.write_text(rendered, encoding="utf-8")
        print(f"wrote {MD_PATH} ({len(rows)} rows)")
        return 1 if problems else 0
    current = MD_PATH.read_text(encoding="utf-8") if MD_PATH.exists() else ""
    if current != rendered:
        print("traceability.md is stale; run --write", file=sys.stderr)
        return 1
    print(f"ok: {len(rows)} rows, {len(problems)} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
