"""The agt Textual application: one frame, one status line, many pages (PRD 14).

The app draws the chrome every page shares:

    ──────────────────────────────── home ────────────────────────────────
    ... the page's own body, including whatever identity the landing screen
        chooses to show ...

     ⏸ manual mode on · ? for shortcuts

- The **title row** is a centred rule carrying the page's name; pages compose
  it themselves through :meth:`PageBase.compose_base`.
- The **status line** is one row at the bottom of every screen, owned by this
  app, drawn by :mod:`agt.tui.statusline` from the runtime's state and the
  event-fed :class:`~agt.tui.state.store.UIState`. Pages never draw their own.
- A **notice row** may appear just above it for a few seconds.
- Every colour is a theme token: :func:`agt.tui.theme.textual_theme_colors`
  derives the Textual theme from the same palette, so a DataTable header and a
  status segment cannot disagree.

Navigation is client-side: pages are screens and the runtime keeps working
whatever the TUI shows (PRD 8.2, 14.3).
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path
from typing import Any, cast

from rich.text import Text
from textual.app import App, ComposeResult, ScreenStackError
from textual.binding import BindingType
from textual.events import Key, MouseScrollDown, MouseScrollUp
from textual.widgets import Static

from agt.agents.models import ACTIVE_STATUSES
from agt.plugins import PluginVeto, build, host, plugins_differ, points, registry
from agt.tui.clipboard import copy_to_clipboard, copy_to_tmux_buffer
from agt.tui.command_actions import CommandActions, argument_of
from agt.tui.commands import NAVIGATION, CommandInfo, resolve_command_name
from agt.tui.components.command_palette import CommandPalette
from agt.tui.components.help_dialog import HelpDialog
from agt.tui.components.status_bar import StatusBar
from agt.tui.components.workspace_trust import WorkspaceTrustDialog
from agt.tui.items import stamp
from agt.tui.keys import COMPOSER_KEYS, KEYS, KeyBinding, declared
from agt.tui.motion import level_from_config, pulses, set_motion, ticks
from agt.tui.navigation.navigator import PageNavigator
from agt.tui.pages.base import PageBase
from agt.tui.pages.registry import PAGES, PageRegistry, UnknownPage
from agt.tui.parts import construct
from agt.tui.restore import SignalRestorer, restore_sequences
from agt.tui.runtime_client import TuiRuntimeClient
from agt.tui.scroll_speed import DEFAULT_SPEED, ScrollSpeed, clamp_speed, rows_for_notch, streak_after
from agt.tui.shell import READY, UNMOUNTED, Outlives, Shell, cause_of, plugin_of, reason
from agt.tui.state.store import Notice, UIState
from agt.tui.statusline import (
    GOAL_BREATH_COARSE_FRAMES,
    GOAL_BREATH_FRAMES,
    StatusState,
    goal_breath_step,
)
from agt.tui.terminal import (
    FORCE_REDRAW,
    SYNC_ON,
    focus_sequence,
    progress_sequence,
    set_title,
    supports_sync,
    tmux_advice,
)
from agt.tui.theme import (
    Theme,
    current_theme,
    glyphs,
    load_theme,
    on_theme_change,
    resolve_theme,
    terminal_has_truecolor,
    textual_theme_colors,
    use_theme,
)

logger = logging.getLogger(__name__)

COMMAND_RUN = points.declare(
    "tui.command.run", "around", "Settle one slash command: (call_next, app, text), text being '/name argument'."
)
EVENT = points.declare(
    "tui.event", "filter", "A runtime event before the TUI reads it; NONE drops it (context: app). May be async."
)
KEY = points.declare(
    "tui.key", "filter", "A pressed key's name before anything sees it; NONE swallows it (context: app, event)."
)
NOTICE = points.declare("tui.notice.show", "around", "Show a line above the footer: (call_next, severity, message).")
TOAST = points.declare("tui.toast", "around", "Show a hint on the footer: (call_next, text, seconds).")
STATUS = points.declare("tui.status_state", "filter", "The footer's StatusState before it is drawn (context: app).")
TERMINAL = points.declare(
    "tui.terminal.write", "filter", "A control sequence for the terminal; NONE drops it (context: app)."
)
WINDOW_TITLE = points.declare("tui.window_title", "filter", "The terminal tab's title (context: app).")
LANDING = points.declare("tui.landing", "around", "Choose the first page: async (call_next) -> (page, params).")
EXIT_LINE = points.declare("tui.exit_line", "filter", "What is printed after the TUI closes (context: app).")

GLOBAL_BINDINGS = [
    # Claude Code's global keys, exactly (AGENTS.md ruling 6).
    ("escape", "interrupt", "Interrupt"),
    ("ctrl+c", "quit_confirm", "Clear · exit"),
    ("ctrl+d", "quit_confirm_d", "Exit (twice)"),
    ("shift+tab", "cycle_mode", "Permission mode"),
    ("ctrl+o", "toggle_transcript", "Transcript"),
    ("ctrl+t", "toggle_todos", "Todos"),
    ("ctrl+r", "history_search", "History"),
    ("ctrl+g", "edit_prompt", "Editor"),
    ("alt+p", "model_picker", "Model"),
    # ``Ctrl+L`` repaints and ``Ctrl+Z`` suspends: both are terminal-level
    # escape hatches, and both are Claude Code's keys (TERM-12, TERM-21).
    ("ctrl+l", "redraw", "Redraw"),
    ("ctrl+z", "suspend", "Suspend"),
    ("question_mark", "help", "Shortcuts"),  # printable "?"
    # F1 is Claude Code's other way into /help (CMD-01); it is the one F-key
    # that is not a page jump, because the help dialog is not a page.
    ("f1", "help", "Help"),
    # Page jumps stay on F-keys: Claude Code has no equivalent and the palette
    # is the `/` menu, so there is nothing for Ctrl+P to open.
    ("f2", "goto('home')", "Home"),
    ("f3", "goto('sessions')", "Sessions"),
    ("f4", "goto('agents')", "Agents"),
    ("f5", "goto('tasks')", "Tasks"),
    ("f6", "goto('workspace')", "Workspace"),
    ("f7", "goto('approvals')", "Approvals"),
    ("f8", "goto('activity')", "Activity"),
    ("f9", "goto('settings')", "Settings"),
    ("f10", "toggle_theme", "Theme"),
]

#: The routes the Claude Code chrome depends on. A daemon that lacks any of
#: these predates the parity work, and the TUI says so instead of drawing blank.
PARITY_METHODS = ("session.mode", "runtime.capabilities")

#: Agent statuses that mean *a turn is in flight*: the ones a command waits for
#: (CMD-51). ``idle`` and ``created`` are deliberately absent — an agent that
#: exists is not an agent at work.
_WORKING_AGENT_STATUSES = frozenset({"running", "waiting", "blocked"})

#: How long a notice stays under the status row.
NOTICE_SECONDS = 6.0
#: How long a composer toast (``ctrl+y to paste deleted text``) stays on the
#: footer's right side. Claude Code's observed durations (``tui-design.md``
#: §2.1): 5 s for the kill-ring hint, and "until the next key" for the stash and
#: paste hints, which the composer retires itself.
TOAST_SECONDS = 5.0
#: How long a first Ctrl+C stays armed before it is forgotten. Claude
#: Code's window is short (0.8 s, COMP-33): the second press is a reflex, not a
#: decision, and a long arm would exit on a Ctrl+C the user meant as "stop".
QUIT_CONFIRM_SECONDS = 0.8
#: How often the status line's spinner advances while work runs.
SPINNER_SECONDS = 0.12

#: The same four, by name, for a plugin to change; read on each use (the
#: spinner's when the app starts).
TIMINGS = registry(
    "tui.timings",
    {
        "notice": NOTICE_SECONDS,
        "toast": TOAST_SECONDS,
        "quit_confirm": QUIT_CONFIRM_SECONDS,
        "spinner": SPINNER_SECONDS,
    },
    "How long notices, toasts and the exit confirmation last, and the spinner's step, in seconds.",
)

AGT_CSS = """
App, Screen { background: ansi_default; }
#status-dock { height: auto; dock: bottom; background: ansi_default; }
.page-title { height: auto; max-height: 2; background: ansi_default; }
#notice-row { height: 0; max-height: 4; padding: 0 1; background: ansi_default; }
#palette-box { width: 60%; margin: 4 10; height: auto; max-height: 16; border: round $accent; background: ansi_default; }
DataTable > .datatable--even-row, DataTable > .datatable--odd-row { background: ansi_default; }
DataTable > .datatable--hover { text-style: reverse; }
.plugin-slot { height: auto; background: ansi_default; }
#plugin-left { split: left; width: auto; max-width: 40%; height: 100%; }
#plugin-right { split: right; width: auto; max-width: 40%; height: 100%; }
#plugin-left > Static, #plugin-right > Static { width: auto; }
"""


class AgtApp(Outlives, App):
    """The agt TUI application."""

    TITLE = "agt"
    CSS = AGT_CSS
    #: The triples stay concrete for every reader (a test unpacks all three
    #: fields); Textual's ``BINDINGS`` is invariant over the wider
    #: ``BindingType`` union, so the list is widened only at the handover.
    BINDINGS = cast("list[BindingType]", GLOBAL_BINDINGS)
    #: Textual binds ``ctrl+p`` to its own command palette with *priority*,
    #: which shadowed ours no matter what :data:`GLOBAL_BINDINGS` said: the key
    #: opened Textual's palette (``Keys``, ``Maximize``, ``Screenshot``…) and
    #: never reached ``action_palette``. OpenCode's palette is the index of this
    #: app's commands, so Textual's built-in one is switched off rather than
    #: rebound.
    ENABLE_COMMAND_PALETTE = False

    def __init__(
        self,
        socket_path: str,
        default_page: str = "home",
        *,
        theme_name: str = "dark",
        version: str = "0.1.0",
        start_session: bool = False,
        motion: str = "full",
        glyphs_setting: str = "auto",
        scroll_speed: int = DEFAULT_SPEED,
        scroll_acceleration: bool = True,
        endpoint=None,
        resume_session: str | None = None,
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.socket_path = socket_path
        #: The IPC endpoint, when the daemon does not listen on a Unix socket.
        #: ``None`` keeps the historic behaviour for every existing caller.
        self.endpoint = endpoint
        self.default_page = default_page
        #: ``agt -r [SESSION]``: ``""`` opens the resume picker, a value resolves
        #: to that session, and ``None`` is an ordinary launch (SESS-03). When it
        #: is set no fresh session is created, because the user asked for an old
        #: one.
        self.resume_session = resume_session
        #: Launch into a fresh session (the ``agt`` entry point); tests navigate
        #: for themselves and stay on ``default_page``.
        self.start_session = start_session
        self.state = build("tui.state", UIState)
        self.shell = Shell(self)
        self.version = version
        #: Claude Code's ``showTurnDuration`` (REND-13): whether a finished
        #: answer wears its ``✻ Worked for 2s`` closing line. The launcher sets
        #: it from ``ui.show_turn_duration``; the default here matches the
        #: config's, so an app built in a test behaves like an app from a shell.
        self.show_turn_duration = True
        #: Claude Code's ``syntaxHighlighting`` (REND-04): whether a fenced code
        #: block is coloured. Set from ``ui.syntax_highlighting`` by the launcher.
        self.syntax_highlighting = True
        #: Claude Code's ``promptSuggestions`` (COMP-24): whether the prompt
        #: offers an example and a ghost continuation.
        self.prompt_suggestions = True
        #: Claude Code's external-checker spell check (COMP-25): whether the
        #: composer underlines misspellings. Off by default, as there.
        self.spell_check = False
        #: ``ui.checker`` — the program to ask; empty picks the first of aspell,
        #: hunspell and ispell on ``PATH``.
        self.checker = ""
        self.runtime: TuiRuntimeClient | None = None
        self.navigator: PageNavigator | None = None
        self.page_registry = PageRegistry()
        #: How much animates (A11Y-01). Set before the first paint so the very
        #: first frame is already still at ``reduced``, rather than animating
        #: once and then freezing.
        self.motion = set_motion(level_from_config(motion))
        #: The palette is process-wide; the app follows it so its CSS agrees.
        #: Resolution also picks the glyph set, so a terminal that cannot show
        #: the box characters gets the ASCII one without being told (A11Y-02).
        try:
            theme, notices = resolve_theme(theme_name, glyphs_setting)
            use_theme(theme)
            self._launch_notices = list(notices)
        except Exception:
            logger.debug("theme %r unavailable; keeping the current one", theme_name)
            self._launch_notices = []
        self._unsubscribe_theme = on_theme_change(self._apply_theme)
        self._notice_deadline = 0.0
        #: A composer toast and when it retires; separate from the notice row
        #: because a toast is a one-line hint on the footer, not news.
        self._toast = ""
        self._toast_deadline = 0.0
        self._spin_timer = None
        #: True once the first Ctrl+C has asked for confirmation.
        self._quit_armed = False
        self._quit_armed_until = 0.0
        self._ctrl_d_armed_until = 0.0
        #: True while the runtime reports an agent at work (the spinner then turns).
        self._driving = False
        #: The directory the footer names; the process's own by default.
        self.working_directory = str(Path.cwd())
        #: State a slash command keeps between invocations (the ``/goal`` note).
        #: It lives on the app rather than a page so navigating does not lose it.
        self.command_state: dict = {}
        #: Ctrl+O: show every tool call and result rather than a summary.
        self.detailed_transcript = False
        #: The session the current page is showing, when it has one. Set by the
        #: session pages as they attach so the Claude Code keys (Ctrl+T, Shift+
        #: Tab, Esc) always act on what the user is looking at.
        self.current_session_id: str | None = None
        #: The permission mode the footer's pill names (``default``,
        #: ``acceptEdits``, …), empty until a page reports the session's mode so
        #: a page with no session shows no pill rather than a wrong one. Not
        #: ``current_mode``: Textual's ``App`` already uses that name for the
        #: screen-mode stack.
        self.permission_mode: str = ""
        #: The goal the open session is working toward (BG-26): the daemon's
        #: own record, so the footer names a goal only when one exists.
        self.session_goal: dict = {}
        #: When the goal's counter was last repainted, so it ages once a second
        #: rather than once a tick.
        self._goal_painted_at: float = 0.0
        #: The step of the goal mark's breathing cycle last painted (BG-26), so
        #: the tick repaints only when the shade actually changes.
        self._goal_breath_painted: int = -1
        #: The wheel multiplier and its acceleration (CMD-42), from the
        #: configuration, so the choice a user saved with ``/scroll-speed`` is in
        #: force from the first notch rather than after the dialog is reopened.
        self.scroll_speed: ScrollSpeed = ScrollSpeed(
            speed=clamp_speed(scroll_speed), acceleration=bool(scroll_acceleration)
        )
        self.scroll_sensitivity_y = float(self.scroll_speed.speed)
        #: How many notches this flick has accumulated, and when the last one
        #: arrived: the acceleration state, reset by the clock rather than a timer.
        self._scroll_streak: int = 0
        self._scroll_at: float = 0.0
        #: Session id -> the model and effort it will send with (CMD-06). The
        #: daemon owns the choice, so it comes from ``session.get`` and
        #: ``session.model_changed`` and never from what the client asked for.
        self._session_models: dict[str, tuple[str, str]] = {}
        #: Whether the app's message loop runs, and whether it ever did: what a
        #: plugin raises outside it ends the app (see :func:`run_tui`).
        self.looping = False
        self.was_up = False
        self.own_task: asyncio.Task | None = None
        #: The plugin that ended the app, and what it raised.
        self.plugin_failure: tuple[str, BaseException] | None = None
        #: The tab title we set, so an exit can put the old one back (TERM-14).
        self._entered_title: str | None = None
        #: Whether the terminal is reporting focus (``CSI ?1004``), which is
        #: what lets a blurred window stop decorative animation (TERM-18).
        self.focused_terminal: bool = True
        #: The last selection copied on release, so a redraw does not copy the
        #: same text twice (TERM-07).
        self._last_copied: str = ""
        #: ``True`` while a progress indicator is on the terminal's tab
        #: (``OSC 9;4``), so it is cleared exactly once (TERM-15).
        self._progress_drawn = False
        #: Whether the user allows the progress indicator (``ui.progress``).
        self.show_progress: bool = True
        #: Run ``Ctrl+Z`` as a real suspend; off in tests, which have no shell
        #: to return from.
        self.can_suspend: bool = True
        #: What this run should tell a tmux user, worked out at start (TERM-22).
        self.tmux_hints: list[str] = []
        #: Restores the terminal on SIGTERM/SIGHUP, which kill the process
        #: without Textual getting a chance to (TERM-20).
        self._signal_restorer = SignalRestorer(self._write_terminal)
        #: Whether the terminal has already been put back, so a signal during a
        #: panic and an unmount do not both write the restore sequences.
        self._restored = False
        #: ``True`` once a blurred window has frozen the decorative animation
        #: (TERM-18); any key or focus clears it.
        self.animations_stopped: bool = False
        #: Whether this terminal is known to implement DEC mode 2026 (TERM-13).
        #: The sequences are written either way — a terminal that does not know
        #: them ignores them — so this is for what the app *reports*, not for
        #: what it does.
        self.sync_supported: bool = supports_sync(
            os.environ.get("TERM_PROGRAM") or os.environ.get("TERM")
        )

    # ── chrome ───────────────────────────────────────────────────────────────

    def build_page(self, page: str, params: dict) -> PageBase:
        return self.page_registry.build(page, params, self)

    def compose(self) -> ComposeResult:
        """The app owns no chrome: every page composes its own (see ``PageBase``).

        The identity block used to live here and only ever rendered behind the
        first pushed page, so it never reached the terminal. The landing screen
        now draws its own identity in the style the TUI calls for.
        """
        return iter(())

    def on_mount(self) -> None:
        self._apply_theme(current_theme())
        # Focus reporting, so a blurred window can stop the spinner (TERM-18),
        # and the tab title, so a row of terminals is navigable (TERM-14).
        self._write_terminal(focus_sequence(True))
        # Synchronised output (TERM-13): the terminal holds the frame until it
        # is complete, so a paint cannot be caught half-drawn. Enabling it is
        # unconditional because a terminal that does not know the mode ignores
        # the write, and a conditional would need a probe that costs a round trip
        # on every start. ``sync_supported`` records what the environment looked
        # like, so the footer and a bug report can say whether it was available.
        self._write_terminal(SYNC_ON)
        self._install_title("agt")
        # SIGTERM/SIGHUP kill the process without an unmount, so the restore has
        # to happen in the handler (TERM-20).
        self._signal_restorer.install()
        self.tmux_hints = tmux_advice().hints()
        self.navigator = build("tui.navigator", PageNavigator, self, self.build_page)
        self.shell.start()
        self.runtime = self._runtime_client(partial(build, "tui.runtime_client", TuiRuntimeClient))
        self.run_worker(self._start_runtime(), exclusive=False)
        self._spin_timer = self.set_interval(TIMINGS["spinner"], self._tick)

    def _runtime_client(self, make: Callable[..., TuiRuntimeClient]) -> TuiRuntimeClient:
        return make(
            self.socket_path,
            endpoint=getattr(self, "endpoint", None),
            on_event=self._on_runtime_event,
            on_connection_change=self._on_connection_change,
        )

    async def _start_runtime(self) -> None:
        try:
            connected = await self.runtime.start() if self.runtime is not None else False
        except Exception as exc:
            if not self.shell.absorb(exc):
                raise
            self.runtime = self._runtime_client(TuiRuntimeClient)
            connected = await self.runtime.start()
        # Say what fell back before saying the runtime is up: a user who gets
        # the ASCII glyph set or the dark theme instead of the name they asked
        # for should learn it from one line, not from a screen that looks wrong.
        for notice in getattr(self, "_launch_notices", ()):
            self._notify("warning", notice)
        if not connected:
            self._notify(
                "warning",
                "runtime not reachable yet; retrying in the background",
            )
        else:
            self._warn_if_stale_daemon()
            self._warn_if_plugins_differ()
        page, params = self.default_page, {}
        landing = self._landing_page if connected and self.start_session else self._default_landing
        try:
            page, params = await points.call(LANDING, landing)
        except Exception as exc:
            if not points.has("around", LANDING):
                raise
            logger.warning("no landing page", exc_info=True)
            self._notify("error", f"landing page: {exc}")
        navigator = self.navigator
        assert navigator is not None  # created in on_mount, before this worker
        try:
            await navigator.navigate(page, **params)
        except Exception as exc:
            if not self.shell.absorb(exc):
                raise
            self.navigator = PageNavigator(self, self.build_page)
            await self.navigator.navigate(page, **params)
        self.shell.announce(READY, reloaded=False)
        if self.resume_session == "":
            self.resume_session = None
            self.call_after_refresh(self._open_resume_picker)
        elif self.resume_session:
            wanted, self.resume_session = self.resume_session, None
            self.run_worker(self._resume_named(wanted), exclusive=False)

    async def _default_landing(self) -> tuple[str, dict]:
        return self.default_page, {}

    def _open_resume_picker(self) -> None:
        """Open the ``/resume`` picker (``agt -r`` with no value)."""
        from agt.tui.components.resume_picker import ResumePicker

        row = self.state.sessions.get(self.current_session_id or "") or {}
        self.push_screen(
            construct(
                "tui.resume_picker",
                ResumePicker,
                self.runtime,
                current_workspace_id=str(row.get("workspace_id") or ""),
            ),
            callback=self._resume_chosen,
        )

    async def _resume_named(self, wanted: str) -> None:
        """``agt -r <id|name|prefix>``: open the session the user named.

        Resolution is the same order as ``/resume`` and the headless CLI (exact
        id, unique name, unique id prefix). An unknown name stays where it is
        and says so: launching a fresh session instead would be a silent lie
        about what ``-r`` did.
        """
        runtime = self.runtime
        if runtime is None:
            return
        try:
            listing = await runtime.request("session.list", {})
        except Exception as exc:
            self._notify("error", f"could not list sessions: {exc}")
            return
        rows = listing.get("sessions") or []
        needle = wanted.strip().lower()
        found = next((row for row in rows if str(row.get("id", "")).lower() == needle), None)
        if found is None:
            found = next((row for row in rows if str(row.get("name", "")).lower() == needle), None)
        if found is None:
            prefixed = [row for row in rows if str(row.get("id", "")).lower().startswith(needle)]
            found = prefixed[0] if len(prefixed) == 1 else None
        if found is None:
            self._notify("warning", f"no session matching {wanted!r}")
            return
        navigator = self.navigator
        if navigator is not None:
            await navigator.navigate("session", session_id=found["id"])

    async def _resume_chosen(self, choice: dict | None) -> None:
        if not choice:
            self._notify("info", "Resume cancelled")
            return
        navigator = self.navigator
        if navigator is not None:
            await navigator.navigate("session", session_id=choice["session_id"])

    def _warn_if_plugins_differ(self) -> None:
        """Say when only one of the TUI and the daemon it found runs plugins.

        The daemon outlives the ``agt`` that started it, so ``--no-plugins`` of
        one launch decides for the next, in either direction.
        """
        difference = plugins_differ(getattr(self.runtime, "daemon_plugins", None))
        if difference:
            self._notify("warning", difference)

    def _warn_if_stale_daemon(self) -> None:
        """Say so when the daemon predates this TUI.

        A daemon started before a feature landed answers its request with
        "unknown request type"; the TUI then draws nothing for it and the user
        sees a *missing* feature, not a *stale server*. One notice naming the
        fix is the honest report, and it is only shown when the daemon actually
        says it lacks a route — never speculatively.
        """
        runtime = self.runtime
        assert runtime is not None  # this runs only after a successful connect
        missing = runtime.missing_methods(PARITY_METHODS)
        if not missing:
            return
        self._notify(
            "warning",
            "this daemon is older than the TUI (no "
            f"{missing[0]}) · restart it: agt stop && agt daemon",
        )

    async def _landing_page(self) -> tuple[str, dict]:
        """Open a fresh session or ask before trusting its workspace."""
        workspace_path = str(Path.cwd().resolve())
        runtime = self.runtime
        assert runtime is not None  # called only after a successful connect
        try:
            created = await runtime.request(
                "session.create", {"name": "session", "workspace_path": workspace_path}
            )
        except Exception as exc:
            if getattr(exc, "code", None) != "WORKSPACE_TRUST_REQUIRED":
                logger.debug("could not create a session on launch: %s", exc)
                return self.default_page, {}
            details = getattr(exc, "details", None) or {}
            workspace_path = str(details.get("workspace_path") or workspace_path)
            if not await self.push_screen_wait(construct("tui.trust_dialog", WorkspaceTrustDialog, workspace_path)):
                self._notify("warning", f"workspace not trusted · {workspace_path}")
                return self.default_page, {}
            try:
                await runtime.request("trust.set", {"workspace_path": workspace_path})
                created = await runtime.request(
                    "session.create", {"name": "session", "workspace_path": workspace_path}
                )
            except Exception as trust_exc:
                logger.debug("could not trust workspace on launch: %s", trust_exc)
                self._notify("error", f"could not trust workspace · {workspace_path}")
                return self.default_page, {}
        session_id = created["session"]["id"]
        logger.debug("launched into new session %s", session_id)
        return "session", {"session_id": session_id}

    def _apply_theme(self, theme: Theme) -> None:
        """Derive the Textual theme from the palette so CSS and Rich agree."""
        try:
            from textual.theme import Theme as TextualTheme

            colours = textual_theme_colors(theme)
            textual = TextualTheme(
                name=f"agt-{theme.name}",
                primary=colours["primary"],
                secondary=colours["secondary"],
                accent=colours["accent"],
                foreground=colours["foreground"],
                background=colours["background"],
                surface=colours["surface"],
                panel=colours["panel"],
                success=colours["success"],
                warning=colours["warning"],
                error=colours["error"],
                dark=not theme.light,
                # ``ansi=True`` keeps ANSI colours as ANSI: Textual stops
                # remapping them onto its bundled MONOKAI terminal theme, which
                # is what would otherwise rewrite the frame's default
                # background to rgb(12,12,12) and make the window opaque.
                ansi=True,
                # ``_generate_ansi`` leaves these two out; Textual's own widgets
                # (buttons, toasts, tooltips) reference them, so a theme that
                # does not define them fails to load.
                variables={
                    "ansi-background": "ansi_default",
                    "ansi-foreground": "ansi_default",
                },
            )
            self.register_theme(textual)
            self.theme = textual.name
        except Exception:
            logger.debug("could not derive a Textual theme", exc_info=True)
        self.refresh_css()
        for screen in self.screen_stack:
            screen.refresh()

    def status_state(self) -> StatusState:
        """The status line's state (public: every page's dock draws it)."""
        return self._status()

    def truecolor(self) -> bool:
        """Whether the terminal shows 24-bit colour, asked of Textual's console.

        The goal mark's breath (BG-26) is an 18 % brightness fade, and on a
        16-colour terminal that fade quantises away: the mark would look frozen
        while the app repainted it twelve times a second. Textual's console has
        already agreed a colour system with the real output stream, so it is a
        better witness than ``TERM``. ``full`` is Rich's name for 24-bit.
        """
        try:
            # Rich names the 24-bit system ``truecolor`` (``ColorSystem``).
            return str(self.console.color_system or "").casefold() == "truecolor"
        except Exception:  # the console is not built until the app is running
            return terminal_has_truecolor()

    def _context_window(self, status: dict) -> int:
        """The window of the session's model, as the daemon's ``models`` table has it."""
        configured = int(status.get("context_window") or 0)
        windows = status.get("context_windows")
        if not self.session_model or self.session_model == status.get("model") or not windows:
            return configured
        return int(windows.get(self.session_model) or windows.get("*") or configured)

    def _status(self) -> StatusState:
        """The footer's state, folded from the store and the connection."""
        status = self.state.runtime_status or {}
        connected = self.state.connected
        agents = status.get("agents") or {}
        background = status.get("background") or {}
        state = StatusState(
            state="idle" if connected else ("connecting" if not self.state.connected else "idle"),
            # The session's own choice outranks the daemon-wide configured
            # model: after /model this session sends with the former (CMD-06).
            model=str(self.session_model or status.get("model") or ""),
            context_tokens=int(status.get("context_tokens") or 0),
            context_window=self._context_window(status),
            cwd=self.working_directory,
            # The footer draws no build string: `version` is for the screen
            # reader's sentence and for any page that wants it, and the footer
            # row below the composer stays blank (the owner asked for the
            # `0.1.0` gone; `/status` still names the build).
            version=self.version,
            frame=self.state.frame,
            # The footer's pill and counts come from what the daemon reports and
            # from the session the page published; nothing is guessed.
            mode=self.permission_mode,
            agents=self.live_agent_count(),
            shells=int(background.get("shells") or 0),
            monitors=int(background.get("monitors") or 0),
            # The goal the session is working toward (BG-26), followed from
            # ``goal.set``/``goal.cleared`` and from a page's own fetch; empty
            # unless the daemon said there is one.
            goal_state=str(self.session_goal.get("state") or ""),
            goal_since=stamp(self.session_goal.get("created_at")),
            # Which step of the mark's breathing cycle to draw (BG-26). The app
            # owns the clock — see `_goal_breath_step` — so the footer stays a
            # pure function of its state and a repaint only happens when the
            # shade really changes.
            goal_breath=self._goal_breath_step(),
            transcript=self.detailed_transcript,
            flash=self.state.notice.message if (self.state.notice and self.state.notice.severity == "info") else "",
            # A toast is the composer's own line and outranks a notice flash:
            # `ctrl+y to paste deleted text` is the last thing the user did.
            toast=self.active_toast(),
        )
        # The tab's progress indicator follows the same signal as the spinner:
        # a turn (or the agents it launched) is running (TERM-15). ``working``,
        # not ``active``: an idle agent is live but is not doing anything, and
        # counting it left the footer offering ``esc to interrupt`` forever.
        self._driving = bool(agents.get("working"))
        # The tab's progress indicator follows the same signal as the spinner:
        # a turn (or the agents it launched) is running (TERM-15).
        if connected:
            self.watch_work(self._driving or bool(status.get("working")))
        else:
            self.clear_progress()
        if not connected:
            state.state = "offline"
        elif status.get("working"):
            state.state = "working"
            state.detail = str(status.get("working_detail") or "")
        if self._driving and state.state in ("idle", "working"):
            state.state = "working"
        # A turn the open page is running is a turn the user can stop, whatever
        # the daemon's agent rows say (REND-05). Without this the footer offered
        # no ``esc to interrupt`` for the whole of a session turn — the live
        # 2026-12-07 capture read ``⏸ manual mode on · ? for shortcuts`` while a
        # ``sleep`` was running.
        if self.state.turn_running:
            state.state = "working"
            # The animation clock advances only while something drives it, and
            # the session page's own turn is a thing that drives: without this
            # the live line's mark froze on its first frame (REND-18).
            self._driving = True
        return points.apply(STATUS, state, app=self)

    def _tick(self) -> None:
        """Advance the spinner and retire a notice that has had its time.

        The spinner only advances while something is actually running, so an
        idle app schedules no repaints at all (ARCH-10). The timer itself stays
        armed — arming and disarming per turn was tried and cost more than the
        idle ticks — but a tick that changes nothing does no work and repaints
        nothing.

        At ``reduced`` the frame still advances, because the elapsed tickers
        read it and they are information; the *marks* they draw are frozen
        by the renderers themselves (:mod:`agt.tui.motion`). At ``off``
        nothing advances at all, which is Claude Code's reduced behaviour: the
        counters move only when another change repaints the row.
        """
        changed = False
        # A turn the page is running is work the app's clock must drive, whether
        # or not a daemon agent row says so: the live line's mark, its elapsed
        # clock and its token count all advance on this clock (REND-05/REND-18).
        if self.state.turn_running:
            self._driving = True
        if self.state.notice is not None and (
            self._notice_deadline and time.monotonic() >= self._notice_deadline
        ):
            self.state.notice = None
            changed = True
        if self._toast and self._toast_deadline and time.monotonic() >= self._toast_deadline:
            self._toast = ""
            changed = True
        if self._driving and not self.animations_stopped and ticks():
            self.state.frame += 1
            changed = True
            # A running tool's row carries an animated marker (REND-18), and the
            # transcript is a `Static` repainted from the entries — so the frame
            # has to reach the page or the marker would be drawn once and stand
            # still. Only while a turn is driving: an idle app still paints
            # nothing.
            try:
                page = self.screen
            except ScreenStackError:
                # The timer outlives the screen stack for the instant a shutdown
                # empties it; there is nothing left to repaint. Raising here
                # surfaced as a ``ScreenStackError`` out of ``run_test`` at
                # teardown, for a test whose body had passed.
                page = None
            redraw = getattr(page, "repaint_animation", None)
            if callable(redraw):
                redraw()
        # The goal's elapsed counter is information, so it ages on its own once
        # a second even while nothing else runs (BG-26) — the same rule as the
        # tool row's counter at ``reduced``. Once a second, not once a tick: the
        # value's smallest unit is a second, so a faster repaint would redraw
        # the same text twelve times.
        if ticks() and self.session_goal.get("state") == "active":
            now = time.monotonic()
            if now - self._goal_painted_at >= 1.0:
                self._goal_painted_at = now
                changed = True
            # The mark itself breathes by brightness (BG-26), which changes far
            # more often than the counter: one repaint per breath step, and
            # *only* when the step actually changes, so a still goal costs
            # nothing and an idle app still schedules no paints.
            step = self._goal_breath_step()
            if step != self._goal_breath_painted:
                self._goal_breath_painted = step
                changed = True
        if changed:
            self._redraw_status()

    def show_notice(self, severity: str, message: str) -> None:
        """Show *message* under the status row (pages call this for their own actions)."""
        self._notify(severity, message)

    def _goal_breath_step(self) -> int:
        """Which step of the goal mark's breath it is on, or ``-1`` for none.

        The step, not the shade: it is an integer that only changes when the mark
        would actually look different, so the tick can compare it and repaint
        nothing on the twelve frames in between. ``-1`` means the mark is not
        breathing at all — no goal, a goal that is not active, no recorded start
        to measure from, a terminal without true colour, a blurred window, or
        `motion: off` — and the caller then draws the static permission colour
        (``requirements.md`` BG-26).
        """
        if str(self.session_goal.get("state") or "") != "active":
            return -1
        if self.animations_stopped or not ticks() or not self.truecolor():
            return -1
        since = stamp(self.session_goal.get("created_at"))
        if since <= 0:
            return -1
        frames = GOAL_BREATH_FRAMES if pulses() else GOAL_BREATH_COARSE_FRAMES
        return goal_breath_step(time.time() - since, frames=frames)

    def redraw_status(self) -> None:
        """Public: repaint every visible status dock."""
        self._redraw_status()

    def _track_mode(self, envelope: dict) -> None:
        """Keep the footer's pill in step when the mode changes elsewhere.

        Shift+Tab is not the only way in: ``/plan``, the plan-approval dialog
        and a ``then_mode`` grant all change it, and each emits
        ``session.mode_changed``. Following the event means the pill is never a
        stale copy of what the user last pressed.
        """
        if envelope.get("event_type") != "session.mode_changed":
            return
        payload = envelope.get("payload") or {}
        if envelope.get("session_id") != self.current_session_id:
            return
        self.permission_mode = str(payload.get("mode") or "")
        self.state.mode = self.permission_mode

    def _track_model(self, envelope: dict) -> None:
        """Keep the footer's model in step when the session's choice changes.

        ``/model``, the picker and any other client all end in ``model.set``,
        which emits ``session.model_changed``; following the event means the
        footer names the model the next request will use, not the one the
        client last asked for (CMD-06, REND-23).
        """
        if envelope.get("event_type") != "session.model_changed":
            return
        # Another session's change counts too: its page may be under this one.
        self.set_session_model(envelope.get("session_id"), envelope.get("payload") or {})

    def set_session_model(self, session_id: str | None, choice: dict) -> None:
        """Remember what the daemon says *session_id* (``None``: the open one) will use."""
        key = str(session_id or self.current_session_id or "")
        model, effort = self._session_models.get(key, ("", ""))
        self._session_models[key] = (str(choice.get("model") or model), str(choice.get("effort") or effort))

    @property
    def session_model(self) -> str:
        """The model the open session will send with; empty until the daemon has said."""
        return self._session_models.get(self.current_session_id or "", ("", ""))[0]

    @property
    def session_effort(self) -> str:
        return self._session_models.get(self.current_session_id or "", ("", ""))[1]

    def _track_goal(self, envelope: dict) -> None:
        """Keep the footer's goal segment in step with the daemon's record.

        Every goal transition emits an event; following the event rather than
        the command means the footer never shows a goal that has been cleared,
        and never misses one set from another client (BG-26). The state is the
        event's own when it carries one, so ``met``/``blocked`` land here the
        same way ``active`` does.
        """
        kind = str(envelope.get("event_type") or "")
        if not kind.startswith("goal."):
            return
        if envelope.get("session_id") and envelope.get("session_id") != self.current_session_id:
            return
        if kind == "goal.cleared":
            self.session_goal = {}
            return
        payload = envelope.get("payload") or {}
        condition = str(payload.get("condition") or "")
        state = str(payload.get("state") or "")
        if not state:
            state = {
                "goal.met": "met",
                "goal.achieved": "met",
                "goal.blocked": "blocked",
                "goal.paused": "paused",
                "goal.resumed": "active",
                "goal.set": "active",
            }.get(kind, "active")
        self.session_goal = {
            # The record's own fields are kept where the event carries them and
            # filled from what we had otherwise: the *state* is the news, and a
            # segment that lost its start time would drop its elapsed counter.
            **self.session_goal,
            "condition": condition or self.session_goal.get("condition", ""),
            "state": state,
        }
        for key in ("created_at", "updated_at", "attempts"):
            if payload.get(key) is not None:
                self.session_goal[key] = payload[key]

    def set_goal(self, goal: dict | None) -> None:
        """Public: a page publishes the goal it read for this session (BG-26)."""
        self.session_goal = dict(goal or {})

    # ── wheel scrolling (CMD-42) ─────────────────────────────────────────────

    def scroll_speed_setting(self) -> ScrollSpeed:
        """The wheel multiplier and acceleration in force."""
        return self.scroll_speed.clamped()

    def apply_scroll_speed(self, value: ScrollSpeed) -> None:
        """Adopt *value* and persist it, so the choice survives a restart.

        Persisted here rather than in the daemon: this is a display preference,
        and two clients on two terminals may want different ones. A write that
        fails is reported but kept in memory — refusing to scroll differently
        because a config file is read-only would be the worse half of the
        trade.
        """
        self.scroll_speed = value.clamped()
        self._scroll_streak = 0
        self._scroll_at = 0.0
        try:
            from agt.config.writer import write_ui_setting

            write_ui_setting("scroll_speed", self.scroll_speed.speed)
            write_ui_setting("scroll_acceleration", self.scroll_speed.acceleration)
        except OSError as exc:
            self._notify("warning", f"scroll speed kept for this run only: {exc}")

    def open_scroll_speed_dialog(self) -> bool:
        """Push the ``/scroll-speed`` dialog (CMD-42)."""
        from agt.tui.components.scroll_speed_dialog import ScrollSpeedDialog, describe

        def chosen(value: ScrollSpeed) -> None:
            self.apply_scroll_speed(value)
            # The dialog closes on save, so without this the screen returns to
            # the transcript with no sign of what was written — and the setting
            # only shows itself the next time someone scrolls.
            self._notify("success", f"scroll speed: {describe(self.scroll_speed_setting())}")

        try:
            self.push_screen(
                construct(
                    "tui.scroll_speed_dialog", ScrollSpeedDialog, self.scroll_speed_setting(), on_done=chosen
                )
            )
        except Exception:  # pragma: no cover - no screen stack in a headless test
            return False
        return True

    def on_mouse_scroll_down(self, event) -> None:
        """One wheel notch down, accelerated when the notches come fast."""
        self._scroll_by(1, event)

    def on_mouse_scroll_up(self, event) -> None:
        """One wheel notch up, accelerated when the notches come fast."""
        self._scroll_by(-1, event)

    def _now(self) -> float:
        """The app's own clock, so a test can pin it without touching the stdlib.

        Patching ``time.monotonic`` at module level would freeze every timer in
        Textual along with the wheel's — so the seam is here, one method for the
        one measurement that has to be deterministic to be testable.
        """
        return time.monotonic()

    def _scroll_by(self, direction: int, event) -> None:
        """Set how far this notch scrolls, then let Textual deliver it.

        The hook is ``on_event``, not ``on_mouse_scroll_down``: the driver posts
        the wheel to the app, and :meth:`App.on_event` forwards a mouse event to
        the screen *without* running message handlers on the app — so a handler
        named after the message would never run. Here it does run, before the
        forwarding that lets the widget under the pointer scroll itself.

        Rows are applied through ``scroll_sensitivity_y``, Textual's own
        "rows per notch" knob, rather than by calling ``scroll_down(speed=…)``:
        that ``speed`` is the *animation* speed, so passing a row count to it
        would have set nothing and animated the rest at a nonsense rate.

        Ctrl and Shift turn the wheel into a horizontal scroll (TERM-05), which
        this multiplier does not speak to; those notches keep the terminal's own
        rate rather than being scaled by a vertical setting.
        """
        if getattr(event, "ctrl", False) or getattr(event, "shift", False):
            return
        now = self._now()
        since = now - self._scroll_at if self._scroll_at else None
        speed = self.scroll_speed_setting()
        rows = rows_for_notch(
            speed.speed,
            streak=self._scroll_streak,
            since_last=since,
            acceleration=speed.acceleration,
        )
        self._scroll_streak = streak_after(self._scroll_streak, since)
        self._scroll_at = now
        # The direction is carried by which event the driver sent; sensitivity
        # is a magnitude, so it needs no sign here.
        self.scroll_sensitivity_y = float(rows)

    async def on_event(self, event) -> None:
        """Scale the wheel before forwarding it (CMD-42), and offer keys to plugins.

        Only the two wheel events and, when a plugin filters or binds them, key
        presses are intercepted; everything else goes straight through, so this
        hook stays cheaper than the dispatch it wraps.
        """
        if isinstance(event, Key) and not event.is_forwarded:
            event = self._filtered_key(event)
            if event is None or await self.shell.press(event):
                return
        if isinstance(event, (MouseScrollDown, MouseScrollUp)):
            self._scroll_by(1 if isinstance(event, MouseScrollDown) else -1, event)
        await super().on_event(event)

    def _filtered_key(self, event: Key) -> Key | None:
        """*event* after the plugins' ``tui.key`` filters; ``None`` to ignore it."""
        if not points.has("filter", KEY):
            return event
        try:
            key = points.apply(KEY, event.key, app=self, event=event)
        except PluginVeto:
            return None
        if not key or key == event.key:
            return event if key else None
        from textual.keys import _character_to_key

        return Key(_character_to_key(key), key) if len(key) == 1 else Key(key, None)

    async def action_plugin_key(self, scope: str, key: str) -> None:
        """Run the function a plugin bound to *key* (``tui.keys``)."""
        await self.shell.run_key(scope, key)

    async def action_composer_key(self, key: str) -> None:
        """Do what *key* does in the composer, whatever key was really pressed."""
        composer = self._focused_composer()
        if composer is not None:
            await composer._area._on_key(Key(key, None))

    async def _process_messages(self, *args: Any, **kwargs: Any) -> None:
        # Textual leaves `_task` unset for an app that was not started by a test.
        self.own_task = asyncio.current_task()
        await super()._process_messages(*args, **kwargs)

    async def _process_messages_loop(self) -> None:
        self.looping = self.was_up = True
        try:
            await super()._process_messages_loop()
        finally:
            self.looping = False

    def _handle_exception(self, error: Exception) -> None:
        """End the app on an unhandled exception, unless it is a plugin's own."""
        cause = cause_of(error)
        if isinstance(cause, UnknownPage):
            # A command or a key for a page whose plugin has gone.
            self._notify("warning", str(cause.args[0]))
            return
        if self.shell.absorb(error):
            return
        owner = plugin_of(error)
        if owner is None:
            super()._handle_exception(error)
            return
        # As Textual ends the app, but without its traceback: `run_tui` says it.
        self.plugin_failure = self.plugin_failure or (owner, cause)
        self._return_code = 1
        if self._exception is None:
            self._exception = error
            self._exception_event.set()
        self._close_messages_no_wait()

    def turn_running(self) -> bool:
        """Whether a turn is in flight in the session on screen (CMD-51).

        Read from the same folded status the footer draws, so "busy" means the
        same thing to the command gate as to the ``esc to interrupt`` hint. A
        page with no session is never busy: there is nothing for a command to
        wait for.
        """
        session_id = self.current_session_id
        if not session_id:
            return False
        # The session's own agents, as the store has them: ``running`` (and the
        # two states a turn can block in) is what "a turn is in flight" means,
        # and ``idle`` is not it — an idle agent is live but has nothing to
        # wait for. The daemon-wide count would make one session's turn block
        # another session's commands.
        for agent in self.state.agents.values():
            if str(agent.get("session_id") or "") != session_id:
                continue
            if str(agent.get("status") or "").casefold() in _WORKING_AGENT_STATUSES:
                return True
        return False

    def live_agent_count(self) -> int:
        """How many agents other than the root are working for this session.

        Claude Code's footer says ``← N agents``: the count of live sub-agents,
        not every agent row. It reads the store the pages keep fed, so nothing
        is polled twice.
        """
        session_id = self.current_session_id
        if not session_id:
            return 0
        live = 0
        for agent in self.state.agents.values():
            if agent.get("session_id") != session_id:
                continue
            if agent.get("parent_id") is None:
                continue
            if str(agent.get("status") or "").casefold() in ACTIVE_STATUSES:
                live += 1
        return live

    def _redraw_status(self) -> None:
        """Repaint the status dock of the visible screen (every page carries one)."""
        screens = [*self.screen_stack]
        for screen in screens:
            bars = screen.query(StatusBar)
            for bar in bars:
                try:
                    bar.model = self._status()
                    bar.model.notice = self.state.notice.message if self.state.notice else ""
                    bar.redraw()
                except Exception:
                    continue
            rows = screen.query("#notice-row")
            for row in rows:
                if not isinstance(row, Static):
                    continue
                try:
                    notice = self.state.notice
                    if notice is None:
                        row.update(Text(""))
                        # Collapse the row: the reference has nothing between
                        # the composer's bottom edge and the footer.
                        row.styles.height = 0
                    else:
                        from agt.tui.notice import Notice as NoticeLine
                        from agt.tui.notice import severity_of

                        row.styles.height = "auto"
                        row.update(
                            NoticeLine(
                                severity_of(notice.severity), notice.message
                            ).render(self.size.width)
                        )
                except Exception:
                    continue

    # ── the terminal itself ──────────────────────────────────────────────────

    def _write_terminal(self, sequence: str) -> None:
        """Write a raw sequence, ignoring a terminal that has already gone."""
        driver = getattr(self, "_driver", None)
        if driver is None:
            return
        sequence = points.apply(TERMINAL, sequence, app=self)
        if not sequence:
            return
        try:
            driver.write(sequence)
        except Exception:  # teardown, or a headless run
            logger.debug("terminal write skipped", exc_info=True)

    def _install_title(self, title: str) -> None:
        """Name the tab ``agt`` and remember what to put back on exit (TERM-14)."""
        self._entered_title = title
        self.set_title(title)

    def set_title(self, title: str) -> None:
        """Set the tab title, with the session's name when there is one.

        Claude Code names the tab after the session so a row of terminals says
        which is which. The *sub title* is the session title and the *title* is
        ``agt``; a terminal tab shows both, and the hub shows its own count.
        """
        self.title = title
        self._write_terminal(set_title(self.format_window_title()))

    def format_window_title(self) -> str:
        """The tab's title, after the plugins' ``tui.window_title`` filters."""
        return points.apply(WINDOW_TITLE, self._window_title(), app=self) or ""

    def _window_title(self) -> str:
        """``agt · <session title>``, or the hub's ``N need you · agt agents``.

        The hub's wording is Claude Code's (TERM-14): a count of the approvals
        waiting, which is the only number that means "come back to this tab".
        """
        page = getattr(self, "_title_page", "")
        if not page:
            try:
                page = getattr(self.screen, "page_name", "")
            except Exception:  # no screen on the stack yet (app not mounted)
                page = ""
        if page == "hub":
            waiting = len(self.state.approvals)
            if waiting:
                return f"{waiting} need you {glyphs().sep} agt agents"
            return "agt agents"
        return f"agt {glyphs().sep} {self.title}" if self.title and self.title != "agt" else "agt"

    def set_session_title(self, title: str) -> None:
        """Name the tab after the session the user is looking at."""
        self.title = title or "agt"
        self._write_terminal(set_title(self.format_window_title()))

    def restore_terminal(self) -> None:
        """Put the terminal back: title, focus reporting and progress (TERM-20).

        Textual restores raw mode, the alternate screen, mouse and bracketed
        paste on a normal exit; what it does not know about is everything *agt*
        set - the tab title, focus reporting, the tab's progress indicator -
        plus the two paths where Textual never gets to run at all (a signal, an
        unhandled exception). All of them funnel through here, and every
        sequence is idempotent, so being called twice costs two escape
        sequences and nothing else.
        """
        self._progress_drawn = False
        self._entered_title = None
        self._restored = True
        self._write_terminal(restore_sequences())

    def _restore_before_child(self) -> None:
        """Hand the terminal over clean (``$EDITOR``, a suspend, a child).

        A child process inherits the window, so the title agt set and the
        progress bar it started would belong to the child while it runs.
        """
        self.restore_terminal()

    def _reclaim_terminal(self) -> None:
        """Take the terminal back after a child process has finished.

        The counterpart of :meth:`_restore_before_child`: focus reporting and
        the tab title go back on, so a returned-from editor run leaves the
        frame exactly as it was found.
        """
        self._write_terminal(focus_sequence(True))
        self._install_title(self.title or "agt")

    def panic(self, *renderables) -> None:  # type: ignore[override]
        """Show the error on a restored terminal (TERM-20).

        Textual's default panic leaves agt's title and progress indicator
        behind, so the traceback is read in a tab that still says
        ``agt · fix the parser``. Restoring first means the user gets their
        shell back even when agt crashed.
        """
        self.restore_terminal()
        super().panic(*renderables)

    def action_redraw(self) -> None:
        """Ctrl+L: clear the screen and repaint from scratch (TERM-12).

        A terminal that has been resized, resynced or scribbled on can leave
        debris no ordinary refresh removes. Claude Code binds Ctrl+L as the
        user's escape hatch, so agt writes the clear-and-home sequence and
        refreshes the screen; the next frame draws everything again.
        """
        self._write_terminal(FORCE_REDRAW)
        self.refresh(repaint=True, layout=True)
        self._notify("info", "redrawn")

    def action_suspend(self) -> None:
        """Ctrl+Z: hand the terminal to the shell, repaint when we come back."""
        if not self.can_suspend:
            return
        # The shell owns the terminal while we are stopped, so nothing agt set
        # may stay on it (TERM-20), and the signal handlers are off for the same
        # window so a signal here cannot draw into the shell's screen.
        self._restore_before_child()
        try:
            with self._signal_restorer.suspended(), self.suspend():
                import signal as _signal

                _signal.raise_signal(_signal.SIGTSTP)
        except Exception:
            self._notify("warning", "this terminal cannot be suspended")
            self._reclaim_terminal()
            return
        # ``SIGCONT``: Textual resumes application mode and refreshes; a full
        # repaint is what Claude Code does, because the shell may have scrolled.
        self._reclaim_terminal()
        self.refresh(repaint=True, layout=True)

    def watch_work(self, running: bool) -> None:
        """Track whether a turn runs, for the tab's progress indicator (TERM-15)."""
        if not self.show_progress:
            return
        if running:
            if self._progress_drawn:
                return
            self._progress_drawn = True
            self._write_terminal(progress_sequence(running=True))
        else:
            self.clear_progress()

    def clear_progress(self) -> None:
        """Remove the tab's progress indicator, if one is showing."""
        if not self._progress_drawn:
            return
        self._progress_drawn = False
        self._write_terminal(progress_sequence(running=False))

    def on_app_focus(self, event) -> None:
        """The terminal has focus again: resume animation (TERM-18)."""
        self.focused_terminal = True
        self.animations_stopped = False

    def on_app_blur(self, event) -> None:
        """Focus left: after 2 s the decorative animation stops (TERM-18).

        Claude Code freezes the spinner rather than continuing to repaint a
        window nobody is looking at; the freeze keeps the frame number still,
        so every animation derived from it stops without a second switch.
        """
        self.focused_terminal = False
        if not self.is_running:
            return
        self.set_timer(2.0, self._freeze_animation)

    def _freeze_animation(self) -> None:
        """Stop advancing the spinner frame while the window is blurred."""
        if not self.focused_terminal:
            self.animations_stopped = True

    # ── notices ──────────────────────────────────────────────────────────────

    def _notify(self, severity: str, message: str) -> None:
        """Show *message* under the status row for a few seconds."""
        try:
            points.call(NOTICE, self._post_notice, severity, message)
        except Exception as exc:
            # Anything may report a notice, so a plugin's handler that fails
            # must not make its caller fail too.
            if not isinstance(exc, PluginVeto):
                logger.warning("notice handler failed", exc_info=True)
                self._post_notice(severity, message)

    def _post_notice(self, severity: str, message: str) -> None:
        self.state.notice = Notice(severity, message, created=time.monotonic())
        self._notice_deadline = time.monotonic() + TIMINGS["notice"]
        self._redraw_status()

    # ── composer toasts ──────────────────────────────────────────────────────

    def show_toast(self, text: str, *, seconds: float | None = None) -> None:
        """Put *text* on the footer's right side (``draft stashed``).

        Claude Code's toasts live on the footer row, one at a time, a newer one
        replacing the current one (``tui-design.md`` §2.1). ``seconds=None``
        means "until the next key", which the composer clears by calling
        :meth:`clear_toast`.
        """
        try:
            points.call(TOAST, self._post_toast, text, seconds)
        except Exception as exc:
            if not isinstance(exc, PluginVeto):
                logger.warning("toast handler failed", exc_info=True)
                self._post_toast(text, seconds)

    def _post_toast(self, text: str, seconds: float | None = None) -> None:
        self._toast = text
        self._toast_deadline = 0.0 if seconds is None else time.monotonic() + seconds
        self._redraw_status()

    def clear_toast(self) -> None:
        """Retire the current toast (the next key arrived)."""
        if not self._toast:
            return
        self._toast = ""
        self._toast_deadline = 0.0
        self._redraw_status()

    def active_toast(self) -> str:
        """The toast to draw, honouring its own deadline."""
        if not self._toast:
            return ""
        if self._toast_deadline and time.monotonic() >= self._toast_deadline:
            return ""
        return self._toast

    def notify(  # type: ignore[override]
        self,
        message,
        *,
        title: str = "",
        severity: str = "information",
        timeout: float | None = None,
        markup: bool = True,
    ) -> None:
        """Report *message* without a toast: the notice row is the TUI's one channel.

        Textual's floating toasts would sit over the transcript; the reference
        TUI keeps every message in the frame, so they are folded into the
        notice row instead.
        """
        mapped = {
            "information": "info",
            "warning": "warning",
            "error": "error",
        }.get(str(severity), "info")
        text = str(message)
        try:
            self._notify(mapped, text)
        except Exception:
            logger.debug("notice skipped during teardown", exc_info=True)

    def _on_connection_change(self, connected: bool) -> None:
        """Track the connection; say nothing about a *successful* connect.

        OpenCode's frame carries no "connected" chip, so a healthy start is
        silent. Losing the runtime is another matter: the transcript stops
        moving and the user needs to know why, so that one still reports.
        """
        self.state.connected = connected
        if not connected:
            self._notify("warning", "runtime disconnected")
        self._redraw_status()
    async def _on_runtime_event(self, envelope: dict) -> None:
        self.call_next(self._dispatch_event, envelope)

    async def _dispatch_event(self, envelope: dict) -> None:
        from agt.tui.components.notifications import notify_runtime_event

        try:
            if points.has("filter", EVENT):
                envelope = await points.apply_async(EVENT, envelope, app=self)
                if envelope is None:
                    return
            notify_runtime_event(self, envelope, self.state.notifications_enabled)
            self._track_mode(envelope)
            self._track_model(envelope)
            self._track_goal(envelope)
            screen = self.screen
            handler = getattr(screen, "on_runtime_event", None)
            if callable(handler):
                await handler(envelope)
            self._redraw_status()
        except Exception as exc:
            if not self.shell.absorb(exc):
                logger.debug("event dispatch skipped during teardown", exc_info=True)

    # ── commands ─────────────────────────────────────────────────────────────

    async def run_slash_command(self, command: str) -> None:
        """Execute a composer slash command (PRD 15.3).

        A command is settled here — navigating, toggling or running one of
        :class:`~agt.tui.command_actions.CommandActions`' handlers — and is never
        forwarded to an agent as chat. The vocabulary lives in
        :mod:`agt.tui.commands` and the behaviour in
        :mod:`agt.tui.command_actions`, so the palette, the help surface and the
        composer's menu cannot drift apart from what actually runs.
        """
        try:
            await points.call(COMMAND_RUN, type(self)._settle_command, self, command)
        except PluginVeto as veto:
            self._notify("warning", str(veto) or f"{command.split(' ')[0]} was refused by a plugin")
        except Exception as exc:
            # A plugin's around handler, or a page of a plugin that fails or has
            # gone. agt's own handlers report their failures.
            if not (points.has("around", COMMAND_RUN) or isinstance(exc, UnknownPage) or plugin_of(exc)):
                raise
            logger.warning("slash command %s failed", command, exc_info=True)
            self._notify("error", f"{command.split(' ')[0]}: {exc}")

    async def _settle_command(self, command: str) -> None:
        name = command.lstrip("/").split(" ")[0].strip().lower()
        # A hidden alias is still the command it stands for (CMD-23):
        # ``/bashes`` must open the tasks page exactly as ``/tasks`` does, and
        # resolving only inside the action handlers left it as "unknown".
        name = resolve_command_name(name)
        actions = build("tui.command_actions", CommandActions, self)
        page = NAVIGATION.get(name)
        # A command with a handler keeps it even when it also names a page
        # (/agents scopes its page to this session), so handlers win.
        if page and not actions.handles(name):
            navigator = self.navigator
            assert navigator is not None  # the app is running when a command is
            await navigator.navigate(page)
            return
        await actions.run(CommandInfo("action", name, argument=argument_of(command)))

    def action_help(self) -> None:
        """``?`` opens the help modal the footer advertises."""
        self.show_help()

    def show_help(self) -> None:
        """Open OpenCode's help modal: two lines pointing at the palette."""
        self.push_screen(construct("tui.help_dialog", HelpDialog, self))

    def action_palette(self) -> None:
        self.push_screen(construct("tui.command_palette", CommandPalette, self))

    def action_quit_confirm(self) -> None:
        """Ctrl+C once arms quitting, twice within a moment exits.

        A single Ctrl+C is the reflex for "stop what you are doing", and in a
        TUI that keeps agents running in the background, exiting on it would be
        a trap. The first press arms a short window and says so in the notice
        row; a second press inside it quits. The runtime keeps running either
        way, so nothing on the daemon side is affected (PRD 8.2).
        """
        now = time.monotonic()
        if now < self._quit_armed_until and self._quit_armed:
            self.exit()
            return
        self._quit_armed = True
        self._quit_armed_until = now + TIMINGS["quit_confirm"]
        self._notify("warning", "Press Ctrl-C again to exit")

    def action_quit_confirm_d(self) -> None:
        """Ctrl+D exits only after a second press in the confirmation window."""
        now = time.monotonic()
        if now < self._ctrl_d_armed_until:
            self.exit()
            return
        self._ctrl_d_armed_until = now + TIMINGS["quit_confirm"]
        self._notify("warning", "Press Ctrl-D again to exit")

    def action_interrupt(self) -> None:
        """Esc: interrupt the running turn."""
        self.composer_interrupt("escape")

    def action_cycle_mode(self) -> None:
        self.cycle_permission_mode()

    def action_goto(self, page: str) -> None:
        navigator = self.navigator
        assert navigator is not None  # the app is running when a key arrives
        self.run_worker(navigator.navigate(page), exclusive=False)

    # ── Claude Code keys ─────────────────────────────────────────────────────
    def composer_interrupt(self, key: str) -> None:
        """Esc interrupts the turn; Ctrl+C clears the draft, then exits.

        Claude Code's ladder, in order: while a turn runs, both keys stop it;
        with an idle composer, Esc does nothing to the draft and Ctrl+C clears
        it, and a second Ctrl+C exits. The runtime itself keeps running either
        way, so nothing on the daemon side is affected (PRD 8.2).
        """
        composer = self._focused_composer()
        running = self._turn_is_running()
        if running:
            self.request_interrupt(self.current_session_id)
            return
        if key == "escape":
            return
        # Ctrl+C on an idle session: clear the draft, then arm the exit.
        if composer is not None and composer.text.strip():
            composer.set_text("")
            self._quit_armed = False
            self._notify("info", "draft cleared · press ctrl+c again to exit")
            return
        self.action_quit_confirm()

    def cycle_permission_mode(self) -> None:
        """Shift+Tab: advance the session's permission mode."""
        session_id = self.current_session_id
        if not session_id:
            self._notify("warning", "no session to change mode for")
            return

        async def run() -> None:
            runtime = self.runtime
            assert runtime is not None  # the app is running when a key arrives
            try:
                result = await runtime.request(
                    "session.mode.cycle",
                    {"session_id": session_id, "allow_bypass": True},
                )
            except Exception as exc:  # the daemon explains refusals
                self._notify("error", f"mode: {exc}")
                return
            self.permission_mode = str(result["mode"])
            self._redraw_status()

        self.run_worker(run(), exclusive=False)

    # ── the clipboard (TERM-07) ──────────────────────────────────────────────

    def action_copy_selection(self) -> None:
        """``Ctrl+Shift+C``: copy what the mouse has selected.

        Three routes, tried in the order that actually reaches a clipboard
        (TERM-07): the platform helper (``pbcopy``/``wl-copy``/``xclip``/
        ``xsel``), the tmux buffer when running inside tmux, and OSC 52 as the
        last resort - which is the only one that works over ssh and the only
        one a terminal may ignore. When nothing is selected the key says so
        rather than silently doing nothing.
        """
        selected = ""
        try:
            selected = self.screen.get_selected_text() or ""
        except Exception:
            selected = ""
        if not selected.strip():
            self._notify("info", "nothing selected")
            return
        self._copy_with_fallback(selected)

    def _copy_with_fallback(self, text: str) -> None:
        """Copy *text* down the three routes and report which one worked."""
        ok, message = copy_to_clipboard(text)
        if ok:
            self._notify("success", message)
            return
        buffer = copy_to_tmux_buffer(text)
        if buffer.ok:
            self._notify("success", buffer.message)
            return
        # OSC 52 is last: it is the route that survives ssh, and the only one
        # still available when no helper and no tmux exist.
        try:
            self.copy_to_clipboard(text)
        except Exception:  # pragma: no cover - a driver that has gone away
            self._notify("warning", message)
            return
        self._notify("success", f"copied {len(text):,} characters (OSC 52)")

    def on_selection_updated(self, event) -> None:
        """Copy on release: the selection *ending* is the user's cue.

        Claude Code copies what the mouse selected as soon as the drag ends
        (TERM-07, "copy on select"). Doing it here rather than on a key keeps
        the drag itself the gesture, while ``Ctrl+Shift+C`` stays available for
        a second copy.
        """
        if getattr(event, "selection", None) is None:
            return
        try:
            selecting = bool(self.screen._selecting)
        except Exception:
            selecting = False
        if selecting:
            return
        try:
            selected = self.screen.get_selected_text() or ""
        except Exception:
            return
        if selected.strip() and selected != self._last_copied:
            self._last_copied = selected
            self._copy_with_fallback(selected)

    def handle_global_key(self, key: str) -> None:
        """Route a global key the composer forwarded to the right action."""
        if key == "ctrl+o":
            self.action_toggle_transcript()
        elif key == "ctrl+t":
            self.action_toggle_todos()
        elif key == "ctrl+r":
            self.action_history_search()
        elif key == "ctrl+g":
            self.action_edit_prompt()
        elif key == "alt+p":
            self.action_model_picker()
        elif key == "ctrl+shift+c":
            self.action_copy_selection()
        else:  # pragma: no cover - the composer only forwards the five above
            return

    def action_toggle_transcript(self) -> None:
        """Ctrl+O: detailed transcript (every tool call and result)."""
        self.detailed_transcript = not self.detailed_transcript
        self._notify(
            "info",
            "transcript: detailed" if self.detailed_transcript else "transcript: compact",
        )
        refresh = getattr(self.screen, "refresh_transcript", None)
        if refresh is not None:
            refresh()

    def action_toggle_todos(self) -> None:
        """Ctrl+T: show the session's todo checklist."""
        session_id = self.current_session_id
        if not session_id:
            self._notify("warning", "no session to show todos for")
            return

        async def run() -> None:
            runtime = self.runtime
            assert runtime is not None  # the app is running when a key arrives
            try:
                result = await runtime.request("todos.get", {"session_id": session_id})
            except Exception as exc:
                self._notify("error", f"todos: {exc}")
                return
            todos = result.get("todos") or []
            if not todos:
                self._notify("info", "No todos yet")
                return
            done = sum(1 for item in todos if item.get("status") == "completed")
            active = next(
                (item for item in todos if item.get("status") == "in_progress"), None
            )
            if active is not None:
                label = active.get("active_form") or active.get("subject") or ""
                self._notify("info", f"Todos {done}/{len(todos)} · {label}")
            else:
                self._notify("info", f"Todos {done}/{len(todos)}")

        self.run_worker(run(), exclusive=False)

    def action_history_search(self) -> None:
        """Ctrl+R: search prompt history."""
        composer = self._focused_composer()
        if composer is None:
            return
        search = getattr(composer, "open_history_search", None)
        if search is None:  # pragma: no cover - composer always has it
            self._notify("info", "history search is unavailable here")
            return
        search()

    def action_edit_prompt(self) -> None:
        """Ctrl+G: edit the draft in ``$EDITOR``."""
        composer = self._focused_composer()
        if composer is None:
            return
        self.run_worker(self._edit_in_editor(composer), exclusive=False)

    async def _edit_in_editor(self, composer) -> None:
        import os
        import subprocess
        import tempfile

        editor = os.environ.get("VISUAL") or os.environ.get("EDITOR")
        draft = composer.text
        if not editor:
            self._notify("error", "set $EDITOR to edit the prompt externally")
            return
        with tempfile.NamedTemporaryFile(
            "w", suffix=".md", prefix="agt-prompt-", delete=False, encoding="utf-8"
        ) as handle:
            handle.write(draft)
            path = handle.name
        try:
            # The editor owns the terminal: agt's title and progress indicator
            # are taken off before the child starts and put back by the
            # app-mode resume (TERM-20).
            self._restore_before_child()
            with self._signal_restorer.suspended(), self.suspend():
                subprocess.run([*editor.split(), path], check=False)
            self._reclaim_terminal()
            with open(path, encoding="utf-8") as read:
                composer.set_text(read.read().rstrip("\n"))
            self._notify("info", "prompt loaded from $EDITOR")
        except OSError as exc:
            self._notify("error", f"editor failed: {exc}")
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass

    def action_model_picker(self) -> None:
        """Alt+P: the model picker (CMD-06)."""
        self.open_model_picker()

    def open_model_picker(self, session_id: str | None = None) -> bool:
        """Push the ``/model`` picker over the daemon's catalogue (CMD-06).

        Returns ``True`` when the screen was pushed, so a caller that has a
        non-screen fallback (``/model`` on a headless app) can tell. The picker
        asks the daemon for the catalogue itself; Alt+P and ``/model`` therefore
        open exactly the same screen.
        """
        from agt.tui.components.model_picker import ModelPicker

        session = session_id if session_id is not None else (self.current_session_id or "")

        def _done(result: dict | None) -> None:
            if result is None:
                return
            severity = "error" if result.get("error") else ("success" if result.get("changed") else "info")
            message = str(result.get("message") or "")
            if message:
                self._notify(severity, message)
            if result.get("changed"):
                refresh = getattr(self.screen, "refresh_data", None)
                if callable(refresh):
                    self.run_worker(refresh(), exclusive=False)

        try:
            self.push_screen(
                construct(
                    "tui.model_picker", ModelPicker, self.runtime, session_id=session or None, on_done=_done
                )
            )
        except Exception:  # pragma: no cover - no screen stack in a headless test
            return False
        return True

    async def _open_models_page(self) -> None:
        from agt.tui.command_actions import CommandActions

        actions = build("tui.command_actions", CommandActions, self)
        await actions.run(CommandInfo("action", "model", argument=""))

    def _focused_composer(self):
        """The composer of the current page, when it has one."""
        return getattr(self.screen, "composer", None)

    def _turn_is_running(self) -> bool:
        # ``turn_running`` is a method: booleans of the bound method itself
        # were always true, so Esc/Ctrl+C never cleared the draft.
        return self.turn_running()

    def exit_line(self) -> str:
        """What to print once the terminal is restored (LAUNCH-13, CMD-03).

        Claude Code leaves one line naming the way back in:
        ``Resume this session with: claude --model <m> --resume <id>``. agt
        detaches rather than stopping the session, so the same line is the
        whole truth here too, with ``(still running)`` when a turn was active
        at exit (the turn keeps going in the daemon).

        Empty when no session was open: there is nothing to resume, and a
        made-up id would be worse than no line.
        """
        return points.apply(EXIT_LINE, self._exit_line(), app=self) or ""

    def _exit_line(self) -> str:
        session_id = self.current_session_id
        if not session_id:
            return ""
        line = f"Resume this session with: agt --resume {session_id}"
        if self._turn_is_running():
            line += " (still running)"
        return line

    def request_interrupt(self, session_id: str | None) -> None:
        """Ask the daemon to interrupt the running turn (Esc)."""
        if not session_id:
            return

        async def run() -> None:
            runtime = self.runtime
            assert runtime is not None  # the app is running when a key arrives
            try:
                await runtime.request("turn.cancel", {"session_id": session_id})
                self._notify("info", "Interrupted · What should the agent do instead?")
            except Exception as exc:  # pragma: no cover - daemon refusal
                self._notify("error", f"interrupt failed: {exc}")

        self.run_worker(run(), exclusive=False)

    def action_toggle_theme(self) -> None:
        """Switch between the dark and the light built-in themes (f10)."""
        name = "light" if not current_theme().light else "dark"
        try:
            theme = load_theme(name)
        except Exception:
            return
        use_theme(theme)
        self._notify("info", f"theme: {name}")

    # ── lifecycle ────────────────────────────────────────────────────────────

    async def _shutdown(self) -> None:
        try:
            await super()._shutdown()
        except Exception as exc:
            if plugin_of(exc) is not None:
                # A replacement's `on_unmount` runs before agt's, and stopped it.
                await AgtApp.on_unmount(self)
                if self._driver is not None:
                    self._driver.close()
            raise

    async def on_unmount(self) -> None:
        """Closing the TUI never stops the runtime (PRD section 3.4)."""
        # Put the terminal back before the driver tears down: title, focus
        # reporting and the tab's progress indicator (TERM-20). The signal
        # handlers go too, so a later SIGTERM in the same process is not this
        # app's business any more.
        self._signal_restorer.uninstall()
        self.restore_terminal()
        self.shell.stop()
        await self.shell.emit(UNMOUNTED)
        if self._spin_timer is not None:
            self._spin_timer.stop()
            self._spin_timer = None
        try:
            self._unsubscribe_theme()
        except Exception:
            pass
        if self.runtime is not None:
            await self.runtime.close()
        self.runtime = None


#: Every declared binding, so a plugin can read, move or remove any of them.
KEYS.set_base(
    {
        **declared("app", AgtApp),
        **{
            f"composer:{key}": KeyBinding(f"app.composer_key({key!r})", what)
            for key, what in COMPOSER_KEYS.items()
        },
        **{
            name: binding
            for page, page_cls in PAGES.items()
            if isinstance(page_cls, type)
            for name, binding in declared(page, page_cls).items()
        },
    }
)


@contextmanager
def _off_the_terminal() -> Generator[None]:
    """Keep the log of plugin failures from a terminal nothing else was told to log to.

    Python prints warnings nobody handles on stderr, tracebacks included. What
    fails in here the user is told in a notice or in one line.
    """
    log = logging.getLogger("agt.plugins.host")
    if log.hasHandlers():
        yield
        return
    silent = logging.NullHandler()
    log.addHandler(silent)
    try:
        yield
    finally:
        log.removeHandler(silent)


def run_tui(
    socket_path: str,
    default_page: str = "home",
    *,
    theme_name: str = "dark",
    progress: bool = True,
    motion: str = "full",
    glyphs_setting: str = "auto",
    scroll_speed: int = DEFAULT_SPEED,
    scroll_acceleration: bool = True,
    endpoint=None,
    show_turn_duration: bool = True,
    syntax_highlighting: bool = True,
    prompt_suggestions: bool = True,
    spell_check: bool = False,
    checker: str = "",
    resume_session: str | None = None,
) -> int:
    """Blocking entry point for the TUI (used by ``agt attach`` and default ``agt``)."""

    def make() -> AgtApp:
        app = build(
            "tui.app",
            AgtApp,
            socket_path,
            default_page=default_page,
            theme_name=theme_name,
            start_session=resume_session is None,
            motion=motion,
            glyphs_setting=glyphs_setting,
            scroll_speed=scroll_speed,
            scroll_acceleration=scroll_acceleration,
            endpoint=endpoint,
            resume_session=resume_session,
        )
        # ``ui.progress = false`` turns the tab's OSC 9;4 indicator off (TERM-15);
        # it is read here so the setting is honoured without the app reading config.
        app.show_progress = progress
        # ``ui.show_turn_duration`` is Claude Code's ``showTurnDuration`` (REND-13):
        # the closing ``✻ Worked for 2s`` line. Same rule — the app never reads a
        # config file, the launcher hands it what the file said.
        app.show_turn_duration = show_turn_duration
        app.syntax_highlighting = syntax_highlighting
        app.prompt_suggestions = prompt_suggestions
        # ``ui.spell_check`` is the reference's external-checker spell check
        # (COMP-25), off by default there and here: the check costs a subprocess per
        # new word, so a user who has not asked for it should not pay for it.
        app.spell_check = spell_check
        app.checker = checker
        return app

    said = ""
    while True:
        with _off_the_terminal():
            app = make()
        if said:
            app._launch_notices.append(said)
        failure = None
        try:
            app.run()
        except Exception as exc:
            owner = plugin_of(exc)
            if owner is None:
                raise
            failure = owner, exc
        failure = failure or getattr(app, "plugin_failure", None)
        if failure is None:
            break
        owner, cause = failure
        with _off_the_terminal():
            host.report(owner, "tui.app", cause)
        said = f"plugin {owner} failed: {reason(cause)}"
        # Before the first frame agt can start again without that plugin.
        if getattr(app, "was_up", False) or not host.unload(owner):
            print(f"agt: {said} · to start without plugins: agt --no-plugins", file=sys.stderr)
            return 1
        said += " · the TUI runs without it (/plugin)"
    # The exit line is printed only after Textual has restored the terminal
    # (LAUNCH-13): written while the alternate screen is up it would be erased
    # with it. It names the session the user just detached from, not the daemon.
    line = app.exit_line()
    if line:
        print(line)
    return 0
