"""Writing one ``[ui]`` key back to config.toml, without losing the rest.

Every display setting the TUI owns lives in ``[ui]``, and a user who changes one
from a command expects it to survive a restart. Writing that file is delicate in
a way that reading it is not:

* **Unknown keys must survive.** A newer agt, a commented-out experiment, a key
  from another tool in the same file — a settings dialog that rewrites the file
  from a parsed model would delete all of them. So this writer *edits text*: it
  finds the ``[ui]`` table and the one key in it, and changes nothing else.
* **A partial file must not be left behind.** The write goes to a temporary file
  in the same directory and is renamed over the target, so a crash mid-write
  leaves the old file intact rather than half of each.
* **Comments stay.** A key that is commented out is not touched: the user
  disabled it on purpose, and "helpfully" re-enabling it while they set something
  else is the kind of surprise that makes people stop using a settings command.

Only what this module understands is written: a bare scalar (string, integer,
boolean). A nested table under ``[ui]`` is left exactly as found, because the
writer only ever replaces one assignment line.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from agt.plugins import points

__all__ = [
    "default_config_path",
    "ui_table_text",
    "write_table_setting",
    "write_ui_setting",
]

WRITE = points.declare(
    "config.write", "around", "One setting is written to the file: (table, name, value, path) -> Path."
)

#: The table the TUI's own settings live in.
TABLE = "ui"


def default_config_path() -> Path:
    """Where ``config.toml`` lives: the loader's own answer, not a second copy."""
    from agt.config.paths import config_file_path

    return Path(config_file_path())


def _toml_scalar(value: object) -> str:
    """*value* as a TOML scalar. Booleans before ints: ``bool`` is an ``int``."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    text = str(value)
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _table_bounds(lines: list[str], table: str) -> tuple[int, int] | None:
    """``(start, end)`` of the table's body: after its header, before the next.

    ``None`` when the file has no such table. ``start`` is the index of the first
    body line, ``end`` the index of the next table header (or the file's end).
    """
    header = f"[{table}]"
    start = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if start is None:
            if stripped == header:
                start = index + 1
            continue
        if stripped.startswith("[") and stripped.endswith("]"):
            return start, index
    if start is None:
        return None
    return start, len(lines)


def _assignment(name: str, value: object) -> str:
    return f"{name} = {_toml_scalar(value)}"


def _replace_key(lines: list[str], name: str, value: object, start: int, end: int) -> bool:
    """Replace a live assignment for *name* in the table body; ``True`` if found.

    A commented-out assignment (``# name = ...``) is deliberately not a match: it
    is a setting the user turned off, and re-enabling it as a side effect of
    setting something else is not this module's business.
    """
    for index in range(start, end):
        stripped = lines[index].lstrip()
        if stripped.startswith("#"):
            continue
        if not stripped.startswith(name):
            continue
        rest = stripped[len(name):].lstrip()
        if not rest.startswith("="):
            continue
        indent = lines[index][: len(lines[index]) - len(stripped)]
        lines[index] = f"{indent}{_assignment(name, value)}\n"
        return True
    return False


def ui_table_text(path: Path | str | None = None) -> str:
    """The ``[ui]`` table as it stands, or ``""`` — for a test to read back."""
    return table_text(TABLE, path)


def table_text(table: str, path: Path | str | None = None) -> str:
    """One table's body as it stands, or ``""`` — for a test to read back."""
    target = Path(path) if path else default_config_path()
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return ""
    lines = text.splitlines(keepends=True)
    bounds = _table_bounds(lines, table)
    if bounds is None:
        return ""
    return "".join(lines[bounds[0]: bounds[1]]).strip()


def write_ui_setting(name: str, value: object, path: Path | str | None = None) -> Path:
    """Set ``[ui] <name> = <value>`` in the config file, returning its path.

    The file is created (with just this table) when it does not exist, and the
    table is appended when it exists without one. Everything else in the file —
    other tables, other keys, comments, blank lines, ordering — is left byte for
    byte as it was.
    """
    return write_table_setting(TABLE, name, value, path)


def write_table_setting(
    table: str, name: str, value: object, path: Path | str | None = None
) -> Path:
    """Set ``[table] <name> = <value>``, leaving every other byte of the file alone.

    The settings screen writes ``[ui]`` and ``[notifications]`` and the
    ``[model]`` block, so the table is a parameter rather than a constant. A
    table that is not in the file is created (with only this assignment); one
    that is in the file gets the single line replaced.
    """
    return points.call(WRITE, _write_table_setting, table, name, value, path)


def _write_table_setting(table: str, name: str, value: object, path: Path | str | None) -> Path:
    target = Path(path) if path else default_config_path()
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        existing = target.read_text(encoding="utf-8")
    except OSError:
        existing = ""
    lines = existing.splitlines(keepends=True)
    bounds = _table_bounds(lines, table)
    if bounds is None:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] = lines[-1] + "\n"
        if lines:
            lines.append("\n")
        lines.append(f"[{table}]\n")
        lines.append(f"{_assignment(name, value)}\n")
    else:
        start, end = bounds
        if not _replace_key(lines, name, value, start, end):
            # Append inside the table, after its last non-blank line, so the key
            # lands with its neighbours rather than after the next table's gap.
            insert_at = end
            while insert_at > start and not lines[insert_at - 1].strip():
                insert_at -= 1
            if insert_at > 0 and not lines[insert_at - 1].endswith("\n"):
                lines[insert_at - 1] = lines[insert_at - 1] + "\n"
            lines.insert(insert_at, f"{_assignment(name, value)}\n")

    # A partial file is worse than no write: stage it beside the target and
    # rename, so a crash leaves the old config intact.
    handle, temporary = tempfile.mkstemp(prefix=".config.", suffix=".toml", dir=str(target.parent))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            stream.writelines(lines)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return target
