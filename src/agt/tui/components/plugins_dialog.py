"""The ``/plugin`` dialog: every plugin, where it runs, and what went wrong.

The rows come from the plugin host of this process and from the daemon's
``plugins.list``; this module only merges and draws them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any, ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Static

from agt.tui.sanitize import sanitize
from agt.tui.theme import style

__all__ = ["PluginsDialog", "merge_plugins", "plugin_lines"]

#: A plugin's state → the palette token it is drawn in.
_STATE_STYLES = {"active": "success", "failed": "danger"}


def _errors(row: Mapping[str, Any]) -> list[str]:
    errors = row.get("errors")
    return [str(item) for item in (row.get("error"), *(errors if isinstance(errors, list) else ())) if item]


def _once(error: str) -> str:
    """*error* without how often it happened, which differs between processes."""
    return re.sub(r" \(x\d+\)$", "", error)


def merge_plugins(tui: Iterable[Mapping[str, Any]], daemon: Iterable[Mapping[str, Any]] | None) -> list[dict]:
    """One row per plugin name, with its state here and in the daemon.

    ``state`` or ``daemon_state`` is empty when that process does not have the
    plugin (the two may read different configuration files).
    """
    here = {str(row.get("name") or ""): row for row in tui}
    there = {str(row.get("name") or ""): row for row in daemon or ()}
    rows = []
    for name in sorted({*here, *there} - {""}):
        mine, theirs = here.get(name, {}), there.get(name, {})
        known = mine or theirs
        rows.append(
            {
                "name": name,
                "version": str(known.get("version") or ""),
                "description": str(known.get("description") or ""),
                "source": str(known.get("source") or ""),
                "state": str(mine.get("state") or ""),
                "daemon_state": str(theirs.get("state") or ""),
                "errors": [
                    *_errors(mine),
                    # The same failure in both processes is one failure.
                    *(f"daemon: {item}" for item in _errors(theirs) if _once(item) not in map(_once, _errors(mine))),
                ],
            }
        )
    return rows


def plugin_lines(
    rows: Iterable[Mapping[str, Any]], problems: Iterable[str] = (), *, daemon_known: bool = True
) -> list[tuple[str, str]]:
    """The dialog as ``(line, palette token)`` pairs."""
    lines: list[tuple[str, str]] = []
    for row in rows:
        here, there = row["state"], row["daemon_state"]
        state = here or f"{there} (daemon only)"
        if daemon_known and here and here != there:
            state += f" · daemon: {there or 'not loaded'}"
        title = " ".join(part for part in (row["name"], row["version"]) if part)
        token = "danger" if "failed" in (here, there) else _STATE_STYLES.get(here or there, "muted")
        lines.append((f"{title} · {state}", token))
        lines.extend((f"  {row[key]}", "muted") for key in ("description", "source") if row[key])
        lines.extend((f"  {error}", "danger") for error in row["errors"])
    lines.extend((str(problem), "warning") for problem in problems)
    if not daemon_known:
        lines.append(("The daemon did not report its plugins; these are the TUI's.", "warning"))
    return lines


class PluginsDialog(ModalScreen):
    """Every plugin with its state, version and errors; Esc closes."""

    BINDINGS: ClassVar[list] = [
        Binding("escape", "close", "Close"),
        Binding("q", "close", "Close", show=False),
        Binding("enter", "close", "Close", show=False),
    ]

    DEFAULT_CSS = """
    PluginsDialog { align: center middle; background: ansi_default 40%; }
    PluginsDialog #plugins-box {
        width: 90;
        max-width: 100%;
        height: auto;
        max-height: 90%;
        background: ansi_default;
        padding: 0 2;
    }
    PluginsDialog #plugins-text { height: auto; background: ansi_default; }
    """

    def __init__(self, rows: list[dict], problems: list[str], *, daemon_known: bool = True, **kwargs) -> None:
        super().__init__(**kwargs)
        self.rows = rows
        self.problems = problems
        self.daemon_known = daemon_known

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="plugins-box"):
            yield Static(self.render_text(), id="plugins-text")

    def render_text(self) -> Text:
        text = Text()
        text.append("Plugins", style=style("text", bold=True))
        for line, token in plugin_lines(self.rows, self.problems, daemon_known=self.daemon_known):
            text.append("\n")
            text.append(sanitize(line), style=style(token))
        text.append("\n\n/reload-plugins to reload · Esc to close", style=style("subtle"))
        return text

    def action_close(self) -> None:
        self.dismiss(None)
