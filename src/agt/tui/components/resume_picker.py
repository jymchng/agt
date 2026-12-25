"""The ``/resume`` picker: Claude Code's `Resume session` screen (SESS-03).

Without an argument, ``/resume`` used to open the generic sessions table. Claude
Code opens a picker built for one question -- *which session do I go back to?* --
and this is that screen::

    Resume session
    +--------------------------------------------------------------+
    | Search...                                                    |
    +--------------------------------------------------------------+
      sandbox

    > Reply with the single word ping, then count from 1 to 40...
      23 seconds ago - main - 1.2MB - gpt-6-luna - idle - last: completed

      Ctrl+A to show all projects  Ctrl+B to only show current project
      Space to preview  Ctrl+R to rename  Type to search  Enter to resume
      Esc to close

What a row says comes from the daemon's enriched ``session.list``
(:mod:`agt.sessions.overview`): last activity and outcome, model, branch,
workspace, goal phase, live state and size. A fact the daemon did not supply is
omitted -- the metadata line drops the separator with it rather than printing
``-`` or ``0`` (ARCH-04).

Keys: type to search; Up/Down move; Enter resumes; Space previews (when the
search field is empty, so a space can still be typed in a query); Ctrl+A shows
all projects, Ctrl+B only the current one and Ctrl+W only worktree sessions;
Ctrl+R renames the selected session; Esc closes with ``Resume cancelled``.

Resuming preflights: the session must still exist (``session.get``) and its
workspace directory must still be there before the TUI leaves the picker. A
failure stays on the picker with the reason, instead of navigating to a page
that cannot load.
"""

from __future__ import annotations

from pathlib import Path
from typing import ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Vertical
from textual.screen import Screen
from textual.widgets import Input, Static

from agt.plugins import points, registry
from agt.tui.components.dialog_keys import DialogKeys
from agt.tui.formatters import cut_cells, human_size, relative_time
from agt.tui.parts import Section, declare_limit, filtered, limit, list_of, part, report, sections
from agt.tui.theme import glyphs, style

__all__ = ["ResumePicker", "session_entry", "session_metadata"]

#: How many two-line entries the list shows before scrolling.
VISIBLE_ROWS = declare_limit("resume.visible_rows", 10)

#: A turn status in one short word for the row's outcome chip.
_OUTCOME_WORDS = {
    "completed": "done",
    "failed": "failed",
    "cancelled": "interrupted",
    "running": "running",
    "queued": "queued",
}


def _workspace_label(row: dict) -> str:
    return str(row.get("workspace_name") or "") or str(row.get("workspace_path") or "")


def _size(row: dict) -> str:
    size = int(row.get("size_bytes") or 0)
    return human_size(size) if size else ""


def _live_state(row: dict) -> str:
    live = row.get("live") or {}
    if int(live.get("pending_approvals") or 0):
        return "needs you"
    return "live" if live.get("turn_running") or int(live.get("agents") or 0) else "idle"


def _clients(row: dict) -> str:
    attached = int((row.get("live") or {}).get("attached_clients") or 0)
    return f"{attached} client" + ("" if attached == 1 else "s") if attached else ""


def _outcome(row: dict) -> str:
    status = str((row.get("last_outcome") or {}).get("status") or "")
    return f"last: {_OUTCOME_WORDS.get(status, status)}" if status else ""


def _goal(row: dict) -> str:
    goal = row.get("goal") or {}
    return f"goal: {goal['state']}" if goal.get("state") else ""


_OWN_COLUMNS: dict[str, Section] = {
    "age": Section(0, lambda row: relative_time(str(row.get("last_activity_at") or ""))),
    "branch": Section(10, lambda row: str(row.get("branch") or "")),
    "size": Section(20, _size),
    "model": Section(30, lambda row: str(row.get("model") or "")),
    "state": Section(40, _live_state),
    "clients": Section(50, _clients),
    "outcome": Section(60, _outcome),
    "goal": Section(70, _goal),
}
COLUMNS = registry(
    "tui.resume.columns", _OWN_COLUMNS, "Fact under a session in /resume → Section(order, fn(row) -> str)."
)
SESSIONS = points.declare(
    "tui.resume.sessions",
    "filter",
    "The sessions /resume lists, as dicts, after its own scope and search (context: picker, query). Sort, hide or add.",
)


def session_metadata(row: dict, *, width: int = 120) -> str:
    """The second line of a row: age, branch, size, model, state, outcome, goal.

    Each field is added only when the daemon supplied it, and the line is cut to
    *width* by whole graphemes. No field is ever a placeholder.
    """
    parts: list[str] = []
    for name, column in sections(COLUMNS):
        own = _OWN_COLUMNS.get(name)
        if column is own:
            text = own.render(row)
        else:
            try:
                text = column.render(row)
                if text is not None and not isinstance(text, str):
                    raise TypeError(f"expected a string, got {type(text).__name__}")
            except Exception as exc:
                report(COLUMNS, name, exc)
                text = own.render(row) if own is not None else ""
        if text:
            parts.append(text)
    line = f" {glyphs().sep} ".join(parts)
    return cut_cells(line, max(1, width)) if width else line


@part("resume.entry")
def session_entry(row: dict, *, width: int = 120, selected: bool = False) -> list[Text]:
    """One picker entry: the prompt line, then the metadata line.

    The prompt is what the user typed, so it is the row's title (Claude Code's
    picker shows the same). ``title`` and ``name`` are only fallbacks: a session
    that was renamed keeps its first prompt as the recognisable line? No --
    Claude Code shows the numbered conversation, and a rename is the user's
    explicit answer, so ``title`` wins when set, then the first prompt, then the
    name.
    """
    marker = f"{glyphs().prompt} " if selected else "  "
    head = (
        str(row.get("title") or "")
        or str(row.get("prompt") or "").strip().splitlines()[0:1]
        or [str(row.get("name") or "")]
    )
    if isinstance(head, list):
        head = head[0] if head else ""
    head = " ".join(str(head).split())
    room = max(1, width - len(marker))
    first = Text(marker, style=style("accent") if selected else style("muted"))
    first.append(cut_cells(head, room), style=style("text" if selected else "muted"))
    second = Text("  ")
    second.append(session_metadata(row, width=room), style=style("subtle"))
    return [first, second]


class _SearchInput(Input):
    """The search field, with Claude Code's Space-to-preview when it is empty.

    Space is otherwise an ordinary character, so it stays one the moment the
    query has something in it: stealing it with a priority binding would make a
    search for ``plan mode`` impossible to type.
    """

    async def _on_key(self, event) -> None:
        if event.key == "space" and not self.value:
            event.stop()
            event.prevent_default()
            preview = getattr(self.screen, "action_preview", None)
            if preview is not None:
                preview()
            return
        await super()._on_key(event)


class ResumePicker(DialogKeys, Screen):
    """Searchable, scoped session list with preview, rename and a checked resume."""

    component_name = "tui.resume_picker"

    BINDINGS: ClassVar[list] = [
        Binding("escape", "close", "Close"),
        Binding("up", "move(-1)", "", show=False),
        Binding("down", "move(1)", "", show=False),
        Binding("pageup", "move(-10)", "", show=False),
        Binding("pagedown", "move(10)", "", show=False),
        Binding("ctrl+a", "scope('all')", "All projects", show=False, priority=True),
        Binding("ctrl+b", "scope('project')", "Current project", show=False, priority=True),
        Binding("ctrl+w", "scope('worktrees')", "Worktrees", show=False, priority=True),
        Binding("ctrl+r", "rename", "Rename", show=False, priority=True),
        Binding("space", "preview", "Preview", show=False, priority=True),
    ]

    DEFAULT_CSS = """
    ResumePicker { background: ansi_default; }
    ResumePicker #resume-box { height: auto; max-height: 100%; padding: 0 1; background: ansi_default; }
    ResumePicker #resume-title { height: 1; background: ansi_default; }
    ResumePicker #resume-search {
        height: 3; border: round ansi_default; background: ansi_default; padding: 0 1;
    }
    ResumePicker #resume-search:focus { border: round ansi_default; background: ansi_default; }
    ResumePicker #resume-scope, ResumePicker #resume-notice, ResumePicker #resume-foot {
        height: 1; background: ansi_default;
    }
    ResumePicker #resume-list { height: auto; max-height: 22; background: ansi_default; }
    ResumePicker #resume-preview { height: auto; max-height: 10; background: ansi_default; }
    """

    def __init__(
        self,
        client,
        *,
        current_workspace_id: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.client = client
        self.current_workspace_id = current_workspace_id or ""
        self.rows: list[dict] = []
        self.filtered: list[dict] = []
        self.index = 0
        self.scope = "project" if self.current_workspace_id else "all"
        self.search_query = ""
        self.preview_open = False
        self._preview_cache: dict[str, str] = {}
        self._rename_target: dict | None = None
        self._notice = ""

    # ── layout ──────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        with Vertical(id="resume-box"):
            yield Static(Text(" Resume session", style=style("text", bold=True)), id="resume-title")
            yield _SearchInput(placeholder=f"{glyphs().search} Search…", id="resume-search")
            yield Static("", id="resume-scope")
            yield Static("", id="resume-list")
            yield Static("", id="resume-preview")
            yield Static("", id="resume-notice")
            yield Static("", id="resume-foot")

    def on_mount(self) -> None:
        self.query_one("#resume-search", Input).focus()
        self.run_worker(self._load(), exclusive=False)

    # ── data ────────────────────────────────────────────────────────────────

    async def _load(self) -> None:
        try:
            result = await self.client.request("session.list", {})
        except Exception as exc:
            self._notice = f"could not list sessions: {exc}"
            self._paint()
            return
        self.rows = list(result.get("sessions") or [])
        # Claude Code orders by recency; the daemon returns creation order.
        self.rows.sort(key=lambda row: str(row.get("last_activity_at") or row.get("updated_at") or ""), reverse=True)
        self._apply_filter()

    def _apply_filter(self) -> None:
        needle = self.search_query.strip().casefold()
        rows = self.rows
        if self.scope == "project" and self.current_workspace_id:
            rows = [row for row in rows if str(row.get("workspace_id") or "") == self.current_workspace_id]
        elif self.scope == "worktrees":
            rows = [row for row in rows if row.get("worktree")]
        if needle:
            rows = [row for row in rows if needle in self._search_text(row)]
        self.filtered = filtered(SESSIONS, list(rows), list_of(dict), picker=self, query=needle)
        rows = self.filtered
        self.index = min(self.index, max(0, len(rows) - 1))
        self._paint()

    def _search_text(self, row: dict) -> str:
        return " ".join(
            str(row.get(key) or "")
            for key in ("name", "title", "prompt", "workspace_name", "workspace_path", "model", "id")
        ).casefold()

    def _scope_word(self) -> str:
        if self.scope == "project":
            row = next(
                (r for r in self.rows if str(r.get("workspace_id") or "") == self.current_workspace_id),
                {},
            )
            return _workspace_label(row) or "current project"
        if self.scope == "worktrees":
            return "worktrees"
        return "all projects"

    def _selected(self) -> dict | None:
        return self.filtered[self.index] if 0 <= self.index < len(self.filtered) else None

    # ── painting ────────────────────────────────────────────────────────────

    def _paint(self) -> None:
        width = max(20, self.size.width or 80)
        self._set("#resume-scope", Text(f" {self._scope_word()}", style=style("accent")))

        body = Text(overflow="crop") if self.filtered else Text()
        if not self.filtered:
            empty = (
                " No sessions in this project yet"
                if self.scope == "project" and not self.search_query
                else " No sessions match"
            )
            body.append(empty, style=style("muted"))
        else:
            visible = max(1, limit("resume.visible_rows", VISIBLE_ROWS))
            start = max(0, min(self.index - visible // 2, len(self.filtered) - visible))
            window = self.filtered[start : start + visible]
            for offset, row in enumerate(window):
                if body.plain:
                    body.append("\n")
                rows = session_entry(row, width=width - 2, selected=start + offset == self.index)
                body.append_text(Text("\n").join(rows))
        self._set("#resume-list", body)

        preview = self._preview_rows(width) if self.preview_open else []
        self._set("#resume-preview", Text("\n".join(preview), style=style("muted")))
        self._set("#resume-notice", Text(f" {self._notice}", style=style("warning")))
        self._set("#resume-foot", self._foot(width))

    def _preview_rows(self, width: int) -> list[str]:
        row = self._selected()
        if row is None:
            return []
        lines = [f" {row.get('name') or ''}  {row.get('id') or ''}"]
        workspace = str(row.get("workspace_path") or "")
        if workspace:
            lines.append(f" workspace: {workspace}")
        facts = [str(row.get(key) or "") for key in ("model", "branch", "permission_mode")]
        facts = [fact for fact in facts if fact]
        if facts:
            lines.append(" " + " · ".join(facts))
        goal = row.get("goal") or {}
        if goal.get("condition"):
            lines.append(f" goal [{goal.get('state') or '?'}]: {goal['condition']}")
        outcome = row.get("last_outcome") or {}
        if outcome.get("status"):
            detail = [str(outcome.get(key) or "") for key in ("status", "stop_reason", "error")]
            lines.append(" last: " + " · ".join(part for part in detail if part))
        cached = self._preview_cache.get(str(row.get("id") or ""))
        if cached:
            lines.append("")
            lines.extend(cached.splitlines())
        return [cut_cells(line, width) for line in lines]

    def _foot(self, width: int) -> Text:
        g = glyphs()
        hints = [
            "Ctrl+A to show all projects",
            "Ctrl+B to only show current project",
        ]
        if any(row.get("worktree") for row in self.rows):
            hints.append("Ctrl+W for worktrees")
        hints += [
            "Space to preview",
            "Ctrl+R to rename",
            "Type to search",
            "Enter to resume",
            "Esc to close",
        ]
        text = f" {g.sep} ".join(hints)
        return Text(cut_cells(text, width), style=style("subtle"))

    def _set(self, selector: str, value) -> None:
        try:
            self.query_one(selector, Static).update(value)
        except Exception:
            pass

    # ── keys ────────────────────────────────────────────────────────────────

    def action_move(self, delta: int) -> None:
        if not self.filtered:
            return
        self.index = (self.index + delta) % len(self.filtered)
        self._paint()

    def action_scope(self, scope: str) -> None:
        if scope == "project" and not self.current_workspace_id:
            self._notice = "no project to scope to: no session is open"
            self._paint()
            return
        self.scope = scope
        self._notice = ""
        self._apply_filter()

    def action_preview(self) -> None:
        search = self.query_one("#resume-search", Input)
        if search.value:
            # A space in a query is a space, not the preview key.
            search.insert_text_at_cursor(" ")
            return
        self.preview_open = not self.preview_open
        row = self._selected()
        if self.preview_open and row is not None:
            self.run_worker(self._load_preview(row), exclusive=False)
        self._paint()

    def action_rename(self) -> None:
        row = self._selected()
        if row is None:
            return
        self._rename_target = row
        self.search_query = ""
        search = self.query_one("#resume-search", Input)
        search.value = ""
        search.placeholder = f"Rename {row.get('name') or row.get('id')} to…"
        search.focus()
        self._paint()

    def action_close(self) -> None:
        if self._rename_target is not None:
            self._cancel_rename()
            return
        self.dismiss(None)

    def _cancel_rename(self) -> None:
        self._rename_target = None
        search = self.query_one("#resume-search", Input)
        search.placeholder = f"{glyphs().search} Search…"
        self._paint()

    # ── input events ────────────────────────────────────────────────────────

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id != "resume-search" or self._rename_target is not None:
            return
        self.search_query = event.value
        self._apply_filter()

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "resume-search":
            return
        if self._rename_target is not None:
            self.run_worker(self._finish_rename(event.value), exclusive=False)
            return
        row = self._selected()
        if row is not None:
            self.run_worker(self._resume(row), exclusive=False)

    async def _finish_rename(self, value: str) -> None:
        row = self._rename_target
        self._rename_target = None
        self.query_one("#resume-search", Input).placeholder = f"{glyphs().search} Search…"
        name = value.strip()
        if row is None or not name:
            self._paint()
            return
        try:
            await self.client.request(
                "session.rename", {"session_id": row["id"], "name": name}
            )
        except Exception as exc:
            self._notice = f"rename failed: {exc}"
            self._paint()
            return
        self._notice = f"renamed to {name}"
        await self._load()

    async def _resume(self, row: dict) -> None:
        """Preflight the chosen session before leaving the picker."""
        session_id = str(row.get("id") or "")
        try:
            detail = await self.client.request("session.get", {"session_id": session_id})
        except Exception as exc:
            self._notice = f"cannot resume {session_id}: {exc}"
            self._paint()
            return
        session = detail.get("session") or {}
        workspace = str(row.get("workspace_path") or "")
        if workspace and not Path(workspace).is_dir():
            self._notice = f"workspace is gone: {workspace}"
            self._paint()
            return
        try:
            if str(session.get("status") or "") not in ("active", "running"):
                await self.client.request("session.resume", {"session_id": session_id})
        except Exception as exc:
            self._notice = f"cannot resume {session_id}: {exc}"
            self._paint()
            return
        self.dismiss({"session_id": session_id, "session": session})

    async def _load_preview(self, row: dict) -> None:
        session_id = str(row.get("id") or "")
        if session_id in self._preview_cache:
            self._paint()
            return
        try:
            result = await self.client.request(
                "session.messages", {"session_id": session_id, "limit": 8}
            )
        except Exception:
            return
        lines: list[str] = []
        for message in (result.get("messages") or [])[-6:]:
            role = str(message.get("role") or message.get("kind") or "?")
            body = " ".join(str(message.get("content") or "").split())
            lines.append(cut_cells(f" {role}: {body}", 100))
        self._preview_cache[session_id] = "\n".join(lines)
        selected = self._selected()
        if selected is not None and str(selected.get("id")) == session_id:
            self._paint()
