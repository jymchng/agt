"""Settings page: runtime identity, UI preferences and the paths in play (PRD 14.14).

    ── settings ────────────────────────────────────────────── read-only ──
     ── runtime ─────────────────────────────────────────────────────────
      mode         safe
      provider     anthropic
      model        agt-reference
      connected    ✓ yes
      version      0.1.0
      socket       ~/.local/share/agt/agt.sock
     ── preferences ─────────────────────────────────────────────────────
      notifications.agent_completed        ✓ on
      notifications.permission_requested   ✓ on
      ui.show_timestamps                   ✓ on
     ── paths ───────────────────────────────────────────────────────────
      database     ~/.local/share/agt/agt.db
      workspace    /srv/code/agt
      log          ~/.local/share/agt/agt.log
     r refresh · esc back

The page is read-only: the runtime's configuration (``config.get``) is shown,
never written, so nothing here can put the runtime into a state the user did
not ask for. Sections are introduced by a rule whose title is set into it, and
every rule is redrawn at the pane's width in :meth:`SettingsPage.on_resize`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, ClassVar

from rich.text import Text
from textual.containers import VerticalScroll
from textual.widgets import Static

from agt import __version__
from agt.tui.formatters import middle_truncate, short_model
from agt.tui.pages.base import PageBase, rule
from agt.tui.theme import glyphs, style
from agt.tui.widgets import fit, kv_rows

__all__ = ["SettingsPage"]

#: The composer's mode name, lower-cased, to the token its value is drawn in.
_MODE_TOKENS = {"safe": "success", "plan": "info", "yolo": "danger"}

#: The page's sections, in order; each gets a heading and a rows pane.
_SECTIONS = ("runtime", "preferences", "paths")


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


class SettingsPage(PageBase):
    """Read-only view of the runtime's configuration and the user's preferences."""

    page_name = "settings"

    BINDINGS: ClassVar[list] = [
        ("t", "toggle_theme", "Toggle theme"),
        ("r", "refresh", "Refresh"),
        ("b,escape", "go_back", "Back"),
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
    SettingsPage #settings-hint { height: 1; padding: 0 1; background: ansi_default; }
    """

    def __init__(self, app_ref, params: dict | None = None, **kwargs) -> None:
        super().__init__(app_ref, params, **kwargs)
        self._config: dict[str, Any] = {}
        self._runtime_rows: list[tuple[str, str, str]] = []
        self._preference_rows: list[tuple[str, str, str]] = []
        self._path_rows: list[tuple[str, str, str]] = []

    # ── chrome ───────────────────────────────────────────────────────────────

    def compose(self):
        yield from self.compose_base()
        with VerticalScroll(id="settings-body"):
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
        g = glyphs()
        line = Text(" ")
        for index, (key, label) in enumerate((("r", "refresh"), ("esc", "back"))):
            if index:
                line.append(g.sep, style=style("subtle"))
            line.append(f" {key}", style=style("accent", bold=True))
            line.append(f" {label} ", style=style("muted"))
        self._set("#settings-hint", line)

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
        self.page_note = "read-only"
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
        """Toggle between the dark and the light built-in themes (read-only page)."""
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
