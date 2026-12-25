"""Key bindings as a table plugins change: ``"<scope>:<key>" -> KeyBinding``.

agt's bindings are declared where they always were (``GLOBAL_BINDINGS``, each
page's ``BINDINGS``, the composer's own key handler); :data:`KEYS` lists all of
them, and only the entries a plugin touched are laid over the declared ones
(:func:`apply_keys`). So without a plugin this module does nothing at all.

A scope is ``app``, ``composer``, a page's name (``session``) or, for a dialog,
its class name. Nothing here imports Textual until a key is applied: a plugin
may import :class:`KeyBinding` in any process.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from agt.plugins import points, registry

__all__ = ["COMPOSER_KEYS", "KEYS", "KeyBinding", "apply_keys", "declared", "scope_of", "touched"]


@dataclass(frozen=True)
class KeyBinding:
    """What a key does. The registry also accepts a mapping, a tuple, or a function."""

    #: A Textual action (``"help"``, ``"goto('tasks')"``) of the scope it is bound
    #: in, or of the app when written ``app.help``; or a function ``run(app)``,
    #: sync or async.
    action: str | Callable[[Any], Any]
    #: What ``?`` says it does; the function's docstring when left empty.
    description: str = ""
    show: bool = True
    #: Whether it wins over the focused widget's own use of the key.
    priority: bool = False


KEYS = registry("tui.keys", doc="Key bindings: '<scope>:<key>' -> KeyBinding.")

#: The keys the composer handles itself, for :data:`KEYS`. ``composer_key`` runs
#: the composer's own handling, which is what lets another key be bound to it.
#: (Esc, Ctrl+C, Ctrl+D, Shift+Tab and the Ctrl+O family reach the app's bindings
#: from the composer, so they are listed under ``app``.)
COMPOSER_KEYS: dict[str, str] = {
    "enter": "Send the prompt",
    "shift+enter": "Insert a newline",
    "alt+enter": "Insert a newline",
    "ctrl+j": "Insert a newline",
    "tab": "Accept the completion",
    "exclamation_mark": "Shell mode on an empty prompt",
    "question_mark": "Show the shortcuts on an empty prompt",
    "ctrl+s": "Stash the prompt",
    "ctrl+k": "Cut to the end of the line",
    "ctrl+u": "Cut to the start of the line",
    "ctrl+w": "Cut the previous word",
    "alt+d": "Cut the next word",
    "ctrl+y": "Paste the last cut",
    "alt+y": "Cycle through earlier cuts",
}

#: The two that are plain text once something has been typed, whoever binds them.
EMPTY_PROMPT_KEYS = frozenset({"exclamation_mark", "question_mark"})

_cache: dict[str, dict[str, KeyBinding | None]] | None = None


def _forget() -> None:
    global _cache
    _cache = None


KEYS.on_change(_forget)


def as_binding(value: Any) -> KeyBinding:
    """What a plugin put in the registry, as a :class:`KeyBinding`."""
    if isinstance(value, Mapping):
        value = KeyBinding(**value)
    elif isinstance(value, (tuple, list)):
        value = KeyBinding(*value)
    elif isinstance(value, str) or callable(value):
        value = KeyBinding(value)
    if not isinstance(value, KeyBinding):
        raise TypeError(f"a key must be a KeyBinding, a mapping, a tuple or a function, not {type(value).__name__}")
    if not value.description and not isinstance(value.action, str):
        doc = (getattr(value.action, "__doc__", None) or "").strip().partition("\n")[0]
        return KeyBinding(value.action, doc, value.show, value.priority)
    return value


def _split(name: str) -> tuple[str, str]:
    """``"app:?"`` → ``("app", "question_mark")``: the key as Textual names it."""
    from textual.keys import _character_to_key

    scope, _, key = name.partition(":")
    return scope, _character_to_key(key) if len(key) == 1 else key


def touched() -> dict[str, dict[str, KeyBinding | None]]:
    """Per scope, the keys a plugin changed; ``None`` for one it removed."""
    global _cache
    if _cache is None:
        found: dict[str, dict[str, KeyBinding | None]] = {}
        for name in list(KEYS._layers):  # the registry's view leaves removals out
            scope, key = _split(name)
            try:
                value = as_binding(KEYS[name]) if name in KEYS else None
            except Exception as exc:
                points.report(KEYS.owners(name)[-1], f"tui.keys {name}", exc)
                continue
            found.setdefault(scope, {})[key] = value
        _cache = found
    return _cache


def declared(scope: str, cls: type) -> dict[str, KeyBinding]:
    """The bindings *cls* declares or inherits, as entries for :data:`KEYS`."""
    bindings = cls._merged_bindings  # ty: ignore[missing-attribute]
    return {
        f"{scope}:{key}": KeyBinding(found[0].action, found[0].description, found[0].show, found[0].priority)
        for key, found in bindings.key_to_bindings.items()
        if found
    }


def scope_of(screen: Any) -> str:
    """The scope a screen's keys are listed under."""
    return str(getattr(screen, "page_name", "") or type(screen).__name__)


def apply_keys(node: Any, scope: str) -> None:
    """Give *node* its declared bindings with the plugins' changes over them."""
    from textual.binding import Binding

    bindings = type(node)._merged_bindings.copy()
    for key, value in touched().get(scope, {}).items():
        if value is None:
            bindings.key_to_bindings.pop(key, None)
            continue
        action = value.action if isinstance(value.action, str) else f"app.plugin_key({scope!r}, {key!r})"
        bindings.key_to_bindings[key] = [
            Binding(key, action, value.description, show=value.show, priority=value.priority)
        ]
    node._bindings = bindings
