"""The gate behind "everything in agt can be modified by plugins".

Not a sample: every module of the installed package is imported, and every name
it defines, and every member of every class it defines, is changed through the
plugin API, observed changed, and observed restored. A new module, function,
constant or method is covered the moment it exists, without touching this file.
"""

from __future__ import annotations

import importlib
import inspect
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

import agt
from agt.plugins import patcher

#: Running this module *is* the program, so it cannot be imported to look at.
_NOT_IMPORTABLE = {"agt.__main__"}

#: Names Python itself reads while a class is patched, or that are not symbols.
_MACHINERY = {
    "__abstractmethods__", "__annotate_func__", "__annotations_cache__", "__class__",
    "__classcell__", "__dict__", "__doc__", "__module__", "__qualname__", "__slots__",
    "__weakref__", "__firstlineno__", "__static_attributes__", "__type_params__",
}


#: The module doing the patching keeps running while it is patched, so its
#: functions get stand-ins that work, and its few sentinels are left alone.
_PATCHER = "agt.plugins.patching"


def _modules() -> list[str]:
    """Every module, found as a file: ``pkgutil`` skips a directory without ``__init__.py``."""
    root = Path(agt.__path__[0])
    paths = (path.relative_to(root).with_suffix("").parts for path in sorted(root.rglob("*.py")))
    names = [".".join(("agt", *(part for part in parts if part != "__init__"))) for parts in paths]
    # The kernel is included: a plugin may change even that.
    return [name for name in names if name not in _NOT_IMPORTABLE]


def _defined(module: ModuleType) -> list[str]:
    return [
        name for name, value in vars(module).items()
        if not (name.startswith("__") and name.endswith("__")) and not isinstance(value, ModuleType)
    ]


@pytest.mark.parametrize("name", _modules())
def test_every_symbol_can_be_changed_and_is_restored(name):
    module = importlib.import_module(name)
    for symbol in _defined(module):
        before = vars(module)[symbol]
        _change(f"{name}:{symbol}", module, symbol, before)
        if inspect.isclass(before) and before.__module__ == name:
            for member, value in list(vars(before).items()):
                if member not in _MACHINERY and not inspect.ismemberdescriptor(value):
                    _change(f"{name}:{symbol}.{member}", before, member, value)
    assert patcher.active() == []


def test_the_gate_sees_the_whole_package():
    """Guards the gate itself: it must not pass by looking at nothing."""
    names = _modules()
    assert {"agt.cli", "agt.runtime.lifecycle", "agt.tui.app", "agt.plugins.host", "agt.turns.engine", "agt.tui.pages.hub"} <= set(names)
    assert sum(len(_defined(importlib.import_module(name))) for name in names) > 2000


def _change(target: str, holder: Any, attribute: str, before: Any) -> None:
    marker: Any = object()
    if target.startswith(_PATCHER):
        function = before.__func__ if isinstance(before, (staticmethod, classmethod)) else before
        if not inspect.isfunction(function):
            return

        def marker(*args, **kwargs):
            return function(*args, **kwargs)

    undo = patcher.patch("conformance", target, lambda _old: marker)
    try:
        now = vars(holder)[attribute]
        now = now.__func__ if isinstance(now, (staticmethod, classmethod)) else now
        changed = now is marker
    finally:
        undo()
    # Asserted after the undo: pytest itself must not run on a patched agt.
    assert changed, f"{target} did not change"
    assert vars(holder)[attribute] is before, f"{target} was not restored"
