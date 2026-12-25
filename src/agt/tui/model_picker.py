"""``/model``'s picker as pure rows, plus the daemon calls behind it (CMD-06).

The picker is drawn from :mod:`agt.tui.model_picker`'s rows and nothing else, so
its layout is testable without a terminal and provable at narrow widths. The
reference is ``claude-code-parity/docs/cc-parity/captures/tui/24-model-picker.txt``::

    Select model
    Your pick is the default for new sessions. For other models, use --model.

      1. Default (recommended) Use the default model (currently Opus 5.5) · $4/$20 per Mtok
    ...
    ❯ 6. gpt-6-luna ✓ Custom model

    ◉ xHigh effort ←/→ to adjust

    s to use this session only · Enter to save · Esc to cancel

Three rules hold here and are easy to lose in a rewrite:

* **Nothing is invented.** Provider, context window and prices are drawn only
  when the daemon reported them (:meth:`agt.sessions.model_service.ModelService.
  catalogue` knows them for the configured model and omits them for others,
  because an endpoint has no discovery API).
* **The current model is marked, not assumed.** ``✓`` marks whichever model the
  next request would use, which may be the session's own choice rather than the
  configured one.
* **The effort bar names the level that applies**, in the picker's own
  capitalisation (``xHigh``), because REND-23 asks for the applied level, not a
  label the wire ignores.

The daemon calls live here too (:func:`load_state`, :func:`apply_choice`) so the
screen is chrome only: every decision about *what* a choice means is in this
module or in the daemon, never in the widget.
"""

from __future__ import annotations

from rich.cells import cell_len
from rich.text import Text

from agt.plugins import registry
from agt.tui.formatters import compact_token_count
from agt.tui.parts import Section, part, report, say, sections
from agt.tui.theme import glyphs, key_arrows, style

__all__ = [
    "FOOTER",
    "PICKER_SUBTITLE",
    "PICKER_TITLE",
    "apply_choice",
    "catalogue_rows",
    "effort_bar",
    "effort_index",
    "load_state",
    "model_picker_rows",
    "switch_warning",
]

PICKER_TITLE = "Select model"
#: Claude Code's own sentence, kept verbatim: it is the instruction that makes
#: "Enter to save" mean "the default for new sessions".
PICKER_SUBTITLE = "Your pick is the default for new sessions. For other models, use --model."
#: The footer's key hints, in the reference's order.
FOOTER = "s to use this session only · Enter to save · Esc to cancel"

_INDENT = "  "


# ── formatting helpers ────────────────────────────────────────────────────────


def _money(value: float) -> str:
    """``4.0`` → ``4``; ``0.1`` → ``0.10`` — the reference's price style."""
    if float(value) == int(float(value)):
        return str(int(float(value)))
    return f"{float(value):.2f}"


def price_label(entry: dict) -> str:
    """``$4/$20 per Mtok`` when both prices are known, else ``""``."""
    try:
        inp = entry.get("input_price")
        out = entry.get("output_price")
    except AttributeError:  # pragma: no cover - entries are dicts
        return ""
    if inp is None or out is None:
        return ""
    return f"${_money(inp)}/${_money(out)} per Mtok"


def context_label(entry: dict) -> str:
    """``200k context`` when the window is known, else ``""``."""
    window = entry.get("context_window")
    if not window:
        return ""
    text = compact_token_count(int(window))
    # ``compact_token_count`` keeps a tenth where it has one; a context window
    # is always round in practice, and the reference writes ``200k``.
    if text.endswith(".0k") or text.endswith(".0M"):
        text = text[:-3] + text[-1]
    return f"{text} context"


def detail_of(entry: dict) -> list[str]:
    """The ``·``-joined facts about *entry* that the daemon actually knows."""
    details: list[str] = []
    for name, column in sections(COLUMNS):
        try:
            text = column.render(entry)
            if text is not None and not isinstance(text, str):
                raise TypeError(f"expected a string, got {type(text).__name__}")
        except Exception as exc:
            report(COLUMNS, name, exc)
            text = _OWN_COLUMNS[name].render(entry) if name in _OWN_COLUMNS else ""
        if text:
            details.append(text)
    return details


_OWN_COLUMNS: dict[str, Section] = {
    "provider": Section(0, lambda entry: str(entry.get("provider") or "")),
    "context": Section(10, context_label),
    "price": Section(20, price_label),
}
COLUMNS = registry(
    "tui.model.columns", _OWN_COLUMNS, "Fact in a row of the model picker → Section(order, fn(entry) -> str)."
)


def _fit(line: Text, width: int) -> Text:
    """Crop *line* to *width* cells, so a long row never wraps the layout.

    Cropping rather than ellipsising: the ascii glyph set has no ellipsis of its
    own, and Rich's ``…`` would leak a wide glyph into a theme that promises
    none.
    """
    if width > 0 and cell_len(line.plain) > width:
        line.truncate(width, overflow="crop")
    return line


@part("model.row", "row")
def _row(index: int, entry: dict, *, current: bool, chosen: bool, width: int) -> Text:
    """One model row: cursor, number, name, current mark, then the details."""
    g = glyphs()
    line = Text(no_wrap=True, overflow="crop")
    if chosen:
        line.append(f"{g.prompt} ", style=style("accent"))
    else:
        line.append(_INDENT, style=style("muted"))
    line.append(f"{index}. ", style=style("muted"))
    name = str(entry.get("name") or "")
    line.append(name, style=style("text") if chosen else style("muted"))
    if current:
        # The mark follows the name, the way the reference marks its own pick.
        line.append(f" {g.ok}", style=style("success"))
    for detail in detail_of(entry):
        line.append(f" {g.sep} ", style=style("subtle"))
        line.append(detail, style=style("subtle"))
    return _fit(line, width)


def catalogue_rows(
    state: dict, *, cursor: int = 0, width: int = 80
) -> list[Text]:
    """One row per model the daemon knows, the one a pick would use marked."""
    models = list(state.get("models") or [])
    current = str((state.get("current") or {}).get("model") or "")
    rows: list[Text] = []
    for index, entry in enumerate(models, start=1):
        rows.append(
            _row(
                index,
                entry,
                current=str(entry.get("name") or "") == current,
                chosen=(index - 1) == cursor,
                width=width,
            )
        )
    return rows


# ── the effort bar ────────────────────────────────────────────────────────────


def effort_index(levels: list[str], level: str) -> int | None:
    """Where *level* sits on the bar; ``None`` for ``auto`` or an unknown level.

    ``None`` is "no level armed", which the bar draws as ``Auto effort`` — the
    truthful reading when the session follows the endpoint's default. Pinning
    ``auto`` to the first slot would claim the session runs at ``low``.
    """
    try:
        return list(levels).index(level)
    except ValueError:
        return None


@part("model.effort", "row")
def effort_bar(
    state: dict, *, index: int | None = None, armed: bool = True, width: int = 80
) -> Text:
    """``◉ xHigh effort ←/→ to adjust`` — the level the next request will use.

    With no level *armed* the bar names the current one (``Auto`` when the
    session follows the endpoint default); an arrow key arms a level, and the
    bar then shows the one that would be applied.
    """
    from agt.sessions.model_service import EFFORT_AUTO, effort_display

    levels = list(state.get("levels") or [])
    current_effort = str((state.get("current") or {}).get("effort") or "")
    if index is None or not (0 <= index < len(levels)):
        level = EFFORT_AUTO if index is None and (not armed or not levels) else current_effort
        if level not in (*levels, EFFORT_AUTO):
            level = EFFORT_AUTO
    else:
        level = levels[index]
    arrows = key_arrows("←/→")
    line = Text(no_wrap=True, overflow="crop")
    line.append(_INDENT, style=style("muted"))
    line.append(glyphs().effort_mark, style=style("accent"))
    line.append(" ", style=style("text"))
    line.append(f"{effort_display(level)} effort", style=style("text"))
    line.append(f" {arrows} to adjust", style=style("subtle"))
    return _fit(line, width)


# ── the whole panel ──────────────────────────────────────────────────────────


@part("model.warning", "any")
def switch_warning(state: dict) -> str | None:
    """The cache-cost sentence, or ``None`` when there is no conversation yet.

    Sourced from the daemon's own rows (the session's visible items and the last
    usage record), because a warning about a cost the daemon cannot see is
    worse than no warning (ARCH-04).
    """
    conversation = state.get("conversation") or {}
    items = int(conversation.get("items") or 0)
    if items <= 0:
        return None
    tokens = int(conversation.get("input_tokens") or 0)
    if tokens > 0:
        return (
            "Switching means the full history gets re-read"
            f" (about {compact_token_count(tokens)} tokens next request)"
        )
    return "Switching means the full history gets re-read next request"


@part("model.rows")
def model_picker_rows(
    state: dict,
    *,
    cursor: int = 0,
    effort: int | None = None,
    width: int = 80,
    include_footer: bool = True,
) -> list[Text]:
    """The picker's rows top to bottom: title, hint, models, effort bar, footer."""
    g = glyphs()
    rows: list[Text] = []
    title = Text(no_wrap=True, overflow="crop")
    title.append(_INDENT, style=style("muted"))
    title.append(say(PICKER_TITLE, "dialog"), style=style("text", bold=True))
    rows.append(_fit(title, width))

    subtitle = Text(no_wrap=True, overflow="crop")
    subtitle.append(_INDENT, style=style("muted"))
    subtitle.append(say(PICKER_SUBTITLE, "dialog"), style=style("subtle"))
    rows.append(_fit(subtitle, width))

    warning = switch_warning(state)
    if warning:
        line = Text(no_wrap=True, overflow="crop")
        line.append(_INDENT, style=style("muted"))
        line.append(f"{g.warn} ", style=style("warning"))
        line.append(warning, style=style("warning"))
        rows.append(_fit(line, width))

    rows.append(Text(""))
    rows.extend(catalogue_rows(state, cursor=cursor, width=width))
    rows.append(Text(""))
    rows.append(effort_bar(state, index=effort, width=width))
    if include_footer:
        rows.append(Text(""))
        footer = Text(no_wrap=True, overflow="crop")
        footer.append(_INDENT, style=style("muted"))
        for position, hint in enumerate(say(FOOTER, "dialog").split(" · ")):
            if position:
                footer.append(f" {g.sep} ", style=style("subtle"))
            key, _, rest = hint.partition(" ")
            footer.append(key, style=style("accent"))
            if rest:
                footer.append(f" {rest}", style=style("muted"))
        rows.append(_fit(footer, width))
    return rows


# ── daemon calls ─────────────────────────────────────────────────────────────


async def load_state(client, session_id: str | None) -> dict:
    """``model.get`` — the catalogue, the current choice and the conversation size."""
    payload: dict = {}
    if session_id:
        payload["session_id"] = session_id
    return await client.request("model.get", payload)


async def apply_choice(
    client,
    session_id: str | None,
    *,
    model: str | None = None,
    effort: str | None = None,
    scope: str = "session",
) -> dict:
    """Ask the daemon to make *model* / *effort* current at *scope*.

    ``scope`` is ``session`` (this session only, the picker's ``s``) or ``user``
    (saved as the default for new sessions, the picker's Enter). The daemon
    validates both and returns the resolution it applied; an unknown model or
    effort raises with the daemon's structured error.
    """
    payload: dict = {"scope": scope}
    if session_id:
        payload["session_id"] = session_id
    if model is not None:
        payload["model"] = model
    if effort is not None:
        payload["effort"] = effort
    return await client.request("model.set", payload)
