"""Every module of agt has a named seam, or a reason not to (docs/plugins/coverage.md).

``test_plugins_conformance`` proves that anything can be patched. This one asks
for more: a supported name to change it by. The modules come from the package,
so a new one is covered the moment it exists.
"""

from __future__ import annotations

import ast
import re
from functools import cache
from pathlib import Path

import agt
from agt.agents.definitions import MAX_NAME, parse_definition
from agt.plugins import host
from agt.turns.recap import recap_from_items
from agt.workspaces.listing import collect
from agt.workspaces.references import parse_references, render_references

_ROOT = Path(agt.__file__).parent
_COVERAGE = Path(__file__).parents[2] / "docs" / "plugins" / "coverage.md"

#: What makes a seam, by the module it is imported from.
_KERNEL = {"registry", "build", "component", "points"}
_HELPERS = {"agt.seams", "agt.turns.seams", "agt.tui.parts"}


@cache
def _modules() -> dict[str, ast.Module]:
    """Every file, found as a file: ``pkgutil`` skips a directory without ``__init__.py``."""
    found = {}
    for path in sorted(_ROOT.rglob("*.py")):
        parts = ("agt", *path.relative_to(_ROOT).with_suffix("").parts)
        name = ".".join(parts[:-1] if parts[-1] == "__init__" else parts)
        found[name] = ast.parse(path.read_text(encoding="utf-8"))
    return found


def _calls(tree: ast.AST) -> list[ast.Call]:
    return [node for node in ast.walk(tree) if isinstance(node, ast.Call)]


def _name(node: ast.expr) -> str:
    return node.id if isinstance(node, ast.Name) else node.attr if isinstance(node, ast.Attribute) else ""


def _names_a_seam(tree: ast.Module) -> bool:
    """Whether the module calls the kernel, or a helper written on top of it."""
    ours: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            source = node.module or ""
            for alias in node.names:
                kernel = source.split(".")[:2] == ["agt", "plugins"] and alias.name in _KERNEL
                if kernel or source in _HELPERS or f"{source}.{alias.name}" in _HELPERS:
                    ours.add(alias.asname or alias.name)
    return any(
        _name(call.func) in ours or (isinstance(call.func, ast.Attribute) and _name(call.func.value) in ours)
        for call in _calls(tree)
    )


@cache
def _components() -> set[str]:
    """The classes agt builds through ``build(name, Class, ...)`` or keeps in a table, wherever that is."""
    found = set()
    for call in (call for tree in _modules().values() for call in _calls(tree)):
        if _name(call.func) in {"build", "construct"} and len(call.args) > 1:
            found.add(_name(call.args[1]))
        elif _name(call.func) == "registry" and len(call.args) > 1:
            found |= {node.id for node in ast.walk(call.args[1]) if isinstance(node, ast.Name)}
    return found


def _without_a_seam() -> set[str]:
    missing = set()
    for name, tree in _modules().items():
        behaves = any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) for node in ast.walk(tree))
        built = any(isinstance(node, ast.ClassDef) and node.name in _components() for node in tree.body)
        if behaves and not built and not _names_a_seam(tree):
            missing.add(name)
    return missing


def _listed(heading: str) -> dict[str, str]:
    """The table under *heading*: module -> the rest of its row."""
    section = _COVERAGE.read_text(encoding="utf-8").split(f"## {heading}\n", 1)[1].split("\n## ", 1)[0]
    return dict(re.findall(r"^\| `(agt[\w.]*)` \|(.*)$", section, re.MULTILINE))


def test_every_package_is_looked_at():
    assert {"agt", "agt.cli", "agt.turns.engine", "agt.tui.pages.session", "agt.monitors.manager"} <= set(_modules())


def test_every_module_has_a_named_seam_or_a_reason():
    unexplained = _without_a_seam() - set(_listed("Left to `api.patch`"))
    assert not unexplained, (
        f"{sorted(unexplained)}: give each a table, component, point or limit (docs/plugins/writing-seams.md),"
        " or list it with the reason in docs/plugins/coverage.md"
    )


def test_the_list_is_true():
    left = _listed("Left to `api.patch`")
    assert left and all(reason.strip(" |") for reason in left.values())
    assert set(left) <= _without_a_seam(), "listed, but it has a named seam now or is gone"
    assert "Still open" not in _COVERAGE.read_text(encoding="utf-8"), "every module has a seam or a reason: keep it so"


def test_the_gate_sees_what_it_should():
    """Guards the gate itself: it must not pass by looking at nothing."""
    assert len(_modules()) > 150
    for source, seam in {
        "from agt.plugins import registry\nT = registry('a.b', {})\ndef f(): ...": True,
        "from agt.plugins import points\ndef f(): return points.apply('a.b', 1)": True,
        "from agt.seams import limit as most\ndef f(): return most('a.b', 1)": True,
        "from agt.turns import seams\n@seams.around('a.b', '')\ndef f(): ...": True,
        "from agt.plugins import PluginVeto\ndef f(): raise PluginVeto('no')": False,
        "def registry(): ...\ndef f(): return registry()": False,
    }.items():
        assert _names_a_seam(ast.parse(source)) is seam, source
    assert "Broker" in _components()


# ── what the audit found read directly ───────────────────────────────────────
def test_the_listing_reference_and_recap_limits_are_tables(tmp_path, plugin):
    for index in range(6):
        (tmp_path / f"f{index}.txt").write_text("x")
    (tmp_path / "a" / "b").mkdir(parents=True)
    (tmp_path / "a" / "b" / "deep.txt").write_text("x")
    prompt = [{"kind": "user", "content": "one two three four"}]

    def paths():
        return [entry["path"] for entry in collect(tmp_path, include_dirs=False)["entries"]]

    def mentioned():
        return render_references(parse_references(str(tmp_path), ["."]))

    assert "a/b/deep.txt" in paths() and "more entries" not in mentioned()
    assert "one two three four" in recap_from_items(prompt)

    limits = {"workspace.listing_depth": 1, "reference.dir_entries": 2, "recap.prompt_chars": 8}
    record = plugin(lambda api: [api.registry("limits").add(name, value) for name, value in limits.items()])
    assert "a/b/deep.txt" not in paths() and "f0.txt" in paths()
    assert "+5 more entries" in mentioned()
    assert '"one two…"' in recap_from_items(prompt)
    record2 = plugin(lambda api: api.registry("limits").add("workspace.listing_entries", 3), name="fewer")
    assert len(collect(tmp_path)["entries"]) == 3 and collect(tmp_path)["truncated"]

    for item in (record, record2):
        host.unload(item.name)
    assert "a/b/deep.txt" in paths()


def test_a_plugin_field_says_how_it_is_read(plugin):
    text = "---\nname: {name}\ndescription: d\nglobs: a, b\nquiet: yes\n---\nbody\n"
    before, _ = parse_definition(text.format(name="n"), path="x.md")
    assert before is not None and (before.raw["globs"], before.raw["quiet"]) == ("a, b", "yes")

    def activate(api):
        api.registry("agents.fields").add("globs", "list")
        api.registry("agents.fields").add("quiet", "boolean")
        api.registry("limits").add("agents.name_chars", MAX_NAME + 1)

    plugin(activate)
    after, problem = parse_definition(text.format(name="n" * (MAX_NAME + 1)), path="x.md")
    assert problem is None and after is not None
    assert (after.raw["globs"], after.raw["quiet"]) == (["a", "b"], True)
