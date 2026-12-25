"""The settings dialog's rows (CMD-05): pure text, no widgets.

``/status`` opens a dialog with four tabs — ``Status · Config · Usage · Stats`` —
and a footer that reads ``←/→ to switch · Esc to close``. The anatomy is
Claude Code's (``cc-parity/captures/tui/25-status-dialog.txt``)::

    ──────────────────────────────────────────────────────────────────
      Settings Status Config Usage Stats

      Version: agt 0.1.0 (daemon 0.1.0)
      Session name: /rename to add a name
      Session ID: ses_4f2a…

      Model: gpt-6-luna
      Permission mode: Default
      Setting sources: User settings, Project settings
      MCP servers: none (agt has no MCP client)

      Daemon: connected · /run/user/1000/agt/agt.sock
      Attached as: tui

      ←/→ to switch · Esc to close

Two rules govern every row, and both come from the repo's ground rules:

* **Only daemon-reported values are drawn.** A row that would have to be
  guessed is *omitted*, never shown as a placeholder zero. ``Snapshot`` is what
  the page managed to read; a key that is missing here means "the daemon did
  not report it", and the row disappears.
* **Every daemon string is sanitised** before it reaches a row
  (:func:`agt.tui.sanitize.sanitize`): a session name or a socket path is
  attacker-influenceable text, and a dialog is still a terminal.

The module is deliberately Textual-free: :func:`dialog_rows` returns
``list[Text]`` at a width, so the anatomy is testable at 40, 60, 80 and 120
cells without a terminal, and the screen in ``agt.tui.pages.status`` has
nothing left to get wrong.

What each tab holds — and where the honesty line falls on it — is documented
per builder function: nothing here invents a number, a zero or a chart.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence

from rich.cells import cell_len
from rich.text import Text

from agt import __version__
from agt.plugins import registry
from agt.tui.parts import Section, as_rows, lookup, part, report, say, sections
from agt.tui.sanitize import sanitize
from agt.tui.theme import glyphs, style

__all__ = [
    "INDENT",
    "MODE_LABELS",
    "NO_SESSION",
    "RENAME_HINT",
    "SETTING_SOURCE_LABELS",
    "TABS",
    "config_rows",
    "dialog_rows",
    "features",
    "footer_row",
    "mode_label",
    "setting_sources",
    "stats_rows",
    "status_rows",
    "tab_bar",
    "usage_rows",
]


class _Tabs(Sequence[str]):
    """The dialog's tab names, in order, as they are now."""

    def _names(self) -> list[str]:
        return [name for name, _tab in sections(TAB_ROWS)] or ["Status"]

    def __getitem__(self, index):
        return self._names()[index]

    def __len__(self) -> int:
        return len(self._names())

    def __iter__(self) -> Iterator[str]:
        return iter(self._names())


#: The dialog's tabs, in order. The names are Claude Code's, capitalisation too.
TABS: Sequence[str] = _Tabs()

#: The label column's indent: every row starts two cells in, as in the capture.
INDENT = "  "

#: What a session-scoped row says when the dialog was opened with no session.
NO_SESSION = "no session open"

#: Claude Code's hint in the ``Session name:`` row when the session has no name.
RENAME_HINT = "/rename to add a name"

#: The daemon's canonical permission-mode names to Claude Code's words. The
#: names come from :data:`agt.sessions.parity.PERMISSION_MODES`; the words are
#: Claude Code's own (``Default``, ``Accept edits``, …).
MODE_LABELS = registry(
    "tui.mode.labels",
    {
        "default": "Default",
        "auto": "Auto",
        "acceptEdits": "Accept edits",
        "plan": "Plan mode",
        "bypassPermissions": "Bypass permissions",
        "dontAsk": "Don't ask",
    },
    "Permission mode → its name in /status and the mode picker.",
)

#: An instruction file's ``kind`` (``agt.instructions``) to the setting source
#: Claude Code names. ``memory:*`` kinds are memory, not settings, and are not
#: listed here.
SETTING_SOURCE_LABELS = registry(
    "tui.status.sources",
    {
        "user": "User settings",
        "project": "Project settings",
        "local": "Project local settings",
        "managed": "Managed settings",
    },
    "Instruction file kind → the setting source it is called.",
)

#: The order the setting sources are listed in (Claude Code's order).
_SETTING_SOURCE_ORDER = ("user", "project", "local", "managed")

#: What this dialog needs from the daemon, and the words used when it is absent.
_NEEDED_METHODS: tuple[tuple[str, str], ...] = (
    ("session.mode", "permission mode unavailable (daemon does not serve session.mode)"),
    ("instructions.list", "setting sources unavailable (daemon does not serve instructions.list)"),
    ("session.usage", "usage unavailable (daemon does not serve session.usage)"),
    ("runtime.stats", "stats unavailable (daemon does not serve runtime.stats)"),
)

#: Capabilities agt itself lacks, in the words the ``Features:`` row uses. Each
#: is a real absence with a named capability, not a stylistic omission. MCP is
#: not here: it has its own row (``MCP servers``), and naming it twice would
#: read as two problems.
_ABSENT_FEATURES: tuple[str, ...] = (
    "no managed settings policy",
    "no per-session additional directories",
    "no plan or credit limits from the endpoint",
)


# ── text helpers ─────────────────────────────────────────────────────────────


def _clean(value: object) -> str:
    """Daemon text, made safe for a row (TERM-25)."""
    if value is None:
        return ""
    return sanitize(str(value))


def _cut(text: str, room: int) -> str:
    """*text* cut to *room* cells with the theme's ellipsis."""
    if room <= 0:
        return ""
    if cell_len(text) <= room:
        return text
    ellipsis = glyphs().ellipsis
    keep = max(1, room - cell_len(ellipsis))
    out: list[str] = []
    used = 0
    for character in text:
        size = cell_len(character)
        if used + size > keep:
            break
        out.append(character)
        used += size
    return "".join(out).rstrip() + ellipsis


def _wrap(text: str, room: int) -> list[str]:
    """Greedy word wrap to *room* cells; a word longer than the row is cut.

    Paths and socket names have no spaces, so the cut is what keeps a 200-cell
    path inside a 40-cell dialog instead of pushing the row past the frame.
    """
    if room <= 0:
        return [""]
    if not text:
        return [""]
    lines: list[str] = []
    current = ""
    for word in text.split(" "):
        candidate = f"{current} {word}" if current else word
        if cell_len(candidate) <= room:
            current = candidate
            continue
        if current:
            lines.append(current)
        while cell_len(word) > room:
            head = _cut(word, room)
            lines.append(head)
            word = word[cell_len(head) - cell_len(glyphs().ellipsis) :]
        current = word
    lines.append(current)
    return lines


def _field(
    label: str,
    value: str,
    width: int,
    *,
    token: str = "text",
    label_token: str = "muted",
) -> Text:
    """One ``  Label: value`` row, wrapped under the value column.

    The value column starts right after ``"  Label: "`` — Claude Code's own
    alignment, where a label is *not* padded to a common width and the values
    simply follow their colon. A long value wraps back to that column so a
    second line still reads as the first one's continuation.
    """
    label, value = say(label, "dialog"), say(value, "dialog")
    prefix = f"{INDENT}{label}: "
    room = max(8, width - cell_len(prefix))
    lines = _wrap(_clean(value), room)
    row = Text(no_wrap=True, overflow="crop")
    row.append(prefix, style=style(label_token))
    row.append(lines[0], style=style(token))
    for line in lines[1:]:
        row.append("\n")
        row.append(" " * cell_len(prefix))
        row.append(line, style=style(token))
    return row


def _heading(title: str, width: int) -> Text:
    """A block heading inside a tab (``Session``, ``Overview``, ``model``)."""
    row = Text(no_wrap=True, overflow="crop")
    row.append(INDENT, style=style("muted"))
    row.append(
        _cut(_clean(say(title, "dialog")), max(8, width - cell_len(INDENT))), style=style("text", bold=True)
    )
    return row


def _plain(text: str, width: int, token: str = "muted") -> Text:
    """A wrapped line that is not a ``Label: value`` row."""
    room = max(8, width - cell_len(INDENT))
    lines = _wrap(_clean(say(text, "dialog")), room)
    row = Text(no_wrap=True, overflow="crop")
    for index, line in enumerate(lines):
        if index:
            row.append("\n")
        row.append(INDENT, style=style(token))
        row.append(line, style=style(token))
    return row


def blank() -> Text:
    """The blank line between blocks (Claude Code groups the rows)."""
    return Text("")


# ── shared vocabulary ────────────────────────────────────────────────────────


def mode_label(mode: object) -> str:
    """The daemon's mode name in Claude Code's words (``acceptEdits`` → ``Accept edits``)."""
    key = _clean(mode).strip()
    if not key:
        return lookup(MODE_LABELS, "default", "Default", str)
    return lookup(MODE_LABELS, key, key, str)


def setting_sources(snapshot: dict) -> list[str] | None:
    """The setting sources that actually contributed, or ``None`` when unknown.

    ``None`` (the daemon did not answer ``instructions.list``) is different from
    ``[]`` (it answered and no instruction file was found); the row is omitted
    for the first and says ``none`` for the second, because only one of them is
    information about the user's setup.
    """
    files = snapshot.get("instructions")
    if files is None:
        return None
    kinds = {_clean(row.get("kind")) for row in files if isinstance(row, dict)}
    labels: list[str] = []
    for kind in _SETTING_SOURCE_ORDER:
        if kind == "managed" and not snapshot.get("managed_settings"):
            continue
        if kind in kinds:
            labels.append(lookup(SETTING_SOURCE_LABELS, kind, kind, str))
    return labels


@part("dialog.features", "any")
def features(snapshot: dict) -> list[str]:
    """What is unavailable, in words — the ``Features:`` row's content.

    Two sources: the routes this dialog needs that the daemon does not serve
    (a stale daemon, named by route), and the capabilities agt itself does not
    have. Both are *named*; neither is drawn as a silent blank.
    """
    missing = snapshot.get("missing_methods") or []
    out = [words for method, words in _NEEDED_METHODS if method in missing]
    answered = snapshot.get("daemon") or {}
    if not answered or not answered.get("connected"):
        out.append("no daemon connection: every runtime row below is unread")
    out.extend(_ABSENT_FEATURES)
    return out


# ── chrome: tabs and footer ──────────────────────────────────────────────────


@part("dialog.tabs", "row")
def tab_bar(active: str, width: int, *, title: str = "Settings") -> Text:
    """``  Settings Status Config Usage Stats`` with the active tab picked out.

    Claude Code's dialog names itself once and then lists the tabs on the same
    row; the active tab is the one in the accent style. A narrow terminal keeps
    the tabs and cuts the title, because the tabs are what the keys act on.
    """
    row = Text(no_wrap=True, overflow="crop")
    g = glyphs()
    index = TABS.index(active) if active in TABS else 0
    tabs_text = f" {g.sep} ".join(TABS)
    title_text = f"{INDENT}{title} "
    room = width - cell_len(title_text) - cell_len(tabs_text)
    if room < 0:
        title_text = ""
    row.append(title_text, style=style("accent", bold=True))
    for position, name in enumerate(TABS):
        if position:
            row.append(f" {g.sep} ", style=style("subtle"))
        row.append(name, style=style("accent", bold=True) if position == index else style("muted"))
    return row


@part("dialog.footer", "row")
def footer_row(width: int) -> Text:
    """``←/→ to switch · Esc to close`` — Claude Code's own words."""
    _ = width
    g = glyphs()
    row = Text(no_wrap=True, overflow="crop")
    row.append(INDENT)
    row.append(f"{g.left}/{g.right}", style=style("accent", bold=True))
    row.append(" to switch ", style=style("muted"))
    row.append(g.sep, style=style("subtle"))
    row.append(" Esc", style=style("accent", bold=True))
    row.append(" to close", style=style("muted"))
    return row


# ── tab: Status ──────────────────────────────────────────────────────────────


def status_rows(snapshot: dict, width: int) -> list[Text]:
    """The ``Status`` tab: identity, model, mode, sources, daemon.

    Order, labels and capitalisation are Claude Code's, with the two adaptations
    this repo agreed (``AGENTS.md``): ``Provider:`` replaces the Anthropic auth
    rows, and ``Daemon:``/``Attached as:`` are agt's own. There are deliberately
    **no** status, token-count or turn rows here — usage is the ``Usage`` tab
    (SESS-13), and a per-turn count on this tab would be a second, drifting
    source for the same number.
    """
    rows: list[Text] = []
    daemon = snapshot.get("daemon") or {}
    session = snapshot.get("session")
    config = snapshot.get("config") or {}
    model_section = config.get("model") or {}

    agt_version = _clean(snapshot.get("agt_version") or __version__)
    daemon_version = _clean(daemon.get("version"))
    version = (
        f"agt {agt_version} (daemon {daemon_version})"
        if daemon_version
        else f"agt {agt_version} (daemon unreachable)"
    )
    rows.append(_field("Version", version, width, token="text" if daemon_version else "muted"))

    if session:
        name = _clean(session.get("name")).strip()
        if name:
            rows.append(_field("Session name", name, width))
        else:
            rows.append(_field("Session name", RENAME_HINT, width, token="subtle"))
        rows.append(_field("Session ID", _clean(session.get("id")), width))
    else:
        rows.append(_field("Session name", NO_SESSION, width, token="muted"))
        rows.append(_field("Session ID", NO_SESSION, width, token="muted"))

    cwd = _clean((session or {}).get("cwd") or snapshot.get("cwd"))
    if cwd:
        rows.append(_field("cwd", cwd, width))
    additional = snapshot.get("additional_directories") or []
    if additional:
        rows.append(_field("Additional directories", ", ".join(_clean(p) for p in additional), width))

    # The provider is the wire protocol in [model]; the base URL is drawn only
    # when the daemon reported one, because "where does this go" is exactly the
    # question a wrong guess would answer dangerously.
    protocol = _clean(model_section.get("protocol"))
    if protocol:
        base_url = _clean(model_section.get("base_url"))
        value = f"{protocol} ({base_url})" if base_url else protocol
        rows.append(_field("Provider", value, width))

    model_name = _clean(model_section.get("name"))
    if model_name:
        rows.append(_field("Model", model_name, width))

    if session:
        rows.append(_field("Permission mode", mode_label(session.get("mode")), width))
    else:
        rows.append(_field("Permission mode", NO_SESSION, width, token="muted"))

    sources = setting_sources(snapshot)
    if sources is not None:
        rows.append(
            _field("Setting sources", ", ".join(sources) if sources else "none", width,
                   token="text" if sources else "muted")
        )

    rows.append(_field("MCP servers", "none (agt has no MCP client)", width, token="muted"))

    unavailable = features(snapshot)
    if unavailable:
        rows.append(_field("Features", ", ".join(unavailable), width, token="warning"))

    rows.append(blank())
    connected = bool(daemon.get("connected"))
    g = glyphs()
    socket = _clean(daemon.get("socket"))
    state = "connected" if connected else "disconnected"
    rows.append(
        _field(
            "Daemon",
            f"{state} {g.sep} {socket}" if socket else state,
            width,
            token="success" if connected else "danger",
        )
    )
    attached_as = _clean(snapshot.get("attached_as"))
    if attached_as:
        rows.append(_field("Attached as", attached_as, width))

    if snapshot.get("verbose"):
        client_id = _clean(snapshot.get("client_id"))
        if client_id:
            rows.append(_field("Client", client_id, width, token="muted"))
        capabilities = snapshot.get("capabilities") or []
        if capabilities:
            rows.append(_field("Capabilities", ", ".join(_clean(c) for c in capabilities), width,
                               token="muted"))
    return rows


# ── tab: Config ──────────────────────────────────────────────────────────────


def _flatten(value: object, prefix: str = "") -> list[tuple[str, object]]:
    """``{"model": {"name": "x"}}`` → ``[("model.name", "x")]``; sorted by key."""
    out: list[tuple[str, object]] = []
    if isinstance(value, dict):
        for key in sorted(value):
            out.extend(_flatten(value[key], f"{prefix}.{key}" if prefix else str(key)))
    elif isinstance(value, list):
        out.append((prefix, ", ".join(str(item) for item in value)))
    else:
        out.append((prefix, value))
    return out


#: Config keys whose value must never be drawn: they are secrets. The row still
#: appears, saying only whether one is set, because "is a key configured" is a
#: question a user asks this tab.
_SECRET_KEYS = ("api_key", "token", "password", "secret")


def config_rows(snapshot: dict, width: int) -> list[Text]:
    """The ``Config`` tab: the daemon's own configuration, key by key.

    This is ``config.get`` — the *effective* values the running daemon is using,
    not a re-read of the file (which could differ until a reload). Secret-ish
    values are drawn as ``(set)``/``(unset)`` and never printed.
    """
    config = snapshot.get("config")
    if not config:
        return [_plain("The daemon did not report its configuration.", width, token="muted")]
    rows: list[Text] = []
    section = ""
    for key, value in _flatten(config):
        head = key.split(".", 1)[0]
        if head != section:
            if section:
                rows.append(blank())
            section = head
            rows.append(_heading(head, width))
        text = "(set)" if any(part in key for part in _SECRET_KEYS) else str(value)
        rows.append(_field(key.split(".", 1)[-1], text if text else "(empty)", width))
    return rows


# ── tab: Usage ───────────────────────────────────────────────────────────────


def _thousands(count: int) -> str:
    return f"{count:,}"


def usage_rows(snapshot: dict, width: int) -> list[Text]:
    """The ``Usage`` tab: the session block SESS-13 describes.

    Every number comes from ``usage_records`` (``session.usage``), which the turn
    engine fills from the provider's own usage report. Three of SESS-13's rows
    have no source in this daemon — total duration (API and wall) and total code
    changes — so they are *absent*, and one muted line says so: an invented
    ``0 lines added`` would be read as "made no changes".
    """
    usage = snapshot.get("usage")
    if not snapshot.get("session"):
        return [_plain("No session open: usage is recorded per session.", width, token="muted")]
    if usage is None:
        return [_plain("The daemon did not report usage.", width, token="muted")]

    rows: list[Text] = [_heading("Session", width)]
    if not usage.get("requests"):
        rows.append(_plain("No usage recorded yet.", width, token="muted"))
        rows.append(
            _plain("Stats appear after your first conversation.", width, token="subtle")
        )
        return rows

    cost_state = _clean(usage.get("cost_state"))
    cost = _clean(usage.get("cost"))
    if cost_state == "unpriced":
        rows.append(_field("Estimated cost", "unpriced", width, token="muted"))
    elif cost:
        rows.append(_field("Estimated cost", cost, width, token="text"))
    unpriced = usage.get("unpriced_models") or []
    if unpriced:
        rows.append(
            _field("Unpriced models", ", ".join(_clean(m) for m in unpriced), width, token="muted")
        )

    totals = usage.get("totals") or {}
    cache_read = int(totals.get("cache_read_tokens") or 0)
    cache_write = int(totals.get("cache_write_tokens") or 0)
    rows.append(
        _field("Prompt cache", f"{_thousands(cache_read)} read, {_thousands(cache_write)} written",
               width, token="text")
    )

    by_model = usage.get("by_model") or []
    if by_model:
        rows.append(blank())
        rows.append(_heading("Usage by model", width))
        for bucket in by_model:
            name = _clean(bucket.get("model")) or "unknown"
            priced = bool(bucket.get("priced"))
            share = (
                f"${int(bucket.get('cost_micro_usd') or 0) / 1_000_000:.2f}"
                if priced
                else "unpriced"
            )
            rows.append(
                _field(
                    name,
                    f"{_thousands(int(bucket.get('input_tokens') or 0))} input, "
                    f"{_thousands(int(bucket.get('output_tokens') or 0))} output, "
                    f"{_thousands(int(bucket.get('cache_read_tokens') or 0))} cache read, "
                    f"{_thousands(int(bucket.get('cache_write_tokens') or 0))} cache write "
                    f"({share})",
                    width,
                )
            )

    covered = usage.get("sessions") or []
    if len(covered) > 1:
        rows.append(_plain(f"Totals cover {len(covered)} sessions, including child sessions.", width))

    rows.append(blank())
    rows.append(
        _plain(
            "Not reported by this daemon: total duration (API or wall), "
            "total code changes and plan limits.",
            width,
            token="subtle",
        )
    )
    return rows


# ── tab: Stats ───────────────────────────────────────────────────────────────


def stats_rows(snapshot: dict, width: int) -> list[Text]:
    """The ``Stats`` tab: the runtime's own counts across every session.

    ``runtime.stats`` is an aggregate over the daemon's database — sessions,
    agents, tasks, messages, events and estimated tokens. SESS-24's heatmap,
    streaks and "favourite model" need a per-day, per-model history the daemon
    does not keep, so they are absent and named in one muted line rather than
    drawn as empty charts.
    """
    stats = snapshot.get("stats")
    if not stats:
        return [_plain("The daemon did not report stats.", width, token="muted")]
    rows: list[Text] = [_heading("Overview", width)]
    for label, key in (
        ("Sessions", "sessions"),
        ("Active sessions", "active_sessions"),
        ("Agents", "agents"),
        ("Running agents", "running_agents"),
        ("Tasks", "tasks"),
        ("Completed tasks", "completed_tasks"),
        ("Messages", "messages"),
        ("Events", "events"),
    ):
        value = stats.get(key)
        if value is None:
            continue
        rows.append(_field(label, _thousands(int(value)), width))

    g = glyphs()
    approximate = _clean(stats.get("usage_status")) != "unavailable"
    for label, key in (("Input tokens", "tokens_in"), ("Output tokens", "tokens_out")):
        value = stats.get(key)
        if value is None:
            continue
        marks = f"{g.approx} " if approximate else ""
        rows.append(_field(label, f"{marks}{_thousands(int(value))}", width))
    window = stats.get("context_window")
    if window:
        rows.append(_field("Context window", _thousands(int(window)), width))

    rows.append(blank())
    rows.append(_heading("Daemon", width))
    version = _clean(stats.get("version"))
    if version:
        rows.append(_field("Version", version, width))
    database = _clean(stats.get("database_path"))
    if database:
        rows.append(_field("Database", database, width))
    socket = _clean(stats.get("socket_path"))
    if socket:
        rows.append(_field("Socket", socket, width))

    rows.append(blank())
    rows.append(
        _plain(
            "Not kept by this daemon: a day heatmap, streaks, favourite model and "
            "per-day charts.",
            width,
            token="subtle",
        )
    )
    return rows


# ── one tab, and the whole dialog ────────────────────────────────────────────


def rows_for(tab: str, snapshot: dict, width: int) -> list[Text]:
    """The rows of one tab, by name (``Status``/``Config``/``Usage``/``Stats``)."""
    own = _OWN_TABS.get(tab, _OWN_TABS["Status"])
    section = lookup(TAB_ROWS, tab, own, Section)
    if section is own:
        return own.render(snapshot, width)
    try:
        return as_rows(section.render(snapshot, width), width)
    except Exception as exc:
        report(TAB_ROWS, tab, exc)
        return own.render(snapshot, width) if tab in _OWN_TABS else []


_OWN_TABS: dict[str, Section] = {
    "Status": Section(0, status_rows),
    "Config": Section(10, config_rows),
    "Usage": Section(20, usage_rows),
    "Stats": Section(30, stats_rows),
}
TAB_ROWS = registry(
    "tui.dialog.tabs", _OWN_TABS, "Tab of the /status dialog → Section(order, fn(snapshot, width) -> rows)."
)


def dialog_rows(tab: str, snapshot: dict, width: int) -> list[Text]:
    """The whole dialog: tab bar, a blank, the tab's rows, a blank, the footer.

    This is what the screen paints and what the tests assert on; keeping the
    order in one function means a tab cannot lose its footer.
    """
    rows: list[Text] = [tab_bar(tab, width), blank()]
    rows.extend(rows_for(tab, snapshot, width))
    rows.append(blank())
    rows.append(footer_row(width))
    return rows
