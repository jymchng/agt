"""What plugins add to the running app: widgets, CSS, timers, and its key table.

:class:`Shell` belongs to one :class:`~agt.tui.app.AgtApp`. It lays the plugin
tables over the app when it starts and again whenever one changes, so a plugin
that is unloaded or reloaded takes its widgets and timers with it.

It is also where a plugin's failure stops. Textual ends the app on any unhandled
exception; :meth:`Shell.absorb` keeps the ones a plugin's own code raised to that
plugin's screen or widget, and puts agt's own where the plugin's had replaced it.
"""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections.abc import Callable, Mapping
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any
from weakref import WeakSet

from textual.containers import Vertical
from textual.css.stylesheet import Stylesheet, StylesheetParseError
from textual.screen import Screen
from textual.widget import Widget
from textual.widgets import Static

from agt.plugins import PluginVeto, host, points, registry
from agt.tui.keys import EMPTY_PROMPT_KEYS, KEYS, apply_keys, scope_of, touched

if TYPE_CHECKING:
    from agt.tui.app import AgtApp

__all__ = ["CSS", "SLOTS", "SLOT_NAMES", "TIMERS", "Outlives", "Shell", "cause_of", "failed_widget", "plugin_of"]

logger = logging.getLogger(__name__)

SLOTS = registry(
    "tui.slots", {}, "Widgets on every page: name -> {'slot', 'widget', 'pages'}; widget is factory(app) or text."
)
CSS = registry("tui.css", {}, "Extra Textual CSS: name -> source.")
TIMERS = registry("tui.timers", {}, "name -> {'every' or 'after': seconds, 'run': function(app)}.")

MOUNTED = points.declare("tui.mounted", "event", "The app is up; no page yet (context: app).")
READY = points.declare(
    "tui.ready", "event", "The first page is open, or plugins were reloaded (context: app, reloaded)."
)
UNMOUNTED = points.declare("tui.unmounted", "event", "The app is closing; the terminal is restored (context: app).")
SCREEN = points.declare("tui.screen.changed", "event", "Another page or dialog is on top (context: app, screen, page).")

#: Where a widget can go. ``left`` and ``right`` take the page's full height.
SLOT_NAMES = ("header", "above-footer", "footer", "left", "right")


def cause_of(error: Any) -> Any:
    """The exception inside Textual's ``WorkerFailed``; any other as it is."""
    return getattr(error, "error", None) or error


def _plugin_module(name: str) -> str | None:
    """The plugin the module *name* belongs to, or ``None``."""
    for plugin in host.plugins.values():
        if inspect.ismodule(plugin.module):
            own = plugin.module.__name__
            if name == own or name.startswith(f"{own}."):
                return plugin.name
    return None


def _plugin_of_css(error: StylesheetParseError) -> str | None:
    """The plugin whose file holds the CSS that does not parse, or ``None``."""
    files = {str(Path(str(token.read_from[0])).absolute()) for rule in error.errors.rules for token, _ in rule.errors}
    for plugin in host.plugins.values():
        own = getattr(plugin.module, "__file__", None)
        if own and any(file == own or (hasattr(plugin.module, "__path__") and Path(own).parent in Path(file).parents) for file in files):
            return plugin.name
    return None


def reason(error: BaseException) -> str:
    """*error* on one line, for a message."""
    if isinstance(error, StylesheetParseError):
        return "its CSS does not parse"
    return " ".join(f"{type(error).__name__}: {error}".split())


def plugin_of(error: BaseException | None) -> str | None:
    """The plugin whose own code raised *error*, or ``None``.

    Only the innermost frame that is agt's or a plugin's counts: a plugin that
    wraps one of agt's functions is not to blame for what fails inside it.
    """
    error = cause_of(error)
    if isinstance(error, StylesheetParseError):
        return _plugin_of_css(error)
    owner = None
    trace = error.__traceback__ if error is not None else None
    while trace is not None:
        name = str(trace.tb_frame.f_globals.get("__name__", ""))
        found = _plugin_module(name)
        if found is not None:
            owner = found
        elif name == "agt" or name.startswith("agt."):
            owner = None
        trace = trace.tb_next
    return owner


def failed_widget(error: Any) -> Widget | None:
    """The plugin's widget or screen whose method raised *error*, whoever called it."""
    trace, failed = cause_of(error).__traceback__, None
    while trace is not None:
        code = trace.tb_frame.f_code
        subject = trace.tb_frame.f_locals.get(code.co_varnames[0]) if code.co_argcount else None
        if isinstance(subject, Widget) and (
            hasattr(subject, "agt_own") or any(_plugin_module(cls.__module__) for cls in type(subject).__mro__)
        ):
            failed = subject
        trace = trace.tb_next
    return failed


class Outlives:
    """Mixin of what calls the widgets inside it: its message loop outlives a plugin's that fails.

    Textual ends the loop of whatever an exception reaches, so a page would go
    down with a replaced composer whose method it called.
    """

    async def _dispatch_message(self, message: Any) -> None:
        try:
            await super()._dispatch_message(message)  # ty: ignore[missing-attribute]
        except Exception as error:
            shell = getattr(self.app, "shell", None)  # ty: ignore[missing-attribute]
            if shell is None or not shell.survives(self, error):
                raise


class Shell:
    """One app's plugin widgets, CSS, timers and keys, kept in step with their tables."""

    def __init__(self, app: AgtApp) -> None:
        self.app = app
        self._undo: list[Callable[[], None]] = []
        self._pending = False
        self._timers: dict[str, tuple[Any, Any]] = {}
        #: The CSS sources of this shell in the app's stylesheet.
        self._css: set[tuple[str, str]] = set()
        #: Pages that have had their slots filled since the last change.
        self._filled: WeakSet[Screen] = WeakSet()
        #: Plugin widgets that failed and are being taken down.
        self._failed: WeakSet[Widget] = WeakSet()
        #: The failures :meth:`_name_failed` has told the user about.
        self._named: set[tuple[str, str, str]] = set()

    # ── lifetime ─────────────────────────────────────────────────────────────
    def start(self) -> None:
        self._undo = [table.on_change(self._changed) for table in (KEYS, SLOTS, CSS, TIMERS)]
        self._undo.append(points.add("agt", "event", "plugins.changed", self._reloaded))
        self.app.screen_change_signal.subscribe(self.app, self._screen_changed, immediate=True)
        self.sync()
        self.announce(MOUNTED)

    def stop(self) -> None:
        while self._undo:
            self._undo.pop()()
        for _spec, timer in self._timers.values():
            timer.stop()
        self._timers.clear()

    def _changed(self) -> None:
        """A table changed: catch up once, however many entries a plugin touches."""
        if not self._pending:
            self._pending = True
            self.app.call_later(self.sync)

    def _reloaded(self) -> None:
        self.announce(READY, reloaded=True)

    def announce(self, name: str, **context: Any) -> None:
        """Emit an event from synchronous code; its handlers may be async."""
        if points.has("event", name):
            self.app.run_worker(self.emit(name, **context), exclusive=False)

    async def emit(self, name: str, **context: Any) -> None:
        try:
            await points.emit_async(name, app=self.app, **context)
        except PluginVeto:
            logger.debug("a veto of %s has no effect", name)

    def _screen_changed(self, screen: Screen) -> None:
        if touched():
            apply_keys(screen, scope_of(screen))
        if SLOTS and screen not in self._filled:
            self._fill_later(screen)
        self.announce(SCREEN, screen=screen, page=scope_of(screen))
        screen.call_after_refresh(self._name_failed)

    def sync(self) -> None:
        """Make the running app match the tables."""
        self._pending = False
        self._sync_keys()
        self._sync_css()
        self._sync_timers()
        self._filled = WeakSet()
        for screen in self.app.screen_stack:
            if SLOTS or screen.query(".plugin-slot"):
                self._fill_later(screen)

    # ── keys ─────────────────────────────────────────────────────────────────
    def _sync_keys(self) -> None:
        app = self.app
        apply_keys(app, "app")
        # The palette reads its key column from the app's ``BINDINGS`` triples.
        triples = [(key, binding.action, binding.description) for key, binding in app._bindings]
        vars(app)["BINDINGS"] = triples
        for screen in app.screen_stack:
            apply_keys(screen, scope_of(screen))

    async def press(self, event: Any) -> bool:
        """Run a plugin's binding for a key the composer would otherwise take.

        A focused composer sees every key before bindings do and handles many of
        them itself, so the entries a plugin changed are looked up here first:
        the composer's, then the page's, then the app's. A printable key is only
        looked up for the composer: elsewhere it is text being typed.
        """
        changed = touched()
        if not changed:
            return False
        composer = self._focused_composer()
        app, key = self.app, event.key
        if composer is None or (key in EMPTY_PROMPT_KEYS and composer.text):
            return False
        removed = False
        for scope, node in (("composer", app), (scope_of(app.screen), app.screen), ("app", app)):
            if key in changed.get(scope, ()):
                value = changed[scope][key]
                if value is None:
                    removed = True
                elif scope == "composer" or not event.is_printable:
                    action = value.action
                    await (app.run_action(action, node) if isinstance(action, str) else self.run_key(scope, key))
                    return True
            elif scope == "composer" and f"composer:{key}" in KEYS:
                return False
        if removed and event.is_printable and event.character:
            composer._area.insert(event.character)  # no longer a command, so it is text
        return removed

    def _focused_composer(self) -> Any:
        from agt.tui.components.composer import Composer

        focused = self.app.focused
        if focused is None:
            return None
        return next((node for node in focused.ancestors_with_self if isinstance(node, Composer)), None)

    async def run_key(self, scope: str, key: str) -> None:
        """Run the function bound to *key* in *scope*."""
        value = touched().get(scope, {}).get(key)
        if value is not None and not isinstance(value.action, str):
            await self._run(KEYS.owners(f"{scope}:{key}")[-1:], f"key {scope}:{key}", value.action)

    async def _run(self, owners: list[str], where: str, function: Callable[[Any], Any]) -> None:
        """Call a plugin's ``function(app)``; its failure is a notice and a report."""
        try:
            result = function(self.app)
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            points.report(owners[0] if owners else "?", where, exc)
            self.app.show_notice("error", f"{where}: {exc}")

    # ── CSS ──────────────────────────────────────────────────────────────────
    def _sync_css(self) -> None:
        sheet = self.app.stylesheet
        wanted = {("agt plugin css", name): str(css) for name, css in CSS.items()}
        if not wanted and not self._css:
            return
        for location in self._css:
            sheet.source.pop(location, None)
        self._css = set()
        for location, css in wanted.items():
            # Parsed alone first: one bad source would refuse the whole sheet.
            trial = Stylesheet(variables=self.app.get_css_variables())
            try:
                trial.add_source(css, read_from=location)
                trial.parse()
            except Exception as exc:
                name = location[1]
                points.report(CSS.owners(name)[-1], f"tui.css {name}", ValueError(f"not valid CSS: {css[:80]!r} {exc}"))
                continue
            sheet.add_source(css, read_from=location, is_default_css=False, tie_breaker=1)
            self._css.add(location)
        self.app.refresh_css()

    # ── timers ───────────────────────────────────────────────────────────────
    def _sync_timers(self) -> None:
        for name, (spec, timer) in list(self._timers.items()):
            if TIMERS.get(name) is not spec:
                timer.stop()
                del self._timers[name]
        for name, spec in TIMERS.items():
            if name in self._timers:
                continue
            try:
                owner = TIMERS.owners(name)[-1:]
                run = self._timer_callback(owner, name, spec["run"])
                timer = (
                    self.app.set_interval(float(spec["every"]), run)
                    if "every" in spec
                    else self.app.set_timer(float(spec["after"]), run)
                )
            except Exception as exc:
                points.report(TIMERS.owners(name)[-1], f"tui.timers {name}", exc)
                continue
            self._timers[name] = (spec, timer)

    def _timer_callback(self, owner: list[str], name: str, function: Callable[[Any], Any]) -> Callable[[], Any]:
        async def tick() -> None:
            await self._run(owner, f"timer {name}", function)

        return tick

    # ── slots ────────────────────────────────────────────────────────────────
    def _fill_later(self, screen: Screen) -> None:
        if not hasattr(screen, "page_name"):
            return  # a dialog, or Textual's own blank first screen
        self._filled.add(screen)

        def fill() -> None:
            if screen.is_attached:
                screen.run_worker(self.fill(screen), group="plugin-slots", exclusive=True)

        screen.call_after_refresh(fill)

    async def fill(self, screen: Screen) -> None:
        """Replace the plugin widgets of *screen* by what the table says now."""
        await screen.query(".plugin-slot").remove()
        page = scope_of(screen)
        widgets: dict[str, list[Widget]] = {}
        for name, spec in SLOTS.items():
            try:
                if not isinstance(spec, Mapping):
                    raise TypeError("a slot entry is a mapping with 'slot' and 'widget'")
                slot = spec.get("slot", "footer")
                if slot not in SLOT_NAMES:
                    raise ValueError(f"no slot {slot!r}; there are {', '.join(SLOT_NAMES)}")
                if spec.get("pages") and page not in spec["pages"]:
                    continue
                made = spec["widget"]
                made = made(self.app) if callable(made) else made
                if made is not None:
                    widgets.setdefault(slot, []).append(made if isinstance(made, Widget) else Static(made))
            except Exception as exc:
                points.report(SLOTS.owners(name)[-1], f"tui.slots {name}", exc)
        for slot, children in widgets.items():
            box = Vertical(*children, id=f"plugin-{slot}", classes="plugin-slot")
            dock = screen.query("#status-dock")
            if slot in ("footer", "above-footer") and dock:
                await dock.first().mount(box, before=0 if slot == "above-footer" else None)
            elif slot == "header":
                await screen.mount(box, before=0)
            else:
                await screen.mount(box)

    # ── failure ──────────────────────────────────────────────────────────────
    def absorb(self, error: Exception) -> bool:
        """Contain an exception a plugin raised in the app; ``False`` when it is not one.

        The screen or widget it came out of is taken down: its message loop may
        have stopped. Where a plugin's widget stood in for one of agt's, agt's
        own takes its place. What the app's own message loop does not survive,
        while the app starts or closes, is for :func:`agt.tui.app.run_tui`.
        """
        owner = plugin_of(error)
        app = self.app
        try:
            task = asyncio.current_task()
        except RuntimeError:
            return False
        if owner is None or task is None or (task is app.own_task and not app.looping):
            return False
        cause = cause_of(error)
        host.report(owner, "tui", cause)
        failed = failed_widget(error) or self._running_in(task)
        if failed is None or failed not in self._failed:  # a widget fails on every repaint until it is gone
            app.show_notice("error", f"plugin {owner} failed: {reason(cause)} (/plugin)")
            if len(app.screen_stack) > 1:
                self._named.add((owner, "tui", type(cause).__name__))
        if failed is not None and failed not in self._failed:
            self._failed.add(failed)
            app.call_later(self._take_down, failed)
        return True

    def survives(self, node: Any, error: Exception) -> bool:
        """Whether *node*'s message loop goes on after *error*: a widget it called failed, not itself."""
        if node is self.app:
            if not self.app.looping:
                return False  # starting or closing: there is no loop to go on with
        elif failed_widget(error) in (None, node):
            return False
        return self.absorb(error)

    def _running_in(self, task: Any) -> Widget | None:
        for screen in self.app.screen_stack:
            for node in (screen, *screen.walk_children(Widget)):
                if node._task is task:
                    return node
        return None

    def _open_instead(self, failed: Screen) -> None:
        """agt's page of the same name; the home page when nothing else is left to see."""
        from agt.tui.pages.registry import PAGES

        make = getattr(failed, "agt_own", None)
        if make is None:
            if len(self.app.screen_stack) > 1:
                return
            make = partial(PAGES.own("home"), self.app, {})
        page = make()
        self.app.push_screen(page)
        page.call_after_refresh(page.sync_size_guard)
        page.call_after_refresh(lambda: self.app.run_worker(page.focus_composer(), exclusive=False))

    def _name_failed(self) -> None:
        """Say which plugins' parts agt used its own for, once there is a page to say it on."""
        for plugin in list(host.plugins.values()):
            for (where, kind), (text, _count) in list(plugin.failures.items()):
                ours = where == "tui" or where.startswith(("components", "tui.pages["))
                if ours and (plugin.name, where, kind) not in self._named:
                    self._named.add((plugin.name, where, kind))
                    self.app.show_notice("error", f"plugin {plugin.name} failed: {text} · agt's own is used (/plugin)")

    async def _take_down(self, failed: Widget) -> None:
        """Take a widget or screen off, and put agt's own where a plugin's had replaced it."""
        if isinstance(failed, Screen):
            # Whoever waits for a dialog's answer gets the one Esc gives.
            if failed is self.app.screen and len(self.app.screen_stack) > 1:
                failed.dismiss(None)
                if hasattr(failed, "page_name"):
                    self._open_instead(failed)
            else:
                self._failed.discard(failed)
            return
        parent = failed.parent
        if not isinstance(parent, Widget):
            return
        make = getattr(failed, "agt_own", None)
        index = parent.children.index(failed)
        draft = ""
        with contextlib.suppress(Exception):  # the plugin's code may be what reads it
            draft = str(getattr(failed, "text", "") or "")
        focused = failed.has_focus or failed.has_focus_within
        await failed.remove()
        if failed in parent.children:
            # It failed before its message loop began, and that is what removes a widget.
            try:
                await failed._message_loop_exit()
            except Exception as exc:
                host.report(plugin_of(exc) or "?", "tui", exc)
                self.app._unregister(failed)
        if make is None:
            return
        own = make()
        own.set_classes(failed.classes)
        await parent.mount(own, before=index if index < len(parent.children) else None)
        if draft:
            if hasattr(own, "set_text"):
                own.set_text(draft)
            else:
                own.text = draft
        if focused:
            (getattr(own, "focus_input", None) or own.focus)()
        restored = getattr(own.screen, "component_restored", None)
        if restored is not None:
            restored()
