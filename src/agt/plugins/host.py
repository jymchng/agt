"""Plugin discovery, activation, reload and the API object plugins receive.

A plugin is a Python module with an ``activate(api)`` function. It is found in

1. ``$XDG_CONFIG_HOME/agt/plugins`` (``name.py`` or ``name/__init__.py``);
2. every path in ``[plugins] paths``;
3. installed distributions, through the ``agt.plugins`` entry-point group.

Plugins run in-process with the user's full authority: they can change anything,
including permissions. So only places the *user* controls are searched. A
repository's own ``.agt/plugins`` is never loaded because it happens to be the
working directory; naming it in ``[plugins] paths`` is the act of trusting it.

``--no-plugins`` or ``AGT_NO_PLUGINS=1`` starts agt with none of them, which is
the way back from a plugin that breaks startup.
"""

from __future__ import annotations

import asyncio
import importlib
import importlib.machinery
import importlib.metadata
import importlib.util
import inspect
import logging
import os
import stat
import sys
import tomllib
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType
from typing import Any

from agt.plugins.points import points
from agt.plugins.registry import registry

__all__ = [
    "NO_PLUGINS_ENV",
    "BoundRegistry",
    "Plugin",
    "PluginAPI",
    "PluginHost",
    "bootstrap",
    "host",
    "plugins_differ",
]

logger = logging.getLogger(__name__)

NO_PLUGINS_ENV = "AGT_NO_PLUGINS"
ENTRY_POINT_GROUP = "agt.plugins"
#: Different errors kept per plugin; the oldest go first.
MAX_ERRORS = 20

CHANGED = points.declare("plugins.changed", "event", "The set of active plugins changed (load, unload, reload).")
#: What a plugin's own code may raise without stopping agt. ``CancelledError`` is
#: no ``Exception``, but loading is synchronous, so it is nobody else's here.
_FAILURES = (Exception, SystemExit, asyncio.CancelledError)
#: Loaded plugin modules live under this name, away from anything importable.
_MODULE_PREFIX = "_agt_plugin_"


@dataclass
class Plugin:
    """One discovered plugin and what became of it."""

    name: str
    source: str
    load: Callable[[], Any] = field(repr=False)
    state: str = "discovered"  # discovered | active | failed | disabled
    version: str = ""
    description: str = ""
    requires: tuple[str, ...] = ()
    priority: int = 0
    error: str = ""
    failures: dict[tuple[str, str], list[Any]] = field(default_factory=dict, repr=False)
    #: An installed package this process had imported before, and so did not read again.
    kept: bool = False
    module: Any = field(default=None, repr=False)
    api: PluginAPI | None = field(default=None, repr=False)

    @property
    def errors(self) -> list[str]:
        """What went wrong while it ran, oldest first; ``(x12)`` marks a repeated failure."""
        return [text if count == 1 else f"{text} (x{count})" for text, count in list(self.failures.values())]

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "source": self.source,
            "state": self.state,
            "version": self.version,
            "description": self.description,
            "requires": list(self.requires),
            "priority": self.priority,
            "error": self.error,
            "errors": self.errors,
            "kept": self.kept,
        }


class BoundRegistry(Mapping[str, Any]):
    """A registry as one plugin sees it: reads are live, writes are owned."""

    def __init__(self, api: PluginAPI, name: str) -> None:
        self._api = api
        self._registry = registry(name)

    def __getitem__(self, key: str) -> Any:
        return self._registry[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._registry)

    def __len__(self) -> int:
        return len(self._registry)

    def add(self, key: str, value: Any, *, priority: int | None = None) -> None:
        """Add *key*, or replace what is there."""
        self._api.own(self._registry.add(self._api.name, key, value, priority=self._api.rank(priority)))

    def wrap(self, key: str, wrapper: Callable[[Any], Any], *, priority: int | None = None) -> None:
        """Derive the entry from the current one: ``wrapper(previous) -> value``."""
        self._api.own(self._registry.wrap(self._api.name, key, wrapper, priority=self._api.rank(priority)))

    def remove(self, key: str, *, priority: int | None = None) -> None:
        self._api.own(self._registry.remove(self._api.name, key, priority=self._api.rank(priority)))


class PluginAPI:
    """What ``activate(api)`` receives. Everything done through it is undone on unload."""

    def __init__(self, plugin: Plugin, config: Mapping[str, Any], *, process: str = "cli") -> None:
        self.name = plugin.name
        #: This plugin's ``[plugins.settings.<name>]`` table.
        self.config = dict(config)
        self.log = logging.getLogger(f"agt.plugins.{plugin.name}")
        #: Which agt process this is: ``cli``, ``daemon``, ``tui`` or ``agent``.
        self.process = process
        self._priority = plugin.priority
        self._undo: list[Callable[[], None]] = []
        self._closed = False

    def rank(self, priority: int | None) -> int:
        return self._priority if priority is None else priority

    def own(self, undo: Callable[[], None]) -> None:
        """Run *undo* when this plugin unloads (most recent first)."""
        if self._closed:
            # A timer or a thread that outlived the plugin: nobody would undo it.
            undo()
            raise RuntimeError(f"plugin {self.name!r} is unloaded")
        self._undo.append(undo)

    # ── tables ───────────────────────────────────────────────────────────────
    def registry(self, name: str) -> BoundRegistry:
        """A named table: ``tools``, ``providers``, ``tui.commands``, …"""
        return BoundRegistry(self, name)

    # ── components ───────────────────────────────────────────────────────────
    def replace_component(self, name: str, factory: Callable[..., Any], *, priority: int | None = None) -> None:
        self.registry("components").add(name, factory, priority=priority)

    def wrap_component(
        self, name: str, wrapper: Callable[[Callable[..., Any]], Callable[..., Any]], *, priority: int | None = None
    ) -> None:
        """``wrapper(default_factory) -> factory``; subclass the default here."""
        self.registry("components").wrap(name, wrapper, priority=priority)

    # ── points ───────────────────────────────────────────────────────────────
    def _handler(self, kind: str, name: str, fn: Callable[..., Any] | None, priority: int | None) -> Any:
        def register(handler: Callable[..., Any]) -> Callable[..., Any]:
            self.own(points.add(self.name, kind, name, handler, priority=self.rank(priority)))
            return handler

        return register if fn is None else register(fn)

    def on(self, name: str, fn: Callable[..., Any] | None = None, *, priority: int | None = None) -> Any:
        """Observe an event: ``fn(**context)``. Usable as a decorator."""
        return self._handler("event", name, fn, priority)

    def filter(self, name: str, fn: Callable[..., Any] | None = None, *, priority: int | None = None) -> Any:
        """Change a value: ``fn(value, **context) -> new value``. Usable as a decorator."""
        return self._handler("filter", name, fn, priority)

    def around(self, name: str, fn: Callable[..., Any] | None = None, *, priority: int | None = None) -> Any:
        """Run around an operation: ``fn(call_next, *args, **kwargs)``. Usable as a decorator."""
        return self._handler("around", name, fn, priority)

    # ── anything else ────────────────────────────────────────────────────────
    def patch(self, target: str, value: Any, *, priority: int | None = None, create: bool = False) -> None:
        """Set any symbol in agt: ``patch("agt.turns.engine:MAX_TOOL_ROUNDS", 200)``."""
        self.wrap(target, lambda _previous: value, priority=priority, create=create)

    def wrap(
        self, target: str, make: Callable[[Any], Any], *, priority: int | None = None, create: bool = False
    ) -> None:
        """Derive any symbol from the current one: ``make(previous) -> value``."""
        from agt.plugins.patching import patcher  # not needed until something is patched

        self.own(patcher.patch(self.name, target, make, priority=self.rank(priority), create=create))

    def overlay(self, module: str, replacement: ModuleType | Mapping[str, Any], *, priority: int | None = None) -> None:
        """Replace a module's contents with everything *replacement* defines.

        For a module, "defines" excludes dunders and what it merely imported
        from *module* itself unchanged.
        """
        target = None if isinstance(replacement, Mapping) else sys.modules.get(module)
        names = replacement if isinstance(replacement, Mapping) else vars(replacement)
        for name, value in list(names.items()):
            if target is not None and name in vars(target) and vars(target)[name] is value:
                continue
            if not (name.startswith("__") and name.endswith("__")) and not isinstance(value, ModuleType):
                self.patch(f"{module}:{name}", value, priority=priority, create=True)

    def dispose(self) -> list[BaseException]:
        """Undo everything this plugin did. Never raises; returns what failed."""
        self._closed = True
        failures: list[BaseException] = []
        while self._undo:
            try:
                self._undo.pop()()
            except _FAILURES as exc:
                failures.append(exc)
        return failures


class PluginHost:
    """Finds plugins and owns their lifecycle for this process."""

    def __init__(self) -> None:
        self.plugins: dict[str, Plugin] = {}
        self.booted = False
        self.enabled = True
        self.process = "cli"
        #: Discovery problems that belong to no plugin (a missing path, …).
        self.problems: list[str] = []
        self._config_path: str | None = None
        #: The failures nobody can be blamed for, by the name they came under.
        self._unowned: dict[str, dict[tuple[str, str], list[Any]]] = {}
        points.report = self.report

    # ── configuration ────────────────────────────────────────────────────────
    def _config_file(self) -> Path:
        from agt.config.paths import config_file_path

        return Path(self._config_path).expanduser() if self._config_path else config_file_path()

    def _section(self) -> dict[str, Any]:
        """``[plugins]`` straight from the file: plugins load before validation.

        They may be what makes the rest of the file valid. An unreadable file is
        ``load_config``'s to report, with its usual message.
        """
        try:
            section = tomllib.loads(self._config_file().read_text(encoding="utf-8")).get("plugins", {})
        except (OSError, ValueError):
            return {}
        return section if isinstance(section, dict) else {}

    # ── discovery ────────────────────────────────────────────────────────────
    def discover(self, section: Mapping[str, Any]) -> list[Plugin]:
        """Every plugin the user has made available; the first of a name wins."""
        from agt.config.paths import config_file_path, expand_home

        found: dict[str, Plugin] = {}
        base = self._config_file().absolute().parent

        def offer(plugin: Plugin) -> None:
            if plugin.name in found:
                self.problems.append(f"{plugin.source}: ignored, {plugin.name!r} is already {found[plugin.name].source}")
            else:
                found[plugin.name] = plugin

        paths = section.get("paths", [])
        if not isinstance(paths, list):
            self.problems.append("[plugins] paths must be a list")
            paths = []
        for raw in paths:
            # Never the working directory: that may be anybody's repository.
            path = base / expand_home(str(raw))
            if not path.exists():
                self.problems.append(f"{path}: no such plugin path")
            elif path.is_file() or (path / "__init__.py").is_file():
                self._offer_file(path, offer)
            else:
                self._offer_directory(path, offer)
        user_dir = config_file_path().parent / "plugins"
        if user_dir.is_dir():
            self._offer_directory(user_dir, offer)
        if section.get("entry_points", True):
            for entry in importlib.metadata.entry_points(group=ENTRY_POINT_GROUP):
                # Not dropped from ``sys.modules`` on a reload: others may use the
                # package, and would be left with classes that are no longer its.
                kept = entry.value.partition(":")[0].strip() in sys.modules
                offer(Plugin(entry.name, f"entry point {entry.value}", entry.load, kept=kept))
        return list(found.values())

    def _offer_directory(self, directory: Path, offer: Callable[[Plugin], None]) -> None:
        try:
            inside = sorted(directory.iterdir())
        except OSError as exc:
            self.problems.append(f"{directory}: ignored, {exc.strerror}")
            return
        for path in inside:
            if path.name.startswith((".", "_")):
                continue
            if path.suffix == ".py" or (path / "__init__.py").is_file():
                self._offer_file(path, offer)

    def _offer_file(self, path: Path, offer: Callable[[Plugin], None]) -> None:
        file = path / "__init__.py" if path.is_dir() else path
        try:
            why = _untrusted(path, file)
        except OSError as exc:
            why = f"{exc.filename}: {exc.strerror}"
        if why:
            self.problems.append(f"{path}: ignored, {why}")
            return
        name = path.name if path.is_dir() else path.stem
        offer(Plugin(name, str(path), lambda: _load_file(name, file)))

    # ── lifecycle ────────────────────────────────────────────────────────────
    def boot(self, config_path: str | None = None, *, enabled: bool = True, process: str = "cli") -> None:
        """Load every plugin once per process; later calls do nothing."""
        if self.booted:
            return
        self.booted = True
        self._config_path = config_path
        self.enabled = enabled
        self.process = process
        if enabled:
            self._load_all()

    def reload(self) -> list[Plugin]:
        """Unload everything, read the files and configuration again, load."""
        self._unload_all()
        if self.enabled:
            self._load_all()
        points.emit(CHANGED)
        return list(self.plugins.values())

    def reset(self) -> None:
        """Forget everything, as in a process that never booted (tests)."""
        self._unload_all()
        self.booted, self.enabled, self._config_path, self.problems = False, True, None, []
        self.process = "cli"

    def _load_all(self) -> None:
        section = self._section()
        self.problems = []
        for key, kind in (("enabled", bool), ("entry_points", bool), ("disabled", list), ("settings", dict)):
            if key in section and not isinstance(section[key], kind):
                # ``load_config`` refuses it or reads it as something else, but
                # plugins load first: a switch nobody can read is off.
                self.problems.append(f"[plugins] {key} is not a {kind.__name__}; ignored")
                section[key] = kind()
        if not section.get("enabled", True):
            return
        disabled = section.get("disabled", [])
        settings = section.get("settings", {})
        ready: dict[str, Plugin] = {}
        for plugin in self.discover(section):
            self.plugins[plugin.name] = plugin
            if plugin.name in disabled:
                plugin.state = "disabled"
            elif self._import(plugin):
                ready[plugin.name] = plugin
        for plugin in self._ordered(ready):
            options = settings.get(plugin.name, {})
            self.activate(plugin, options if isinstance(options, dict) else {})

    def _import(self, plugin: Plugin) -> bool:
        try:
            module = plugin.load()
            if not callable(getattr(module, "activate", None)):
                raise TypeError("a plugin must define activate(api)")
            plugin.module = module
            plugin.version = str(getattr(module, "version", ""))
            doc = getattr(module, "__doc__", None) or ""
            plugin.description = str(getattr(module, "description", "") or doc.strip().partition("\n")[0])
            requires = getattr(module, "requires", ())
            plugin.requires = (requires,) if isinstance(requires, str) else tuple(map(str, requires))
            plugin.priority = int(getattr(module, "priority", 0))
        except _FAILURES as exc:
            self._fail(plugin, exc)
            return False
        return True

    def _ordered(self, ready: Mapping[str, Plugin]) -> Sequence[Plugin]:
        """Dependencies first, then priority, then name."""
        order: list[Plugin] = []
        visiting: set[str] = set()

        def visit(plugin: Plugin) -> None:
            if plugin in order or plugin.state == "failed":
                return
            if plugin.name in visiting:
                self._fail(plugin, RuntimeError("requires itself, through " + ", ".join(sorted(visiting))))
                return
            visiting.add(plugin.name)
            for name in plugin.requires:
                if name in ready:
                    visit(ready[name])
            visiting.discard(plugin.name)
            if plugin.state != "failed":
                order.append(plugin)

        for plugin in sorted(ready.values(), key=lambda item: (item.priority, item.name)):
            visit(plugin)
        return order

    def activate(self, plugin: Plugin, options: Mapping[str, Any] | None = None) -> bool:
        """Run ``activate``; on failure undo whatever it managed to do."""
        self.plugins[plugin.name] = plugin
        missing = [name for name in plugin.requires if not self.is_active(name)]
        if missing:
            self._fail(plugin, RuntimeError("requires a plugin that is not active: " + ", ".join(missing)))
            return False
        api = plugin.api = PluginAPI(plugin, options or {}, process=self.process)
        try:
            running = plugin.module.activate(api)
            if inspect.iscoroutine(running):
                running.close()
                raise TypeError("activate(api) must not be async")
        except BaseException as exc:
            left = api.dispose()
            self._fail(plugin, exc)
            for failure in left:
                self.report(plugin.name, "unload", failure)
            if isinstance(exc, _FAILURES):
                return False
            raise  # Ctrl-C
        plugin.state = "active"
        return True

    def unload(self, name: str) -> bool:
        """Deactivate one plugin, and first every plugin that requires it."""
        unloaded = self._unload(name)
        if unloaded:
            points.emit(CHANGED)
        return unloaded

    def _unload(self, name: str) -> bool:
        plugin = self.plugins.get(name)
        if plugin is None or plugin.state != "active":
            return False
        for other in list(self.plugins.values()):
            if name in other.requires:
                self._unload(other.name)
        deactivate = getattr(plugin.module, "deactivate", None)
        if callable(deactivate):
            try:
                deactivate(plugin.api)
            except _FAILURES as exc:
                self.report(name, "deactivate", exc)
        if plugin.api is not None:
            for exc in plugin.api.dispose():
                self.report(name, "unload", exc)
        plugin.state = "disabled"
        return True

    def _unload_all(self) -> None:
        for plugin in reversed(list(self.plugins.values())):
            self._unload(plugin.name)
        self.plugins.clear()
        self._unowned.clear()
        for name in [key for key in list(sys.modules) if key.startswith(_MODULE_PREFIX)]:
            sys.modules.pop(name, None)
        _sync_finder()

    # ── state ────────────────────────────────────────────────────────────────
    def is_active(self, name: str) -> bool:
        plugin = self.plugins.get(name)
        return plugin is not None and plugin.state == "active"

    def _fail(self, plugin: Plugin, exc: BaseException) -> None:
        plugin.state = "failed"
        plugin.error = _said(exc)
        logger.warning("plugin %s did not load: %s", plugin.name, plugin.error, exc_info=exc)

    def report(self, owner: str, where: str, exc: BaseException) -> None:
        """Record a runtime failure against the plugin that caused it.

        A failure that repeats (a renderer's comes with every frame) is one entry
        with a count and the latest message, and one warning in the log.
        """
        plugin = self.plugins.get(owner)
        failures = self._unowned.setdefault(owner, {}) if plugin is None else plugin.failures
        kind = type(exc).__name__
        text = f"{where}: {_said(exc)}"
        known = failures.get((where, kind))
        if known is not None:
            known[:] = text, known[1] + 1
            logger.debug("plugin %s failed again at %s", owner, text)
            return
        logger.warning("plugin %s failed at %s", owner, text, exc_info=exc)
        failures[where, kind] = [text, 1]
        while len(failures) > MAX_ERRORS:
            failures.pop(next(iter(failures)), None)


def _said(exc: BaseException) -> str:
    """The type and message of *exc*, whose ``__str__`` may be a plugin's and fail too."""
    try:
        return f"{type(exc).__name__}: {exc}"
    except Exception:
        return f"{type(exc).__name__}: (its message cannot be read)"


def _untrusted(path: Path, file: Path) -> str:
    """Why the plugin at *path* may be somebody else's work, or ''.

    Whoever can write a file of it, or rename one in a folder it is in, decides
    what runs here with the user's authority.
    """
    real = path.resolve(strict=True)
    items = [file, path.parent, real, real.parent]
    if real.is_dir():
        for folder, _folders, files in os.walk(real):
            items += [Path(folder), *(Path(folder, name) for name in files if name.endswith(".py"))]
    dropped = False
    for item in dict.fromkeys(items):
        info = item.stat()
        # A group of one's own (umask 002) is no other user.
        group = info.st_mode & stat.S_IWGRP and hasattr(os, "getegid") and info.st_gid not in {0, os.getegid()}
        if not group and not info.st_mode & stat.S_IWOTH:
            continue
        if info.st_mode & stat.S_ISVTX and item.is_dir():
            dropped = True  # as in /tmp: others may add a file there, not replace one
            continue
        return f"{item} is writable by " + (f"the group {info.st_gid}" if group else "every user")
    if dropped and hasattr(os, "geteuid"):
        for item in (path, real):
            if item.lstat().st_uid not in {0, os.geteuid()}:
                return f"{item} belongs to another user, in a folder everybody can write to"
    return ""


class _SourceLoader(importlib.machinery.SourceFileLoader):
    """Compiles the file as it is now, and keeps no bytecode of it.

    Python takes cached bytecode for current when the size and the second of the
    file are the same, and an edit can keep both.
    """

    def get_code(self, fullname: str) -> Any:
        return self.source_to_code(self.get_data(self.path), self.path)


class _PackageFinder:
    """Gives the other modules of a plugin package the same loader, and no one else's."""

    def find_spec(self, fullname: str, path: Sequence[str] | None, target: ModuleType | None = None) -> Any:
        if not fullname.startswith(_MODULE_PREFIX):
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname, path, target)
        if spec is not None and type(spec.loader) is importlib.machinery.SourceFileLoader:
            spec.loader = _SourceLoader(spec.loader.name, spec.loader.path)
        return spec


_finder = _PackageFinder()


def _sync_finder() -> None:
    """Have the finder on ``sys.meta_path`` while a plugin package is loaded."""
    modules = [module for name, module in list(sys.modules.items()) if name.startswith(_MODULE_PREFIX)]
    wanted = any(hasattr(module, "__path__") for module in modules)
    if wanted and _finder not in sys.meta_path:
        # Just before Python's own, so after the patcher's, which asks the others.
        own = importlib.machinery.PathFinder
        at = sys.meta_path.index(own) if own in sys.meta_path else len(sys.meta_path)
        sys.meta_path.insert(at, _finder)
    elif not wanted and _finder in sys.meta_path:
        sys.meta_path.remove(_finder)


def _load_file(name: str, file: Path) -> ModuleType:
    full = _MODULE_PREFIX + name
    spec = importlib.util.spec_from_file_location(
        full,
        file,
        loader=_SourceLoader(full, str(file)),
        submodule_search_locations=[str(file.parent)] if file.name == "__init__.py" else None,
    )
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {file}")
    importlib.invalidate_caches()
    module = importlib.util.module_from_spec(spec)
    sys.modules[full] = module
    _sync_finder()
    try:
        spec.loader.exec_module(module)
    except BaseException:
        sys.modules.pop(full, None)
        _sync_finder()
        raise
    return module


#: The process-wide host.
host = PluginHost()


def plugins_differ(daemon: object) -> str:
    """What to tell a user whose client and daemon disagree about plugins, or ``""``.

    *daemon* is what the daemon said of itself when the client connected. One
    that is too old to say, or a side with no plugin to miss, is no difference.
    """
    if not isinstance(daemon, Mapping):
        return ""
    if host.enabled and daemon.get("enabled") is False and any(map(host.is_active, host.plugins)):
        return "plugins are off in the running daemon; to use them there, run agt stop and start agt again"
    if not host.enabled and daemon.get("active"):
        return (
            f"--no-plugins is not in effect in the running daemon ({daemon['active']} plugin(s) active);"
            " run agt stop and start agt --no-plugins again"
        )
    return ""


def kept_plugins(rows: Iterable[Mapping[str, Any]]) -> str:
    """What to say of the plugins in *rows* that a reload did not read again, or ``""``."""
    names = sorted({row["name"] for row in rows if row.get("kept") and row.get("state") != "disabled"})
    if not names:
        return ""
    return f"installed as a package, so not read again; stop and start agt to change it: {', '.join(names)}"


def bootstrap(config_path: str | None = None, *, enabled: bool = True, process: str = "cli") -> PluginHost:
    """Load the user's plugins, before agt imports or builds anything else.

    Every agt process calls this first thing. ``AGT_NO_PLUGINS`` wins, and is how
    ``--no-plugins`` reaches the daemon and the agents it spawns. *process* is
    what plugins read as ``api.process``.
    """
    off = os.environ.get(NO_PLUGINS_ENV, "") not in ("", "0")
    host.boot(config_path, enabled=enabled and not off, process=process)
    return host
