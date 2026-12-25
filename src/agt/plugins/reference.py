"""What a plugin can change by name: for ``agt plugins points`` and its reference page.

Tables and points are read from the running code, after importing all of it. What
running code cannot say comes from its source: which module declares a seam, the
components (known only once something is built), and the entries of ``limits`` and
``prompts`` (which appear when first read).
"""

from __future__ import annotations

import ast
import importlib
import re
from collections import defaultdict
from collections.abc import Collection, Iterable, Iterator
from dataclasses import dataclass, field
from functools import cache
from pathlib import Path
from typing import Any

from agt.plugins.points import points
from agt.plugins.registry import BASE_OWNER, registries, registry

__all__ = ["COMMAND", "collect", "components", "markdown"]

#: Writes the page; the page and its test name it.
COMMAND = "agt --no-plugins plugins points --markdown > docs/plugins/reference.md"

#: The calls that make a seam, by the last part of the function's name. Each takes
#: the seam's name first; a call that does not is some other function's.
_POINTS = {"declare", "operation", "around"}
_COMPONENTS = {"build", "construct"}
#: ``agt.seams`` functions, and the table each reads an entry of.
_READ_AT_USE = {"limit": "limits", "wording": "prompts"}

#: A table with more entries than this is not spelled out on the page…
_FEW = 30
#: …unless its entries are the only names something has.
_SPELLED_OUT = {*_READ_AT_USE.values(), "tui.limits"}


@dataclass
class _Source:
    """What the source says, each by the seam's name."""

    points: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    tables: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    components: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    defaults: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    entries: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))


def _modules() -> dict[str, Path]:
    """Every module of agt and its file. Some packages have no ``__init__``, which ``pkgutil`` passes over."""
    import agt

    root = Path(agt.__path__[0])
    found = {}
    for path in sorted(root.rglob("*.py")):
        parts = path.relative_to(root).with_suffix("").parts
        if parts[-1] != "__main__":
            found[".".join(("agt", *(part for part in parts if part != "__init__")))] = path
    return found


def _calls(tree: ast.Module) -> Iterator[tuple[str, str, ast.Call]]:
    """``(function, first argument, call)`` of every call whose first argument is a text, or a constant that is one."""
    constants = {
        target.id: node.value.value
        for node in tree.body
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
        for target in node.targets
        if isinstance(target, ast.Name)
    }
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and node.args:
            first = node.args[0]
            name = constants.get(first.id) if isinstance(first, ast.Name) else getattr(first, "value", None)
            if isinstance(name, str):
                called = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
                yield called, name, node


def _reads(tree: ast.AST) -> dict[str, str]:
    """What the module calls ``limit`` and ``wording``. ``tui.limits`` has a ``limit`` of its own."""
    return {
        alias.asname or alias.name: _READ_AT_USE[alias.name]
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "agt.seams"
        for alias in node.names
        if alias.name in _READ_AT_USE
    }


def _read(modules: dict[str, Path], only: Collection[str] = ()) -> _Source:
    """What *modules* say; with *only*, those that call one of these functions."""
    source = _Source()
    for module, path in modules.items():
        text = path.read_text(encoding="utf-8")
        if only and not any(f"{called}(" in text for called in only):
            continue
        tree = ast.parse(text)
        reads = _reads(tree)
        for called, name, call in _calls(tree):
            if called in _POINTS:
                source.points[name].add(module)
            elif called in _COMPONENTS and len(call.args) > 1:
                source.components[name].add(module)
                source.defaults[name].add(ast.unparse(call.args[1]))
            elif called in reads:
                source.entries[reads[called]].add(name)
            elif called == "registry" and len(call.args) + len(call.keywords) > 1:  # else it is a lookup
                source.tables[name].add(module)
    return source


@cache
def _component_source() -> _Source:
    return _read(_modules(), _COMPONENTS)


def components() -> list[dict[str, Any]]:
    """Every component, built in this process or not, and who provides it.

    Imports nothing, so the daemon can answer with it. The first call reads the
    source, which takes a moment: not for an event loop.
    """
    source = _component_source()
    # One that a plugin wraps before it is built has an owner and no value yet.
    table = registry("components")
    return [
        {
            "name": name,
            "default": ", ".join(sorted(source.defaults.get(name, ()))),
            "modules": sorted(source.components.get(name, ())),
            "owners": list(dict.fromkeys((BASE_OWNER, *table.owners(name))))
            if name in source.components
            else table.owners(name),
        }
        for name in sorted({*source.components, *table.all_keys()})
    ]


def collect() -> dict[str, Any]:
    """Every seam agt has, and what the plugins of this process did to them.

    Importing everything is what makes the list complete. A module that cannot be
    imported is named in ``skipped`` rather than silently missing.
    """
    from agt.plugins.patching import patcher

    modules, skipped = _modules(), []
    for module in modules:
        try:
            importlib.import_module(module)
        except Exception as exc:
            skipped.append(f"{module}: {exc}")
    source = _read(modules)
    tables = []
    for table in sorted(registries(), key=lambda table: table.name):
        keys = {str(key): table.owners(key) for key in table}
        for key in sorted(source.entries[table.name] - set(table.all_keys())):
            keys[key] = [BASE_OWNER]
        tables.append({"name": table.name, "doc": table.doc, "modules": sorted(source.tables[table.name]), "keys": keys})
    return {
        "points": [
            {"name": point.name, "kind": point.kind, "doc": point.doc, "modules": sorted(source.points[point.name])}
            for point in sorted(points.declared.values(), key=lambda point: (point.name, point.kind))
        ],
        "registries": tables,
        "components": components(),
        "patches": patcher.active(),
        "skipped": skipped,
    }


# ── the page ─────────────────────────────────────────────────────────────────
_HEAD = f"""# Every seam, by name

<!-- Generated. Do not edit: change the code, then run
{COMMAND}
-->

What a plugin can change by name: tables (`api.registry`), points (`api.on`,
`api.filter`, `api.around`) and components (`api.wrap_component`,
`api.replace_component`). [plugins.md](../plugins.md) explains the three, and the
pages it lists have the examples. Anything without a name here can still be
changed with `api.patch`.

This page is written from the code. `agt plugins points` prints the same for the
agt you have, with what your plugins changed and the tables that are too long for
this page.
"""


def _area(modules: list[str]) -> str:
    """The part of agt a seam is listed under: a module or package below ``agt``."""
    parts = modules[0].split(".") if modules else ["agt"]
    # Half of agt is the TUI, so its packages are areas of their own.
    depth = 3 if parts[1:2] == ["tui"] and parts[2:3] in (["components"], ["pages"]) else 2
    return ".".join(parts[:depth])


def _code(text: str) -> str:
    text = text.replace("|", "\\|")
    return f"`` {text} ``" if "`" in text else f"`{text}`"


def _codes(names: Iterable[str]) -> str:
    return ", ".join(_code(name) for name in names)


def _prose(text: str) -> str:
    """*text* in one table cell. A ``<`` starts a tag, except in the code spans it already has."""
    pieces = re.split(r"(`+[^`]+`+)", " ".join(text.split()).replace("|", "\\|"))
    return "".join(piece if piece.startswith("`") else piece.replace("<", "&lt;") for piece in pieces)


def _entries(table: dict[str, Any]) -> str:
    if table["name"] == "components":
        return "the components of all areas"
    if len(table["keys"]) > _FEW and table["name"] not in _SPELLED_OUT:
        return "many"
    return _codes(sorted(table["keys"])) or "none of agt's own"


def _table(title: str, columns: list[str], rows: list[list[str]]) -> list[str]:
    if not rows:
        return []
    lines = [columns, ["---"] * len(columns), *rows]
    return ["", f"### {title}", "", *(f"| {' | '.join(line)} |" for line in lines)]


def markdown(found: dict[str, Any]) -> str:
    """*found*, as collected in a process without plugins, as the reference page."""
    areas: dict[str, dict[str, list[list[str]]]] = defaultdict(lambda: defaultdict(list))
    for table in found["registries"]:
        row = [_code(table["name"]), _prose(table["doc"]), _entries(table), _codes(table["modules"])]
        areas[_area(table["modules"])]["tables"].append(row)
    for point in found["points"]:
        row = [_code(point["name"]), point["kind"], _prose(point["doc"]), _codes(point["modules"])]
        areas[_area(point["modules"])]["points"].append(row)
    for part in found["components"]:
        row = [_code(part["name"]), _code(part["default"]), _codes(part["modules"])]
        areas[_area(part["modules"])]["components"].append(row)
    lines = [_HEAD]
    lines += [f"- [`{area}`](#{area.replace('.', '')})" for area in sorted(areas)]
    for area in sorted(areas):
        lines += ["", f"## `{area}`"]
        lines += _table("Tables", ["Table", "What", "Entries", "Declared in"], areas[area]["tables"])
        lines += _table("Points", ["Point", "Kind", "What", "Declared in"], areas[area]["points"])
        lines += _table("Components", ["Component", "Default", "Built in"], areas[area]["components"])
    return "\n".join(lines) + "\n"
