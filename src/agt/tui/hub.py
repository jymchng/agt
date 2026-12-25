"""The agent hub: sessions grouped by what they need from you.

``agt agents`` listed sessions in whatever order the daemon returned, with no
notion of *what deserves attention*. Claude Code's hub
(``docs/cc-parity/agent-hub-research.md`` §3, §6) is the opposite: sessions are
grouped into ``Needs input`` (a question or a decision), ``Working``, and
``Completed``, with ``Pinned`` and ``Ready for review`` above them when they
apply; a counts line summarises the whole fleet; each row is a fixed-width name,
a live activity column and a right-aligned age.

This module is the model, not the widget: it groups, counts, lays out rows at a
given width, and keeps the selection across refreshes. Everything here is pure
and therefore testable without a terminal, which is the only way to check the
narrow-width rules at 60x20 without a pty.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from rich.cells import cell_len
from rich.text import Text

from agt.plugins import points, registry
from agt.tui.parts import declare_limit, entries, limit, lookup, part
from agt.tui.theme import style

__all__ = [
    "GROUPS",
    "GROUP_COMPLETED",
    "GROUP_NEEDS_INPUT",
    "GROUP_PINNED",
    "GROUP_REVIEW",
    "GROUP_WORKING",
    "SESSIONS",
    "STATES",
    "Hub",
    "HubGroup",
    "HubSession",
    "HubState",
    "counts_line",
]


#: Group titles, in display order. ``Ready for review`` sits between work and
#: history because it is unfinished business the user still owns.
GROUP_PINNED = "Pinned"
GROUP_NEEDS_INPUT = "Needs input"
GROUP_REVIEW = "Ready for review"
GROUP_WORKING = "Working"
GROUP_COMPLETED = "Completed"


@dataclass(frozen=True)
class HubGroup:
    """A heading of the hub; low *order* comes first."""

    order: float
    #: The one-line explanation under the header while the group is empty.
    blurb: str = ""


GROUPS = registry(
    "tui.hub.groups",
    {
        GROUP_PINNED: HubGroup(0, "Sessions you asked to keep at the top"),
        GROUP_NEEDS_INPUT: HubGroup(10, "Sessions that have a question or need your decision land here"),
        GROUP_REVIEW: HubGroup(20, "Sessions with an open pull request that needs you"),
        GROUP_WORKING: HubGroup(30, "Sessions at work, even after you exit"),
        GROUP_COMPLETED: HubGroup(40, "Finished sessions wait here for you to review"),
    },
    "Title -> HubGroup(order, blurb). Sessions of a group that is not here are shown under Completed.",
)


@dataclass(frozen=True)
class HubState:
    """How a session in one state is shown, and where."""

    #: A field of ``Glyphs``, and a palette token.
    glyph: str
    token: str
    #: What the row says when the session has nothing live to report.
    words: str
    group: str = GROUP_COMPLETED


#: `needs_input` is the flower, matching the `✻` Claude Code draws on a session
#: that wants an answer.
STATES = registry(
    "tui.hub.states",
    {
        "needs_input": HubState("flower", "warning", "needs your input", GROUP_NEEDS_INPUT),
        "working": HubState("working_fill", "success", "working…", GROUP_WORKING),
        "starting": HubState("ring_still", "info", "starting…", GROUP_WORKING),
        "review": HubState("ring", "info", "ready for review", GROUP_REVIEW),
        "completed": HubState("bullet", "muted", "done"),
        "failed": HubState("fail", "danger", "failed"),
        "stopped": HubState("ring_still", "muted", "stopped"),
    },
    "Session state -> HubState(glyph, token, words, group). Set a session's state in `tui.hub.sessions`.",
)

#: A state the table does not have.
_OTHER = HubState("bullet", "muted", "")

SESSIONS = points.declare(
    "tui.hub.sessions", "filter", "The HubSessions of the hub (context: rows, what the daemon answered)."
)

#: Name column width. Claude Code uses 27 characters of text at every width it
#: was observed at, with the activity starting two spaces after it.
NAME_WIDTH = declare_limit("hub.name_width", 27)
NAME_GAP = 2


def _name_width() -> int:
    return max(1, limit("hub.name_width", NAME_WIDTH))


def _age(seconds: float) -> str:
    """``12s``, ``4m``, ``3h``, ``2d`` — a coarse, right-aligned age."""
    total = int(max(0.0, seconds))
    if total < 60:
        return f"{total}s"
    if total < 3_600:
        return f"{total // 60}m"
    if total < 86_400:
        return f"{total // 3_600}h"
    return f"{total // 86_400}d"


@dataclass
class HubSession:
    """One row of the hub: a session and everything the row needs to draw it."""

    id: str
    name: str
    state: str = "completed"
    #: The last thing this session said or did — the activity column.
    activity: str = ""
    #: Age in seconds since its last activity.
    age: float = 0.0
    agents: int = 0
    pinned: bool = False
    #: An open pull request label (``#123``), when the session has one.
    pull: str = ""
    #: The session's `/color`, tinting its name.
    color: str = ""

    @property
    def group(self) -> str:
        if self.pinned:
            return GROUP_PINNED
        group = self._shown.group
        return group if group in GROUPS else GROUP_COMPLETED

    @property
    def _shown(self) -> HubState:
        return lookup(STATES, self.state, _OTHER, HubState)

    @property
    def needs_you(self) -> bool:
        return self.state in ("needs_input", "review")

    def glyph_and_token(self) -> tuple[str, str]:
        from agt.tui.theme import glyphs

        shown = self._shown
        value = getattr(glyphs(), shown.glyph, glyphs().bullet)
        # A spinner field is a tuple of frames; a row draws one still frame, so
        # the hub does not spend a redraw per tick on six rows — which is also
        # why the hub needs no separate reduced-motion path: it is already
        # static, and A11Y-01's static-dot requirement is met by drawing the
        # first frame.
        if isinstance(value, tuple):
            value = value[0]
        return str(value), shown.token

    def activity_text(self) -> str:
        return self.activity or self._shown.words


@part("hub.counts", "text")
def counts_line(sessions: list[HubSession]) -> str:
    """``2 awaiting input · 3 working · 1 completed``, or ``nothing running``.

    Only non-empty parts are named, in the hub's fixed order, so the line never
    claims a category that has nothing in it.
    """
    if not sessions:
        return "nothing running"
    needs = sum(1 for s in sessions if s.state == "needs_input")
    working = sum(1 for s in sessions if s.state in ("working", "starting"))
    completed = sum(
        1
        for s in sessions
        if s.state not in ("needs_input", "working", "starting", "review")
    )
    review = sum(1 for s in sessions if s.state == "review")
    parts: list[str] = []
    if needs:
        parts.append(f"{needs} awaiting input")
    if review:
        parts.append(f"{review} ready for review")
    if working:
        parts.append(f"{working} working")
    if completed:
        parts.append(f"{completed} completed")
    return " · ".join(parts) or "nothing running"


@dataclass
class Hub:
    """The hub's model: sessions, the selection, and the group state.

    Grouping, counts and row geometry live here so the page is only paint and
    key wiring, and so the narrow-width rules can be asserted exactly.
    """

    sessions: list[HubSession] = field(default_factory=list)
    #: Selected session id, kept across refreshes so a poll never moves the cursor.
    selected: str = ""
    #: Group titles the user has folded shut.
    collapsed: set[str] = field(default_factory=set)
    #: Whether group headers are drawn at all (off in a flat view).
    grouped: bool = True

    def replace(self, sessions: list[HubSession]) -> None:
        """Install fresh data, keeping the selection when the row still exists."""
        self.sessions = sessions
        if self.selected and not any(s.id == self.selected for s in sessions):
            # The selected session vanished: fall back to the first row that
            # needs attention, which is where the cursor belongs.
            self.selected = self.first_row_id()

    def first_row_id(self) -> str:
        for _title, rows in self.groups():
            if rows:
                return rows[0].id
        return ""

    def groups(self) -> list[tuple[str, list[HubSession]]]:
        """``(title, rows)`` for each non-empty group, in display order.

        A pinned session appears only under ``Pinned``: it is not repeated in
        the group it would otherwise belong to.
        """
        found: dict[str, list[HubSession]] = {}
        for session in self.sessions:
            found.setdefault(session.group, []).append(session)
        titles = [title for title, _group in sorted(entries(GROUPS, HubGroup), key=lambda item: item[1].order)]
        out: list[tuple[str, list[HubSession]]] = []
        # A session whose group a plugin took away is still shown, at the end.
        for title in dict.fromkeys((*titles, *found)):
            rows = found.get(title)
            if not rows:
                continue
            rows.sort(key=lambda s: (s.state != "needs_input", -s.age))
            out.append((title, rows))
        return out

    def rows(self) -> list[tuple[str, HubSession | None]]:
        """The flattened, selectable rows: a group title maps to ``("", "")``."""
        flat: list[tuple[str, HubSession | None]] = []
        for title, rows in self.groups():
            flat.append((title, None))  # the header itself is selectable
            if title in self.collapsed:
                continue
            flat.extend(("", row) for row in rows)
        return flat

    def select(self, session_id: str) -> None:
        self.selected = session_id

    def move(self, delta: int) -> None:
        """Move the selection by *delta* selectable rows."""
        flat = self.rows()
        if not flat:
            return
        ids = [row.id if row is not None else f"group:{title}" for title, row in flat]
        try:
            index = ids.index(self.selected)
        except ValueError:
            index = 0
        self.selected = ids[max(0, min(len(ids) - 1, index + delta))]

    def select_group(self, delta: int) -> None:
        """``Alt+↓``/``Alt+↑``: the next or previous group header, no wrap."""
        headers = [f"group:{title}" for title, _ in self.groups()]
        if not headers:
            return
        try:
            index = headers.index(self.selected)
        except ValueError:
            index = -1 if delta > 0 else len(headers)
        self.selected = headers[max(0, min(len(headers) - 1, index + delta))]

    def toggle_collapse(self, title: str) -> None:
        if title in self.collapsed:
            self.collapsed.discard(title)
        else:
            self.collapsed.add(title)

    def toggle_pin(self, session_id: str) -> bool:
        """Pin or unpin *session_id*; return whether it is now pinned."""
        for session in self.sessions:
            if session.id == session_id:
                session.pinned = not session.pinned
                return session.pinned
        return False

    def selected_session(self) -> HubSession | None:
        for session in self.sessions:
            if session.id == self.selected:
                return session
        return None

    # ── geometry ─────────────────────────────────────────────────────────────

    def activity_width(self, width: int) -> int:
        """Columns left for the activity after the marker, name and age.

        The age column always survives and the name column is fixed, so a narrow
        terminal eats the activity first — which is exactly what the reference
        does at 60 columns (activity 25 characters, age intact).
        """
        # marker(1) + space + name(NAME_WIDTH) + gap + activity + gap + age(4)
        fixed = 1 + 1 + _name_width() + NAME_GAP + 1 + 4
        return max(0, width - fixed)

    @part("hub.row", "row")
    def row_text(self, session: HubSession, width: int) -> Text:
        """One row: marker, state glyph, name, activity, right-aligned age.

        The name field is fixed width and cut with an ellipsis, the activity
        takes what is left, and the age is right-aligned to the edge.
        """
        from agt.tui.formatters import fit_or_ellipsis
        from agt.tui.theme import glyphs

        g = glyphs()
        row = Text(no_wrap=True, overflow="crop")
        chosen = session.id == self.selected
        mark = g.picker_mark if chosen else " "
        token = "accent" if chosen else "subtle"
        row.append(mark, style=style(token, bold=chosen))
        row.append(" ")
        glyph, glyph_token = session.glyph_and_token()
        row.append(glyph, style=style(glyph_token))
        row.append(" ")

        name_width = _name_width()
        name_token = self._name_token(session, chosen)
        name = fit_or_ellipsis(session.name or session.id, name_width)
        row.append(name, style=style(name_token, bold=chosen))
        row.append(" " * (name_width - cell_len(name)))
        row.append(" " * NAME_GAP)

        room = self.activity_width(width)
        age = _age(session.age)
        age_room = max(1, cell_len(age))
        if room > 0:
            activity = fit_or_ellipsis(session.activity_text(), max(1, room - 1))
            row.append(activity, style=style("text" if chosen else "muted"))
            row.append(" " * max(1, room - cell_len(activity)))
        if cell_len(row.plain) + cell_len(age) < width:
            row.append(" " * (width - cell_len(row.plain) - cell_len(age)))
        row.append(age, style=style("subtle"))
        _ = age_room
        return row

    def _name_token(self, session: HubSession, chosen: bool) -> str:
        if session.color:
            # A session's own /color wins: it is how the user tells two rows
            # with similar names apart.
            return session.color
        if chosen:
            return "accent"
        if session.needs_you:
            return "warning"
        return "text"

    @part("hub.group", "row")
    def header_text(self, title: str, count: int, width: int) -> Text:
        """A group header: ``Working 3``, or ``Completed 7`` when folded shut."""
        from agt.tui.formatters import fit_or_ellipsis

        row = Text(no_wrap=True, overflow="crop")
        chosen = self.selected == f"group:{title}"
        token = "accent" if chosen else "subtle"
        label = fit_or_ellipsis(title, max(1, width - 8))
        row.append(label, style=style(token, bold=True))
        folded = title in self.collapsed
        suffix = f" {count}"
        row.append(suffix, style=style("muted"))
        if folded:
            row.append(" ", style=style("muted"))
            row.append("(folded)", style=style("subtle"))
        return row


def hub_rows(hub: Hub, width: int, height: int) -> list[Text]:
    """Everything the hub draws, in order, clipped to *height* rows.

    Kept here rather than in the widget so a test can assert what a 60x20
    terminal shows without mounting anything.
    """
    from agt.tui.formatters import fit_or_ellipsis

    lines: list[Text] = [Text(fit_or_ellipsis(counts_line(hub.sessions), width), style=style("subtle"))]
    lines.append(Text(""))
    for title, rows in hub.groups():
        lines.append(hub.header_text(title, len(rows), width))
        if title not in hub.collapsed:
            for session in rows:
                lines.append(hub.row_text(session, width))
        lines.append(Text(""))
    return lines[: max(0, height)]
