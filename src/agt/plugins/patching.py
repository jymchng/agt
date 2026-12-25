"""Universal patching: change any symbol in agt, and put it back.

Registries, components and points are the designed seams. This is the promise
behind them: anything they do not cover — a private helper, a constant, a
method, a whole module — is still a plugin's to change, by name::

    api.patch("agt.turns.engine:MAX_TOOL_ROUNDS", 200)
    api.wrap("agt.tui.diff:render_diff", lambda original: my_render)
    api.overlay("agt.tui.markdown", my_module)

A plain ``setattr`` is not enough, because ``from agt.x import f`` copies the
reference. So a patch also rebinds every alias of the old object held by a
loaded ``agt`` module (globals and module-level dict values), and a module that
has not been imported yet is patched as it is imported, so naming a TUI symbol
never drags Textual into the daemon.

What a name-based patch cannot reach is a reference captured somewhere without
a name: a bound method stored on a live instance, a default argument, the base
list of an existing subclass. The tables agt itself keeps such references in
are registries, for that reason.
"""

from __future__ import annotations

import ast
import importlib.abc
import importlib.machinery
import importlib.util
import inspect
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from types import FunctionType, ModuleType
from typing import Any

from agt.plugins.points import points

__all__ = ["PatchError", "Patcher", "patcher"]

_ABSENT: Any = object()


class PatchError(Exception):
    """A patch target does not exist; the message names it."""


@dataclass
class _Layer:
    owner: str
    make: Callable[[Any], Any]
    priority: int
    seq: int


@dataclass
class _Target:
    module: str
    path: tuple[str, ...]
    create: bool = False
    layers: list[_Layer] = field(default_factory=list)
    original: Any = _ABSENT
    current: Any = _ABSENT
    applied: bool = False
    #: ``(namespace, key)`` of every copy that follows this symbol.
    copies: list[tuple[dict[Any, Any], Any]] = field(default_factory=list)


def _split(target: str) -> tuple[str, tuple[str, ...]]:
    module, colon, path = target.partition(":")
    if not colon or not module or not all(path.split(".")):
        raise PatchError(f"patch target must look like 'agt.module:Name.attr', got {target!r}")
    return module, tuple(path.split("."))


def _exists(module: str) -> bool:
    """Whether *module* can be found, without importing any of its parents.

    ``importlib.util.find_spec("agt.tui.theme")`` imports ``agt.tui``, and with
    it Textual.
    """
    path = None
    parts = module.split(".")
    for depth in range(1, len(parts) + 1):
        spec = importlib.machinery.PathFinder.find_spec(".".join(parts[:depth]), path)
        if spec is None:
            return depth == 1 and importlib.util.find_spec(module) is not None
        path = spec.submodule_search_locations
        if path is None and depth < len(parts):
            return False
    return True


def _put(holder: Any, name: str, value: Any) -> None:
    if isinstance(holder, type):
        # Past metaclasses that guard assignment (enum, pydantic).
        type.__setattr__(holder, name, value)
    else:
        setattr(holder, name, value)


def _drop(holder: Any, name: str) -> None:
    if isinstance(holder, type):
        type.__delattr__(holder, name)
    else:
        delattr(holder, name)


class Patcher:
    """Owns every live patch and restores originals in any unload order."""

    #: Modules whose aliases follow a patch.
    namespace = "agt"

    def __init__(self) -> None:
        self._targets: dict[tuple[str, tuple[str, ...]], _Target] = {}
        self._seq = 0
        self._finder = _PatchOnImport(self)
        #: ``(owner, where, exception)`` sink; the host records it per plugin.
        self.report: Callable[[str, str, BaseException], None] = points.report

    def patch(
        self,
        owner: str,
        target: str,
        make: Callable[[Any], Any],
        *,
        priority: int = 0,
        create: bool = False,
    ) -> Callable[[], None]:
        """Layer ``make(previous) -> value`` over *target*. Returns the undo."""
        module, path = _split(target)
        entry = self._targets.get((module, path))
        if entry is None:
            if module not in sys.modules and not _exists(module):
                raise PatchError(f"no module named {module!r}")
            entry = self._targets[(module, path)] = _Target(module, path)
        entry.create = entry.create or create
        self._seq += 1
        layer = _Layer(owner, make, priority, self._seq)
        entry.layers.append(layer)
        entry.layers.sort(key=lambda item: (item.priority, item.seq))
        self._sync_finder()

        def dispose() -> None:
            if layer in entry.layers:
                entry.layers.remove(layer)
                if entry.applied:
                    self._refresh(entry)
                if not entry.layers:
                    self._targets.pop((module, path), None)
                self._sync_finder()

        try:
            self._refresh(entry)
        except BaseException:
            dispose()
            raise
        return dispose

    def active(self) -> list[dict[str, Any]]:
        """One row per patched symbol, for ``agt plugins`` to list."""
        return [
            {
                "target": f"{entry.module}:{'.'.join(entry.path)}",
                "owners": [layer.owner for layer in entry.layers],
                "applied": entry.applied,
            }
            for entry in self._targets.values()
        ]

    # ── applying ─────────────────────────────────────────────────────────────
    def module_loaded(self, name: str) -> None:
        """A module with pending patches has just been executed."""
        for entry in [item for item in self._targets.values() if item.module == name]:
            entry.applied = False
            entry.original = entry.current = _ABSENT
            try:
                self._refresh(entry, loaded=True)
            except Exception as exc:
                # The plugin named something that is not there. That is its
                # error to report, not a reason for agt's import to fail.
                owner = entry.layers[-1].owner if entry.layers else "?"
                self.report(owner, f"patch {entry.module}:{'.'.join(entry.path)}", exc)

    def _refresh(self, entry: _Target, *, loaded: bool = False) -> None:
        module = sys.modules.get(entry.module)
        if module is None or (
            not loaded and getattr(getattr(module, "__spec__", None), "_initializing", False)
        ):
            return  # applied by the import hook, once the module is complete
        holder: Any = module
        for part in entry.path[:-1]:
            holder = getattr(holder, part, _ABSENT)
            if holder is _ABSENT:
                raise PatchError(f"{entry.module} has no {'.'.join(entry.path)}")
        name = entry.path[-1]
        label = f"{entry.module}:{'.'.join(entry.path)}"
        if not entry.applied:
            entry.original = vars(holder).get(name, _ABSENT) if hasattr(holder, "__dict__") else _ABSENT
            inherited = inspect.getattr_static(holder, name, _ABSENT)
            if inherited is _ABSENT and not entry.create:
                raise PatchError(f"no such symbol: {label}")
            entry.current = entry.original

        base = entry.original
        if base is _ABSENT:
            base = _inherited(holder, name)
        value = base
        for layer in entry.layers:
            value = _through(value, layer.make)

        previous = entry.current
        if not entry.layers and entry.original is _ABSENT:
            if entry.applied:
                _drop(holder, name)
        else:
            _put(holder, name, value)
        entry.applied = True
        entry.current = value
        if holder is module and previous is not _ABSENT and previous is not value:
            self._rebind(entry, previous, value)

    def _rebind(self, entry: _Target, old: Any, new: Any) -> None:
        """Point every copy of this module-level symbol at *new*.

        Copies are recorded when found and only those are touched afterwards:
        the value a plugin put there (``None``, ``True``) may be anywhere, so
        looking for it again would be guessing.
        """
        name = entry.path[0]
        modules = [
            (key, module)
            for key, module in list(sys.modules.items())
            if isinstance(module, ModuleType) and (key == self.namespace or key.startswith(self.namespace + "."))
        ]
        known = {(id(space), key) for space, key in entry.copies}

        def found(space: dict[Any, Any], key: Any) -> None:
            if (id(space), key) not in known:
                known.add((id(space), key))
                entry.copies.append((space, key))

        # What this module *defines* is one object wherever it was copied to,
        # under any name. A name it only imported (``Path``) belongs to
        # everyone, and a constant (``64``) is shared by coincidence; for those,
        # the import statements say who copied it from here.
        original = entry.original
        if (
            old is original
            and isinstance(original, (type, FunctionType))
            and original.__module__ == entry.module
            and original.__name__ == name
        ):
            for key, module in modules:
                for alias, value in vars(module).items():
                    if value is old and (key, alias) != (entry.module, name):
                        found(vars(module), alias)
                    elif type(value) is dict and not alias.startswith("__"):
                        for item, held in value.items():
                            if held is old:
                                found(value, item)
        pending = [(entry.module, name)]
        seen = set(pending)
        while pending:
            source, exported = pending.pop()
            for key, module in modules:
                for alias in _aliases(module, source, exported):
                    if (key, alias) not in seen and vars(module).get(alias, _ABSENT) is old:
                        found(vars(module), alias)
                        seen.add((key, alias))
                        pending.append((key, alias))
        for space, key in entry.copies:
            if space.get(key, _ABSENT) is old:
                space[key] = new

    def _sync_finder(self) -> None:
        wanted = bool(self._targets)
        present = self._finder in sys.meta_path
        if wanted and not present:
            sys.meta_path.insert(0, self._finder)
        elif present and not wanted:
            sys.meta_path.remove(self._finder)

    def wants(self, module: str) -> bool:
        return any(key[0] == module for key in self._targets)


def _inherited(holder: Any, name: str) -> Any:
    """What *holder* would have without the patch, for a name it only inherits."""
    if isinstance(holder, type):
        for base in holder.__mro__[1:]:
            if name in vars(base):
                return vars(base)[name]
    return _ABSENT


def _through(value: Any, make: Callable[[Any], Any]) -> Any:
    """Apply *make*, handing it the function inside a static/class method."""
    if isinstance(value, (staticmethod, classmethod)):
        made = make(value.__func__)
        return made if isinstance(made, (staticmethod, classmethod, property)) else type(value)(made)
    return make(None if value is _ABSENT else value)


_IMPORTS: dict[str, dict[tuple[str, str], list[str]]] = {}


def _aliases(module: ModuleType, origin: str, name: str) -> list[str]:
    """The names *module* gives to ``origin.name`` in its module-level imports."""
    table = _IMPORTS.get(module.__name__)
    if table is None:
        table = _IMPORTS[module.__name__] = {}
        try:
            tree = ast.parse(inspect.getsource(module))
        except (OSError, TypeError, SyntaxError):
            return []
        package = module.__name__ if hasattr(module, "__path__") else module.__name__.rpartition(".")[0]
        pending: list[ast.AST] = [tree]
        while pending:
            node = pending.pop()
            if not isinstance(node, ast.ImportFrom):
                # An import inside a function reads the live symbol each time.
                if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef, ast.expr)):
                    pending.extend(ast.iter_child_nodes(node))
                continue
            source = node.module or ""
            if node.level:
                try:
                    source = importlib.util.resolve_name("." * node.level + source, package)
                except ImportError:
                    continue
            for item in node.names:
                table.setdefault((source, item.name), []).append(item.asname or item.name)
    return table.get((origin, name), [])


class _PatchOnImport(importlib.abc.MetaPathFinder):
    """Runs the pending patches of a module right after its body executes."""

    def __init__(self, owner: Patcher) -> None:
        self._owner = owner
        self._busy: set[str] = set()

    def find_spec(self, fullname, path=None, target=None):
        if fullname in self._busy or not self._owner.wants(fullname):
            return None
        self._busy.add(fullname)
        try:
            spec = importlib.util.find_spec(fullname)
        finally:
            self._busy.discard(fullname)
        if spec is None or not isinstance(spec.loader, importlib.machinery.SourceFileLoader):
            return spec
        loader = spec.loader
        execute = loader.exec_module

        def exec_module(module: ModuleType) -> None:
            execute(module)
            self._owner.module_loaded(fullname)

        # The spec, and so this loader object, belongs to this one import.
        loader.exec_module = exec_module
        return spec


#: The process-wide instance.
patcher = Patcher()
