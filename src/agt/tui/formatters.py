"""Presentation-only formatters shared by the TUI status surfaces."""

from __future__ import annotations

import re
from datetime import UTC, datetime

from agt.plugins import registry
from agt.tui.parts import declare_limit, layered, limit, lookup, part

__all__ = [
    "METER_CELLS",
    "compact_duration",
    "compact_token_count",
    "context_band",
    "context_percent",
    "cost_text",
    "cut_cells",
    "fit_or_ellipsis",
    "human_size",
    "meter_cells",
    "middle_truncate",
    "relative_time",
    "short_model",
    "status_token",
    "wrap_display_text",
]

#: Domain status → palette token. Shared so a status reads the same colour in a
#: page header, an agent tree and a table row; ``running`` is success and
#: ``idle`` info, which is the pairing the whole TUI already uses.
STATUS_TOKENS = registry(
    "tui.status.tokens",
    {
        "running": "success",
        "active": "success",
        "online": "success",
        "completed": "success",
        "idle": "info",
        "starting": "info",
        "created": "muted",
        "waiting": "warning",
        "blocked": "warning",
        "interrupted": "warning",
        "paused": "warning",
        "failed": "danger",
        "error": "danger",
        "offline": "danger",
        "terminated": "muted",
        "cancelled": "muted",
        "read-only": "muted",
    },
    "Domain status (running, failed, …) → palette token.",
)


def status_token(status: str, own: str = "") -> str:
    """The palette token a domain *status* should be drawn in.

    *own* is for a surface with a pairing of its own: it stands unless a plugin
    has a say in the status.
    """
    name = status.strip().lower()
    if own and not layered(STATUS_TOKENS, name):
        return own
    return lookup(STATUS_TOKENS, name, "muted", str)


_TOKEN_UNITS = ("k", "M", "B", "T", "P", "E", "Z", "Y", "R", "Q")


@part("format.tokens", "text")
def compact_token_count(count: int) -> str:
    """Return a rounded display value without changing the canonical count."""
    count = max(0, count)
    if count < 1_000:
        return str(count)
    divisor = 1_000
    unit_index = 0
    while True:
        tenths = (count * 10 + divisor // 2) // divisor
        if tenths < 10_000 or unit_index == len(_TOKEN_UNITS) - 1:
            whole, decimal = divmod(tenths, 10)
            number = f"{whole}.{decimal}"
            if unit_index > 0 and decimal == 0:
                number = str(whole)
            return f"{number}{_TOKEN_UNITS[unit_index]}"
        divisor *= 1_000
        unit_index += 1


@part("format.duration", "text")
def compact_duration(seconds: float) -> str:
    """Format elapsed seconds with concise, non-redundant time units."""
    remaining = max(0, int(seconds))
    hours, remaining = divmod(remaining, 3_600)
    minutes, seconds_part = divmod(remaining, 60)
    units: list[str] = []
    if hours:
        units.append(f"{hours}h")
    if minutes:
        units.append(f"{minutes}m")
    if seconds_part or not units:
        units.append(f"{seconds_part}s")
    return " ".join(units)


def wrap_display_text(value: str, width: int) -> list[str]:
    """Wrap plain display text by terminal cells without discarding content."""
    from rich.console import Console
    from rich.text import Text

    columns = max(1, width)
    console = Console(width=columns, color_system=None, force_terminal=False)
    return [line.plain for line in Text(value).wrap(console, width=columns, overflow="fold")]


_DATE_SUFFIX = re.compile(r"-\d{8}$")
_VERSION_SUFFIX = re.compile(r"-(\d+)-(\d+)$")


@part("format.model", "text")
def short_model(label: str, default_provider: str = "anthropic") -> str:
    """The status line's model name: ``anthropic/claude-opus-4-8`` → ``opus-4.8``.

    The vendor prefix ``claude-`` and a date suffix go, and a trailing
    ``-4-8`` version reads ``-4.8``. The provider is kept unless it is the
    default one: ``openai/gpt-4o`` stays ``openai/gpt-4o``.
    """
    provider, separator, name = label.partition("/")
    if not separator:
        provider, name = "", label
    name = _DATE_SUFFIX.sub("", name.rsplit("/", 1)[-1])
    name = name.removeprefix("claude-")
    name = _VERSION_SUFFIX.sub(r"-\1.\2", name)
    return name if provider in ("", default_provider) else f"{provider}/{name}"


def cut_cells(text: str, room: int, *, from_end: bool = False) -> str:
    """*text* cut to *room* terminal cells without splitting a grapheme.

    Rich measures display cells, but slicing by code point can still split a
    grapheme (a base letter from its combining accent, one component of a ZWJ
    emoji). ``split_graphemes`` is the grapheme-aware primitive: it returns
    ``(spans, count)`` where each span is ``(start, end, cell_width)``. A
    grapheme wider than the room left is dropped whole rather than halved, so
    the result never exceeds *room* cells.

    *from_end* keeps the tail instead of the head, which is what a path's last
    segment wants.
    """
    from rich.cells import split_graphemes

    if room <= 0:
        return ""
    spans, _count = split_graphemes(text)
    if from_end:
        spans = list(spans)[::-1]
    out: list[str] = []
    used = 0
    for start, end, size in spans:
        if used + size > room:
            break
        out.append(text[start:end])
        used += size
    if from_end:
        out.reverse()
    return "".join(out)


def fit_or_ellipsis(text: str, width: int) -> str:
    """*text* cut to *width* cells, marked with the theme's ellipsis when cut.

    Unlike :func:`middle_truncate` this keeps the head, which is what a fixed
    column wants: two rows called ``web-refactor-a`` and ``web-refactor-b`` must
    still differ after the cut.
    """
    from rich.cells import cell_len

    from agt.tui.theme import glyphs

    if width <= 0:
        return ""
    if cell_len(text) <= width:
        return text
    return cut_cells(text, max(1, width - cell_len(glyphs().ellipsis))) + glyphs().ellipsis


def middle_truncate(text: str, room: int) -> str:
    """*text* cut to *room* cells, keeping its start and its last path segment.

    Both cuts are grapheme- and cell-aware (:func:`cut_cells`): a CJK path or an
    emoji in the head is never split in half, which would leave a lone surrogate
    half or a broken accent on screen (TERM-26).
    """
    from rich.cells import cell_len

    from agt.tui.theme import glyphs

    ellipsis = glyphs().ellipsis
    if cell_len(text) <= room:
        return text
    room = max(room, cell_len(ellipsis) + 1)
    head, separator, tail = text.rpartition("/")
    last = f"{separator}{tail}" if separator else text
    if cell_len(last) + cell_len(ellipsis) >= room:
        return ellipsis + cut_cells(last, max(0, room - cell_len(ellipsis)), from_end=True)
    keep = room - cell_len(last) - cell_len(ellipsis)
    return cut_cells(head, keep) + ellipsis + last if head else cut_cells(text, room)


def context_percent(tokens: int, window: int) -> int | None:
    """How full the context window is, in whole percent; ``None`` if unknown."""
    if tokens <= 0 or window <= 0:
        return None
    return max(0, round(tokens * 100 / window))


@part("format.context_band", "text")
def context_band(percent: int) -> str:
    """The theme token for a context fill: ``success`` < 60 ≤ ``warning`` < 85 ≤ ``danger``."""
    if percent < 60:
        return "success"
    if percent < 85:
        return "warning"
    return "danger"


#: Cells in the context meter's bar.
METER_CELLS = declare_limit("meter.context_cells", 5)


def meter_cells(percent: int) -> int:
    """Filled cells of the context bar (any use fills at least one)."""
    cells = max(1, limit("meter.context_cells", METER_CELLS))
    filled = min(cells, round(percent * cells / 100))
    return max(1, filled) if percent > 0 else 0


@part("format.cost", "text")
def cost_text(cost: float, status: str) -> str:
    """``$0.42`` (``~$0.42`` when estimated), or ``""`` when no cost was reported."""
    if status not in {"authoritative", "estimated"}:
        return ""
    return f"{'~' if status == 'estimated' else ''}${cost:.2f}"


@part("format.relative_time", "text")
def relative_time(value: str, *, now: datetime | None = None) -> str:
    """``15 seconds ago`` for an ISO timestamp; ``""`` when it cannot be read.

    The resume picker's age column (SESS-03). An unparseable or missing stamp
    is omitted rather than guessed at, and a stamp slightly in the future (two
    clocks disagreeing) reads ``just now`` instead of a negative age.
    """
    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        then = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return ""
    if then.tzinfo is None:
        then = then.replace(tzinfo=UTC)
    moment = now or datetime.now(UTC)
    seconds = int((moment - then).total_seconds())
    if seconds < 5:
        return "just now"
    if seconds < 60:
        size, unit = seconds, "second"
    elif seconds < 3600:
        size, unit = seconds // 60, "minute"
    elif seconds < 86400:
        size, unit = seconds // 3600, "hour"
    else:
        size, unit = seconds // 86400, "day"
    return f"{size} {unit}{'' if size == 1 else 's'} ago"


@part("format.size", "text")
def human_size(count: int) -> str:
    """``23.1KB``, ``1.2MB``, ``812B`` -- a stored size in Claude Code's shape.

    Decimal units and no space, exactly as the resume picker's reference line
    writes them. A negative or missing count is ``0B``.
    """
    size = max(0, int(count or 0))
    if size < 1000:
        return f"{size}B"
    if size < 1_000_000:
        return f"{size / 1000:.1f}KB"
    if size < 1_000_000_000:
        return f"{size / 1_000_000:.1f}MB"
    return f"{size / 1_000_000_000:.1f}GB"
