"""Settings page: the editable settings list, and the runtime facts behind it.

Claude Code's ``/config`` is a searchable list of settings with their current
value on the right, a status tab row above it and a footer that teaches the
keys (``config-settings-general.txt``, captured from Claude Code v2.1.337 on
2026-12-07)::

    ▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔▔
      Settings  Status   Config   Usage   Stats

      ⌕ Search settings…

      ❯ Auto-compact                                on
        Auto-compact window                         auto ›
        Idle compaction                             on
        …
        ↓ 12 more

      ↓ to navigate · ↑ to switch tabs · Esc to go back

The rows are the settings the daemon actually owns. A ``config.toml`` row is
edited in the file through the daemon's ``config.set`` route, which validates
the value against the section's own model and then edits the file's text
(:func:`agt.config.writer.write_table_setting`), so unknown keys and comments
survive; a runtime path is shown read-only, labelled with the reason it cannot
move under a live daemon.

Editing applies at once — the daemon re-reads the key and the chrome that draws
it is updated in the same breath — because a settings screen whose change
appears only after a restart is a settings screen the user stops trusting.

The runtime facts (mode, endpoint, model, connection, version, socket, paths)
stay on the page below the list: they are what a bug report needs, and Claude
Code's ``/status`` tab is the same information in the same place.
"""

from __future__ import annotations

import inspect
from pathlib import Path
from typing import Any, ClassVar

from rich.text import Text
from textual.containers import VerticalScroll
from textual.widgets import Static

from agt import __version__
from agt.plugins import points, registry
from agt.tui.formatters import middle_truncate, short_model
from agt.tui.pages.base import PageBase, rule
from agt.tui.theme import glyphs, style
from agt.tui.widgets import fit, kv_rows

__all__ = ["SETTINGS", "SettingsPage"]

#: The composer's mode name, lower-cased, to the token its value is drawn in.
_MODE_TOKENS = {"safe": "success", "plan": "info", "yolo": "danger"}

#: The page's fact sections, in order; each gets a heading and a rows pane.
_SECTIONS = ("runtime", "preferences", "paths")

#: One setting Claude Code's ``/config`` lists: the ``config.toml`` key, the
#: label the row shows, the storage location it comes from, and — for an enum —
#: the values it cycles through (so ``Enter`` can rotate it without a dialog).
#: Every entry is a key that exists in :class:`agt.config.models.AgtConfig`:
#: a row whose key the daemon does not know would be a switch that does nothing.
SETTINGS: tuple[dict[str, Any], ...] = (
    {
        "key": "ui.show_turn_duration",
        "label": "Show turn duration",
        "source": "config",
    },
    {
        "key": "ui.syntax_highlighting",
        "label": "Syntax highlighting",
        "source": "config",
    },
    {
        "key": "ui.prompt_suggestions",
        "label": "Prompt suggestions",
        "source": "config",
    },
    {
        "key": "ui.progress",
        "label": "Terminal progress bar",
        "source": "config",
    },
    {
        "key": "ui.show_timestamps",
        "label": "Show timestamps",
        "source": "config",
    },
    {
        "key": "ui.tool_output_verbosity",
        "label": "Verbose output",
        "source": "config",
        "values": ("compact", "verbose"),
    },
    {
        "key": "ui.theme",
        "label": "Theme",
        "source": "config",
        "values": ("dark", "light", "high-contrast", "ansi", "no-color"),
    },
    {
        "key": "ui.motion",
        "label": "Reduce motion",
        "source": "config",
        "values": ("off", "reduced", "full"),
    },
    {
        "key": "ui.glyphs",
        "label": "Glyph set",
        "source": "config",
        "values": ("auto", "unicode", "ascii"),
    },
    {
        "key": "ui.scroll_speed",
        "label": "Scroll speed",
        "source": "config",
    },
    {
        "key": "ui.scroll_acceleration",
        "label": "Scroll acceleration",
        "source": "config",
    },
    {
        "key": "notifications.agent_completed",
        "label": "Notify when an agent completes",
        "source": "config",
    },
    {
        "key": "notifications.agent_failed",
        "label": "Notify when an agent fails",
        "source": "config",
    },
    {
        "key": "notifications.permission_requested",
        "label": "Notify when permission is needed",
        "source": "config",
    },
    {
        "key": "model.name",
        "label": "Model",
        "source": "config",
    },
    {
        "key": "model.effort",
        "label": "Effort level",
        "source": "config",
        "values": ("", "low", "medium", "high", "max"),
    },
    {
        "key": "model.autocompact_threshold",
        "label": "Auto-compact window",
        "source": "config",
    },
    {
        "key": "runtime.socket_path",
        "label": "Socket path",
        "source": "read-only",
    },
    {
        "key": "runtime.database_path",
        "label": "Database path",
        "source": "read-only",
    },
)


#: The list the page draws, by key. A plugin's row may carry ``get(app)`` and
#: ``set(app, value)`` for a value that is its own and not in ``config.toml``.
ROWS = registry(
    "tui.settings", {spec["key"]: spec for spec in SETTINGS}, "The /config list: key -> row (label, source, values, …)."
)


def _tint(rows: list[tuple[str, str, str]], width: int) -> Text:
    """``kv_rows`` with each value drawn in its own theme token.

    The rows come from :func:`agt.tui.widgets.kv_rows` so the alignment matches
    every other page; the value cell of each row is then re-styled, which keeps
    a mode or a connection state readable at a glance.
    """
    line = kv_rows([(label, value) for label, value, _ in rows], width)
    plain = line.plain
    cursor = 0
    for _label, value, token in rows:
        if not value:
            continue
        start = plain.find(value, cursor)
        if start < 0:
            continue
        line.stylize(style(token), start, start + len(value))
        cursor = start + len(value)
    return line


def _nested(config: dict[str, Any], dotted: str) -> Any:
    """``"ui.theme"`` → ``config["ui"]["theme"]``; ``None`` when absent."""
    node: Any = config
    for part in dotted.split("."):
        if not isinstance(node, dict):
            return None
        node = node.get(part)
    return node


def _storage_label(source: str) -> str:
    """Where a row's value lives, in the words the settings file uses."""
    return {"config": "config.toml", "read-only": "read-only"}.get(source, source)


class SettingsPage(PageBase):
    """The editable settings list, then the runtime facts a bug report needs."""

    page_name = "settings"

    BINDINGS: ClassVar[list] = [
        ("t", "toggle_theme", "Toggle theme"),
        ("r", "refresh", "Refresh"),
        ("b,escape", "go_back", "Back"),
        ("up", "move(-1)", "Up"),
        ("down", "move(1)", "Down"),
        ("k", "move(-1)", "Up"),
        ("j", "move(1)", "Down"),
        ("enter", "activate", "Toggle"),
        ("space", "activate", "Toggle"),
        ("/", "search", "Search"),
        ("backspace", "search_delete", "Delete filter"),
        ("ctrl+t", "toggle_tab", "Next tab"),
    ]

    DEFAULT_CSS = """
    SettingsPage { background: ansi_default; }
    SettingsPage #settings-body { height: 1fr; background: ansi_default; }
    SettingsPage .section { height: 1; color: $text-muted; background: ansi_default; }
    SettingsPage .rows {
        height: auto;
        padding: 0 1;
        background: ansi_default;
    }
    SettingsPage #settings-list { height: auto; padding: 0 1; background: ansi_default; }
    SettingsPage #settings-tabs { height: 1; padding: 0 1; background: ansi_default; }
    SettingsPage #settings-search { height: 1; padding: 0 1; background: ansi_default; }
    SettingsPage #settings-hint { height: 1; padding: 0 1; background: ansi_default; }
    """

    #: Claude Code's settings tabs, in its order (``Settings Status Config Usage
    #: Stats``). The list is the first tab; the others are the fact sections.
    TABS: ClassVar[tuple[str, ...]] = ("Settings", "Status", "Config", "Usage", "Stats")

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self._config: dict[str, Any] = {}
        self._runtime_rows: list[tuple[str, str, str]] = []
        self._preference_rows: list[tuple[str, str, str]] = []
        self._path_rows: list[tuple[str, str, str]] = []
        #: Which tab is showing (index into :data:`TABS`); the editable list is 0.
        self._tab = 0
        #: The row under the cursor, in the filtered list.
        self._cursor = 0
        #: The incremental search text (``/`` starts it, Backspace deletes).
        self._filter = ""
        #: Whether the next printable key goes to the filter rather than a binding.
        self._searching = False


    # ── chrome ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with VerticalScroll(id="settings-body"):
            # Claude Code's tab row, its search line, then the list itself.
            yield Static("", id="settings-tabs")
            yield Static("", id="settings-search")
            yield Static(Text(""), id="settings-list", markup=False)
            for section in _SECTIONS:
                yield Static("", id=f"settings-heading-{section}", classes="section")
                yield Static(Text(""), id=f"settings-{section}", classes="rows", markup=False)
            yield Static("", id="settings-hint")
        yield from self.compose_dock()

    async def on_mount(self) -> None:
        self._redraw_hint()
        await self.refresh_data()

    def _width(self) -> int:
        try:
            return self.query_one("#settings-body", VerticalScroll).size.width or self.size.width
        except Exception:
            return 80

    def on_resize(self) -> None:
        super().on_resize()
        width = self._width()
        for section in _SECTIONS:
            self._set_heading(f"settings-heading-{section}", section, width)
        self._paint_sections(width)
        self._paint_list(width)

    def _set_heading(self, widget_id: str, title: str, width: int) -> None:
        try:
            self.query_one(f"#{widget_id}", Static).update(rule(title, width=width))
        except Exception:
            pass

    def _set(self, widget_id: str, body: Text) -> None:
        try:
            self.query_one(widget_id, Static).update(body)
        except Exception:
            pass

    def _redraw_hint(self) -> None:
        """Claude Code's footer: ``↓ to navigate · enter to toggle · esc to go back``."""
        g = glyphs()
        line = Text(" ")
        pairs = (
            ("↓", "to navigate"),
            ("enter", "to toggle"),
            ("/", "to search"),
            ("ctrl+t", "to switch tabs"),
            ("esc", "to go back"),
        )
        for index, (key, label) in enumerate(pairs):
            if index:
                line.append(g.sep, style=style("subtle"))
            line.append(f" {key}", style=style("accent", bold=True))
            line.append(f" {label} ", style=style("muted"))
        self._set("#settings-hint", line)

    # ── the settings list (Claude Code's Settings tab) ───────────────────────

    def rows(self) -> list[dict[str, Any]]:
        """The settings rows the filter lets through, with their current values."""
        wanted = self._filter.strip().lower()
        rows: list[dict[str, Any]] = []
        for key, entry in ROWS.items():
            spec: dict[str, Any] = {"key": key, "label": key, "source": "plugin" if "get" in entry else "config", **entry}
            try:
                value = spec["get"](self.agt_app) if "get" in spec else _nested(self._config, spec["key"])
            except Exception as exc:
                points.report(ROWS.owners(key)[-1], f"tui.settings {key}", exc)
                continue
            shown = self._value_text(spec, value)
            if wanted and wanted not in str(spec["label"]).lower() and wanted not in shown.lower():
                continue
            rows.append({**spec, "value": value, "shown": shown})
        return rows

    @staticmethod
    def _value_text(spec: dict[str, Any], value: Any) -> str:
        """How a row's value is drawn: ``on``/``off``, the enum's name, or text."""
        if isinstance(value, bool):
            return "on" if value else "off"
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f"{value:g}"
        if value is None or value == "":
            return "(unset)" if spec.get("values") else ""
        return str(value)

    def _clamped_cursor(self, count: int) -> int:
        if count <= 0:
            return 0
        return max(0, min(self._cursor, count - 1))

    def _paint_list(self, width: int) -> None:
        """Draw the tab row, the search line and the visible settings rows."""
        self._paint_tabs()
        g = glyphs()
        search = Text("  ")
        if self._filter or self._searching:
            search.append(f"{g.search} ", style=style("accent"))
            search.append(self._filter or "", style=style("text"))
            if self._searching:
                search.append(g.cursor, style=style("accent"))
        else:
            search.append(f"{g.search} Search settings…", style=style("subtle"))
        self._set("#settings-search", search)

        rows = self.rows()
        cursor = self._clamped_cursor(len(rows))
        line = Text()
        # A blank line between the search box and the rows, as Claude Code has,
        # then "↓ N more" for the remainder instead of silently truncating.
        line.append("\n")
        room = max(3, self.size.height - 12)
        start = max(0, min(cursor - room + 1, max(0, len(rows) - room)))
        visible = rows[start: start + room]
        label_width = max((len(str(row["label"])) for row in rows), default=12) + 2
        label_width = min(max(20, label_width), max(24, width - 16))
        for offset, row in enumerate(visible):
            index = start + offset
            selected = index == cursor
            line.append(" ❯ " if selected else "   ", style=style("accent" if selected else "subtle"))
            line.append(fit(str(row["label"]), label_width), style=style("text" if selected else "muted"))
            value = Text(str(row["shown"]))
            if row["source"] == "read-only":
                value.stylize(style("subtle"))
            elif selected:
                value.stylize(style("accent", bold=True))
            else:
                value.stylize(style("text"))
            line.append_text(value)
            if row.get("values") and row["source"] == "config":
                line.append(f" {g.chevron}", style=style("subtle"))
            elif row["source"] == "read-only":
                line.append(f"  {_storage_label(row['source'])}", style=style("subtle"))
            line.append("\n")
        if len(rows) > room:
            line.append(f"   {g.down} {len(rows) - room} more", style=style("subtle"))
            line.append("\n")
        if not rows:
            line.append(f'  No settings match "{self._filter}"', style=style("subtle"))
        self._set("#settings-list", line)

    def _paint_tabs(self) -> None:
        """Claude Code's tab row: the active tab in the accent, the rest muted."""
        line = Text("  ")
        for index, name in enumerate(self.TABS):
            if index:
                line.append("  ")
            active = index == self._tab
            line.append(name, style=style("accent", bold=True) if active else style("muted"))
        self._set("#settings-tabs", line)

    # ── interaction ──────────────────────────────────────────────────────────

    def action_move(self, delta: int) -> None:
        """Move the row cursor; the list scrolls to keep it visible."""
        count = len(self.rows())
        if count == 0:
            return
        self._cursor = max(0, min(self._cursor + delta, count - 1))
        self._paint_list(self._width())

    def action_search(self) -> None:
        """``/`` starts an incremental filter; Esc clears it before going back."""
        self._searching = True
        self._paint_list(self._width())

    def action_search_delete(self) -> None:
        if self._filter:
            self._filter = self._filter[:-1]
            self._cursor = 0
            self._paint_list(self._width())

    def action_tab_next(self, delta: int) -> None:
        self._tab = (self._tab + delta) % len(self.TABS)
        self._paint_tabs()

    def action_toggle_tab(self) -> None:
        self.action_tab_next(1)

    def on_key(self, event) -> None:
        """While searching, a printable key is filter text, not a binding."""
        if not self._searching:
            return
        if event.key == "escape":
            # The first Esc leaves the search box; the next one goes back a page.
            self._searching = False
            self._filter = ""
            self._cursor = 0
            self._paint_list(self._width())
            event.stop()
            event.prevent_default()
            return
        if event.is_printable and event.character:
            self._filter += event.character
            self._cursor = 0
            self._paint_list(self._width())
            event.stop()
            event.prevent_default()

    async def action_activate(self) -> None:
        """Toggle a boolean, or cycle an enum to its next value, and save it.

        Only ``config.toml`` rows are writable, and only through the daemon's
        ``config.set``: it validates against the section's model and edits the
        file's text, so a key the daemon does not know, a comment or another
        table survives a change made from here. A read-only row says where its
        value lives instead of pretending to set it.
        """
        rows = self.rows()
        if not rows:
            return
        row = rows[self._clamped_cursor(len(rows))]
        if row["source"] != "config" and "set" not in row:
            self._safe_notify(f"{row['label']} is {_storage_label(row['source'])}", "information")
            return
        current = row["value"]
        values = row.get("values")
        if values:
            try:
                index = list(values).index(current)
            except (ValueError, TypeError):
                index = -1
            new_value = values[(index + 1) % len(values)]
        elif isinstance(current, bool):
            new_value = not current
        else:
            self._safe_notify(f"{row['label']}: no value to cycle", "warning")
            return
        try:
            if "set" in row:
                saved = row["set"](self.agt_app, new_value)
                if inspect.isawaitable(saved):
                    await saved
            else:
                await self.client.request("config.set", {"key": row["key"], "value": new_value})
        except Exception as exc:
            self._safe_notify(f"{row['key']} could not be saved: {exc}", "error")
            return
        await self.refresh_data()
        self._apply_loaded_settings()
        self._safe_notify(f"{row['label']}: {self._value_text(row, new_value)}", "information")

    def _apply_loaded_settings(self) -> None:
        """Push re-read settings into the chrome that draws them.

        The launcher hands the app its ``ui.*`` flags once, at startup, and the
        transcript and composer read them per paint. A setting changed here must
        reach the same attributes, or the row would read ``off`` while the next
        answer still shows the closing line.
        """
        app = self.agt_app
        ui = self._config.get("ui") or {}
        for flag in ("show_turn_duration", "syntax_highlighting", "prompt_suggestions"):
            if flag in ui:
                try:
                    setattr(app, flag, bool(ui[flag]))
                except Exception:
                    pass
        theme = str(ui.get("theme") or "")
        if theme:
            try:
                app.theme = theme
            except Exception:
                pass

    # ── data ─────────────────────────────────────────────────────────────────

    async def refresh_data(self) -> None:
        """Read the configuration from the runtime and redraw every section."""
        try:
            result = await self.client.request("config.get", {})
        except Exception as exc:
            self._safe_notify(f"runtime unreachable: {exc}", "error")
            return
        config = result["config"]
        self._config = config
        preferences = self._collect_preferences(config)
        try:
            self.store.preferences = preferences
        except Exception:
            pass
        self._build_rows(config, preferences)
        self.page_note = "settings"
        self.on_resize()
        self.refresh_status()

    @staticmethod
    def _collect_preferences(config: dict[str, Any]) -> dict[str, Any]:
        """The switchable preferences as ``section.key`` → value, sorted by key."""
        preferences: dict[str, Any] = {}
        for section in ("ui", "notifications"):
            values = config.get(section) or {}
            if not isinstance(values, dict):
                continue
            for key, value in values.items():
                preferences[f"{section}.{key}"] = value
        return {key: preferences[key] for key in sorted(preferences)}

    def _store_value(self, name: str, default: Any) -> Any:
        try:
            return getattr(self.store, name, default)
        except Exception:
            return default

    def _build_rows(self, config: dict[str, Any], preferences: dict[str, Any]) -> None:
        """Turn the configuration into the three sections' row sets."""
        g = glyphs()
        runtime = config.get("runtime") or {}
        model_section = config.get("model") or {}
        workspaces = config.get("workspaces") or {}

        mode = str(self._store_value("mode", "safe") or "safe")
        self._runtime_rows = [
            ("mode", mode.lower(), _MODE_TOKENS.get(mode.lower(), "muted")),
        ]
        # The effective endpoint: [model] in config.toml is the source of truth.
        base_url = str(model_section.get("base_url") or "")
        model_name = str(model_section.get("name") or "")
        host = base_url.split("://", 1)[-1] or base_url
        self._runtime_rows.append(("endpoint", host or "—", "text"))
        self._runtime_rows.append(("model", short_model(model_name) if model_name else "—", "text"))
        connected = bool(self._store_value("connected", False))
        self._runtime_rows.append(
            (
                "connected",
                f"{g.ok} yes" if connected else f"{g.fail} no",
                "success" if connected else "danger",
            )
        )
        self._runtime_rows.append(("version", str(__version__), "muted"))
        self._runtime_rows.append(("socket", str(runtime.get("socket_path") or ""), "muted"))

        rows: list[tuple[str, str, str]] = []
        for key, value in preferences.items():
            if isinstance(value, bool):
                rows.append(
                    (key, f"{g.ok} on" if value else f"{g.fail} off", "success" if value else "muted")
                )
            else:
                rows.append((key, str(value), "text"))
        self._preference_rows = rows

        try:
            workspace_root = str(workspaces.get("root") or workspaces.get("root_path") or Path.cwd())
        except Exception:
            workspace_root = str(workspaces.get("root") or "")
        self._path_rows = [
            ("database", str(runtime.get("database_path") or ""), "muted"),
            ("workspace", workspace_root, "muted"),
            ("log", str(runtime.get("log_file") or ""), "muted"),
        ]

    # ── rendering ────────────────────────────────────────────────────────────

    def _paint_sections(self, width: int) -> None:
        """Paint the three row panes at *width* cells."""
        self._set("#settings-runtime", _tint(self._runtime_rows, width))
        self._set("#settings-preferences", _tint(self._preference_rows, width))
        room = max(8, width - 16)
        paths = [
            (label, fit(middle_truncate(value, room), room), token)
            for label, value, token in self._path_rows
        ]
        self._set("#settings-paths", _tint(paths, width))

    # ── interaction ──────────────────────────────────────────────────────────

    async def on_runtime_event(self, envelope: dict) -> None:
        self.store.apply_event(envelope)
        self.on_resize()

    def action_toggle_theme(self) -> None:
        """Toggle between the dark and the light built-in themes."""
        app = self.agt_app
        try:
            names = list(app.available_themes.keys())
        except Exception:
            names = []
        current = app.theme
        target = next(
            (name for name in names if name != current and ("light" in name) != ("light" in current)),
            None,
        )
        if target:
            app.theme = target
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)

    def action_refresh(self) -> None:
        self.agt_app.run_worker(self.refresh_data(), exclusive=False)
