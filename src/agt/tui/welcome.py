"""The start-up header: a short identity block above the first page.

Rendered as at most four rows, normally three::

     ◆ agt 0.1.0
       opus-4.8 · safe mode
       ~/python_projects/agt  (web-refactor)

- **Line 1** names the product and its version.
- **Line 2** is the model the runtime drives and the mode it is bound to
  (``Safe mode``), or the runtime's connection state when it reports no model.
- **Line 3** is the working directory, home-abbreviated and cut in the middle
  to *fit*, with the session (or git branch) it belongs to.

Under 60 columns lines 2 and 3 merge into one paragraph of at most two rows.
Every colour is a theme token and every non-ASCII character a glyph from
:mod:`agt.tui.theme`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from rich.cells import cell_len
from rich.console import Group
from rich.text import Text

from agt.tui.theme import glyphs, style

__all__ = [
    "MASCOT",
    "TAGLINE",
    "WelcomeInfo",
    "claim_label",
    "git_branch",
    "home_relative",
    "middle_truncate",
    "render_welcome",
]

#: Plain ASCII, so it draws the same under every glyph set and font.
MASCOT = (
    r" /\_/\ ",
    r"( o.o )",
    r" > ^ < ",
)
TAGLINE = "state-driven agent runtime"

#: Below this many columns lines 2 and 3 merge and wrap, and the mascot goes.
NARROW_BELOW = 60
_INDENT = 3
_MASCOT_GAP = 2
#: The most rows the merged paragraph of a narrow terminal may use.
_NARROW_ROWS = 2
_MODE_TOKENS = {"safe": "mode_safe", "plan": "mode_plan", "yolo": "mode_yolo"}


@dataclass(frozen=True, slots=True)
class WelcomeInfo:
    """What the header says."""

    version: str
    #: The runtime's state as one word (``online``, ``offline``).
    state: str = ""
    #: The active mode's name (``Safe``).
    mode: str = "Safe"
    directory: Path = Path(".")
    home: Path = Path(".")
    branch: str = ""
    #: Show the mascot and the tagline (a first run, or ``banner = "full"``).
    mascot: bool = False
    #: A short extra fact for line 2 (the socket, or the session count).
    detail: str = ""
    #: The model the runtime drives, shown ahead of the mode.
    model: str = ""
    #: The session this screen is about, shown after the directory.
    session: str = ""


def claim_label(session: dict) -> str:
    """The front of *session*'s work claim (often a git branch), or ``""``.

    Used for the parenthesised label after the directory: the reference shows
    the branch it is working on, and a claimed branch is the closest thing the
    runtime records.
    """
    for key in ("work_claim", "claim", "branch"):
        value = session.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def git_branch(directory: Path) -> str:
    """The checked-out branch of *directory*, or ``""`` (never raises)."""
    try:
        head = (Path(directory) / ".git" / "HEAD").read_text(encoding="utf-8").strip()
    except Exception:
        return ""
    marker = "ref: refs/heads/"
    return head[len(marker) :] if head.startswith(marker) else ""


def home_relative(path: Path, home: Path) -> str:
    """*path* with the home directory written ``~``."""
    try:
        relative = path.relative_to(home)
    except ValueError:
        return str(path)
    return "~" if not relative.parts else f"~/{relative.as_posix()}"


def middle_truncate(text: str, room: int) -> str:
    """*text* cut to *room* cells, keeping its start and its last path segment.

    ``~/python_projects/agt`` in 15 cells is ``~/py…/agt``.
    """
    ellipsis = glyphs().ellipsis
    if cell_len(text) <= room:
        return text
    room = max(room, cell_len(ellipsis) + 1)
    head, separator, tail = text.rpartition("/")
    last = f"{separator}{tail}" if separator else text
    if cell_len(last) + cell_len(ellipsis) >= room:
        return ellipsis + last[-(room - cell_len(ellipsis)) :]
    keep = room - cell_len(last) - cell_len(ellipsis)
    return head[:keep] + ellipsis + last if head else last[:room]


def _mode_token(mode: str) -> str:
    return _MODE_TOKENS.get(mode.casefold(), "muted")


def _identity(info: WelcomeInfo) -> Text:
    """Line 1: ``◆ agt 0.1.0``."""
    line = Text()
    line.append(f"{glyphs().diamond} ", style("accent"))
    line.append("agt", style("accent", bold=True))
    line.append(f" {info.version}", style("muted"))
    return line


def _state_line(info: WelcomeInfo) -> Text:
    """Line 2: ``opus-4.8 · anthropic · Safe mode``, or the runtime's state.

    The reference leads with the model the runtime drives and the mode it is
    constrained to; a runtime that reports no model shows its connection state
    instead, so the line is never blank.
    """
    sep = f" {glyphs().sep} "
    line = Text()
    if info.model:
        line.append(info.model, style("text"))
        if info.detail:
            line.append(sep, style("muted"))
            line.append(info.detail, style("muted"))
    else:
        token = (
            "success" if info.state.casefold() in ("online", "ready", "connected") else "danger"
        )
        line.append(info.state or "offline", style(token))
        if info.detail:
            line.append(sep, style("muted"))
            line.append(info.detail, style("muted"))
    if line.plain:
        line.append(sep, style("muted"))
    # ``Safe`` is capitalised in the reference: the mode reads as a proper noun.
    line.append(f"{info.mode[:1].upper()}{info.mode[1:]} mode", style(_mode_token(info.mode)))
    return line


def _directory_line(info: WelcomeInfo, room: int) -> Text:
    """Line 3: ``~/python_projects/agt · web-refactor`` (the session's claim)."""
    label = info.session or info.branch
    tail = f"  ({label})" if label else ""
    line = Text()
    line.append(
        middle_truncate(home_relative(info.directory, info.home), max(8, room - len(tail)))
    )
    if tail:
        line.append(tail, style("muted"))
    return line


def _merged(info: WelcomeInfo, width: int) -> list[Text]:
    """Lines 2 and 3 as one paragraph of at most two rows, for a narrow terminal.

    The paragraph is wrapped as a :class:`Text` so the styles survive the fold
    (the reference wraps the object, not its plain string); an over-long merge
    keeps two rows and ends the second with the theme's ellipsis.
    """
    room = max(8, width - _INDENT)
    sep = glyphs().sep
    paragraph = _state_line(info)
    paragraph.append(f" {sep} ", style("muted"))
    paragraph.append_text(_directory_line(info, room))

    rows = paragraph.wrap(_measure(room), room) or [Text("")]
    rows = rows[:_NARROW_ROWS]
    for row in rows:
        row.rstrip()
        if row.plain.endswith(sep):
            row.right_crop(cell_len(sep))
            row.rstrip()
    if paragraph.cell_len > sum(row.cell_len for row in rows):
        rows[-1].append(glyphs().ellipsis, style("muted"))
    return rows


def _measure(room: int) -> Text:
    """A measuring :class:`Text` of *room* cells (``Text.wrap`` wants one)."""
    return Text(" " * max(1, room))


def render_welcome(info: WelcomeInfo, width: int) -> Group:
    """The header at *width* columns: one :class:`Text` per row, none wrapped."""
    narrow = width < NARROW_BELOW
    pad = Text(" " * _INDENT)
    rows: list[Text] = []
    if info.mascot and not narrow:
        lead = 1 + len(MASCOT[0]) + _MASCOT_GAP
        room = width - lead - 1
        texts = [
            _identity(info),
            Text(TAGLINE, style=style("muted")),
            _state_line(info),
            _directory_line(info, room),
        ]
        for index, text in enumerate(texts):
            art = (
                Text(f" {MASCOT[index]}", style("frame", bold=True))
                if index < 3
                else Text(" " * (1 + len(MASCOT[0])))
            )
            row = Text.assemble(art, " " * _MASCOT_GAP)
            row.append_text(text)
            rows.append(row)
    else:
        rows.append(Text(" ").append_text(_identity(info)))
        if info.mascot:
            rows.append(Text.assemble(pad, Text(TAGLINE, style=style("muted"))))
        if narrow:
            rows.extend(Text.assemble(pad, piece) for piece in _merged(info, width))
        else:
            rows.append(Text.assemble(pad, _state_line(info)))
            rows.append(Text.assemble(pad, _directory_line(info, width - _INDENT - 1)))
    for row in rows:
        row.no_wrap = True
        row.overflow = "ellipsis"
    return Group(*rows)


def welcome_lines(info: WelcomeInfo, width: int) -> list[Text]:
    """The header's rows as a list (for widget-based renderers)."""
    import io

    from rich.console import Console

    console = Console(file=io.StringIO(), width=max(1, width), record=True, force_terminal=False)
    console.print(render_welcome(info, width), highlight=False)
    texts: list[Text] = []
    for line in console.export_text(styles=False).splitlines():
        texts.append(Text(line))
    return texts
