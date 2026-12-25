"""Structured file references: what an ``@`` mention means to the model (COMP-17).

A mention is not only text. When the user types ``@src/agt/tui/mentions.py`` the
composer sends *two* things: the words, exactly as typed, and a structured
reference (``{"path": "src/agt/tui/mentions.py", "kind": "file"}``). The
reference is what makes the mention real:

* the daemon **validates** it against the session's workspace root, so a
  hand-crafted client cannot make the model read ``/etc/shadow`` by mentioning
  ``../../etc/shadow``;
* the daemon **reads** it, bounded, and puts the content in front of the model
  with its path, so the agent has the file's text in context instead of having
  to guess which ``mentions.py`` was meant (there may be several);
* the transcript keeps the reference on the user item, so a re-render, a
  rewind or a fork still knows what the turn was about.

Bounds are deliberate: a mention of a 40 MB log must not blow the context
window or the database row. :data:`MAX_FILE_BYTES` per file and
:data:`MAX_TOTAL_BYTES` per turn, with an explicit ``truncated`` note in the
block itself rather than silent cutting. Binary files are named, not dumped.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from agt.exceptions import PathSafetyError, ProtocolError
from agt.seams import limit, operation, wording

__all__ = [
    "MAX_FILE_BYTES",
    "MAX_REFERENCES",
    "MAX_TOTAL_BYTES",
    "FileReference",
    "parse_references",
    "render_references",
    "resolve_reference",
]

#: How much of one file is put in front of the model.
MAX_FILE_BYTES = 16_000
#: How much of all a turn's references together.
MAX_TOTAL_BYTES = 48_000
#: How many references one turn may carry. A prompt mentioning a hundred files
#: is not a mention, it is a directory dump.
MAX_REFERENCES = 20
#: How many names of a mentioned directory are listed.
MAX_DIR_ENTRIES = 200
#: A NUL byte in the first block means "this is not text"; the model gets the
#: path and a note instead of mojibake.
_SNIFF_BYTES = 4096


@dataclass(frozen=True)
class FileReference:
    """One validated reference: a workspace-relative path and what it is."""

    path: str
    kind: str = "file"
    absolute: str = ""

    def to_dict(self) -> dict:
        return {"path": self.path, "kind": self.kind}


def _workspace_root(root: str | Path) -> Path:
    resolved = Path(root).expanduser().resolve()
    if not resolved.is_dir():
        raise ProtocolError(f"workspace root {str(resolved)!r} is not a directory")
    return resolved


@operation("reference.resolve", "Validate one @ mention: (root, path) -> FileReference, or raise.")
def resolve_reference(root: str | Path, path: str) -> FileReference:
    """Validate one reference against *root*; raise when it escapes.

    The check is the same path-traversal rule tool calls use
    (:meth:`agt.workspaces.worktrees.WorktreeManager.validate_within_workspace`),
    applied to a path that arrives in JSON from a client: resolve the real path
    (symlinks and all) and require it to sit under the resolved root. A
    reference that leaves the workspace is refused, never silently dropped —
    a client that asked for the wrong thing should be told.
    """
    root_path = _workspace_root(root)
    wanted = str(path or "").strip()
    if not wanted:
        raise ProtocolError("a file reference needs a path")
    if wanted.startswith("/") or wanted.startswith("~"):
        # A reference is workspace-relative by definition; an absolute path is
        # accepted only when it already sits inside the workspace.
        candidate = Path(wanted).expanduser()
        resolved = candidate.resolve()
    else:
        resolved = (root_path / wanted).resolve()
    try:
        relative = resolved.relative_to(root_path)
    except ValueError:
        raise PathSafetyError(
            f"file reference {wanted!r} escapes workspace root {str(root_path)!r}"
        ) from None
    is_dir = resolved.is_dir()
    if not resolved.exists():
        raise ProtocolError(f"file reference {wanted!r} does not exist in the workspace")
    return FileReference(
        path=relative.as_posix() + ("/" if is_dir else ""),
        kind="dir" if is_dir else "file",
        absolute=str(resolved),
    )


def parse_references(root: str | Path | None, raw) -> list[FileReference]:
    """Validate a client's reference list, dropping duplicates in order.

    ``raw`` is whatever arrived in the payload: a list of dicts
    (``{"path": …}``), a list of strings, or ``None``. Anything else is a
    protocol error rather than a silent ignore, because a client that thinks it
    sent references and did not would look like a mention that did nothing.
    """
    if not raw:
        return []
    if not isinstance(raw, list):
        raise ProtocolError("file references must be a list")
    if root is None:
        raise ProtocolError("file references need a session with a workspace")
    references: list[FileReference] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, dict):
            path = str(item.get("path") or "")
        elif isinstance(item, str):
            path = item
        else:
            raise ProtocolError("each file reference must be a path or an object with a path")
        reference = resolve_reference(root, path)
        if reference.path in seen:
            continue
        seen.add(reference.path)
        references.append(reference)
        if len(references) >= limit("reference.count", MAX_REFERENCES):
            break
    return references


@operation(
    "reference.read", "What the model sees of a mentioned file: (reference, budget) -> (text, truncated, note). Read PDFs here."
)
def _read_text(reference: FileReference, budget: int) -> tuple[str, bool, str]:
    """``(text, truncated, note)`` for one reference, reading at most *budget* bytes."""
    if reference.kind == "dir":
        try:
            names = sorted(os.listdir(reference.absolute))
        except OSError as exc:
            return "", False, f"could not be listed ({exc.strerror or exc})"
        most = limit("reference.dir_entries", MAX_DIR_ENTRIES)
        listing = "\n".join(names[:most])
        tail = "" if len(names) <= most else f"\n… +{len(names) - most} more entries"
        return f"{listing}{tail}", len(names) > most, ""
    try:
        with open(reference.absolute, "rb") as handle:
            head = handle.read(min(budget + 1, _SNIFF_BYTES + budget))
    except OSError as exc:
        return "", False, f"could not be read ({exc.strerror or exc})"
    if b"\0" in head[:_SNIFF_BYTES]:
        return "", False, "binary file, contents not included"
    payload = head[:budget]
    truncated = len(head) > budget
    text = payload.decode("utf-8", "replace")
    if truncated:
        # Cut at a line boundary when there is one, so the model is not handed
        # half a line and told it is the file.
        kept = text.rsplit("\n", 1)[0]
        text = kept if kept else text
    return text, truncated, ""


@operation(
    "reference.render", "The block for all mentions of a turn: (references, max_file_bytes=, max_total_bytes=) -> str."
)
def render_references(
    references: list[FileReference],
    *,
    max_file_bytes: int | None = None,
    max_total_bytes: int | None = None,
) -> str:
    """The model-facing block for *references*; ``""`` when there are none.

    The shape is Claude Code's: each reference is a tag with its path, so the
    model can tell the user's words from the file text, and the text inside it
    is the file's own content — not a summary, which would be a claim about the
    file the daemon has no right to make.
    """
    if not references:
        return ""
    if max_file_bytes is None:
        max_file_bytes = limit("reference.file_bytes", MAX_FILE_BYTES)
    remaining = limit("reference.total_bytes", MAX_TOTAL_BYTES) if max_total_bytes is None else max_total_bytes
    blocks: list[str] = []
    for reference in references:
        budget = min(max_file_bytes, remaining)
        if budget <= 0:
            blocks.append(
                f'<file-reference path="{reference.path}">not included: the turn\'s '
                f"reference budget is exhausted</file-reference>"
            )
            continue
        text, truncated, note = _read_text(reference, budget)
        remaining -= len(text.encode("utf-8", "replace"))
        if note:
            blocks.append(f'<file-reference path="{reference.path}" note="{note}"/>')
            continue
        suffix = (
            "\n… truncated: the file is longer than this turn's reference budget"
            if truncated
            else ""
        )
        blocks.append(
            f'<file-reference path="{reference.path}">\n{text}{suffix}\n</file-reference>'
        )
    header = wording(
        "reference.header",
        "The user referenced these workspace files with @. Their current contents "
        "are below; read them rather than guessing from the path.",
    )
    return header + "\n\n" + "\n\n".join(blocks)
