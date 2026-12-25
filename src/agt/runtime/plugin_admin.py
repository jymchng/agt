"""``plugins.list``, ``plugins.reload`` and ``plugins.points``: the daemon's plugins.

Every agt process loads plugins for itself. These report on, and reload, the
ones in the daemon; a TUI or an agent already running keeps its own.
"""

from __future__ import annotations

from typing import Any

from agt.persistence.plugin_data import apply_plugin_migrations
from agt.plugins import host, patcher, points, registries, registry
from agt.plugins.registry import BASE_OWNER

__all__ = ["list_plugins", "plugin_points", "reload_plugins"]

#: Components of these families are built once, when the daemon starts…
_BUILT_ONCE = ("runtime", "broker.", "processes.", "ipc.")
#: …except these, which are built whenever one is needed.
_BUILT_OFTEN = {"ipc.connection", "runtime.plugin_store"}


def list_plugins() -> dict:
    return {
        "enabled": host.enabled,
        "plugins": [plugin.as_dict() for plugin in host.plugins.values()],
        "problems": list(host.problems),
    }


def plugin_points() -> dict:
    """Every seam of this process, and which plugin is on it."""
    handlers = {
        key: [handler.owner for handler in items] for key, items in list(points._handlers.items())
    }
    declared = {key: point.doc for key, point in list(points.declared.items())}
    return {
        "points": [
            # A handler on a point nobody declared is listed too: it is how a
            # misspelt name shows.
            {
                "name": name,
                "kind": kind,
                "doc": declared.get((kind, name), ""),
                "declared": (kind, name) in declared,
                "handlers": handlers.get((kind, name), []),
            }
            for kind, name in sorted({*declared, *handlers}, key=lambda key: (key[1], key[0]))
        ],
        "registries": [
            {
                "name": table.name,
                "doc": table.doc,
                # What a plugin removed is listed too, with who has a hand in it.
                "entries": [
                    {"key": str(key), "owners": table.owners(key), "present": key in table}
                    for key in dict.fromkeys((*table._base, *table._layers))
                ],
            }
            for table in registries()
        ],
        "patches": patcher.active(),
    }


def _replaced_components() -> set[str]:
    """The built-once components a plugin has a hand in."""
    table = registry("components")
    return {
        name
        for name in table
        if name.startswith(_BUILT_ONCE)
        and name not in _BUILT_OFTEN
        and any(owner != BASE_OWNER for owner in table.owners(name))
    }


async def reload_plugins(runtime: Any) -> dict:
    """Unload every plugin, read the files and ``[plugins]`` again, load.

    Tables, points, patches and services change at once. A part the daemon has
    already built stays as it is; ``restart_required`` names those a plugin
    replaces now or did before.
    """
    before = _replaced_components()
    host.reload()
    await apply_plugin_migrations(runtime.db)
    restart = sorted(before | _replaced_components())
    result = {**list_plugins(), "reloaded": host.enabled, "restart_required": restart}
    active = [plugin.name for plugin in host.plugins.values() if plugin.state == "active"]
    failed = [plugin.name for plugin in host.plugins.values() if plugin.state == "failed"]
    if not host.enabled:
        result["message"] = "this daemon was started without plugins; restart it to use them"
    else:
        result["message"] = f"{len(active)} plugin(s) active" + (
            f", {len(failed)} failed: {', '.join(failed)}" if failed else ""
        )
    await runtime.dispatcher.emit(
        "plugins.reloaded", active=active, failed=failed, restart_required=restart
    )
    return result
