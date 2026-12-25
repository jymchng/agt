"""``plugins.list``, ``plugins.reload`` and ``plugins.points``: the daemon's plugins.

Every agt process loads plugins for itself. These report on, and reload, the
ones in the daemon; a TUI or an agent already running keeps its own.
"""

from __future__ import annotations

import asyncio
from typing import Any

from agt.persistence.plugin_data import apply_plugin_migrations
from agt.plugins import host, points, registries
from agt.plugins.components import outdated_components

__all__ = ["list_plugins", "plugin_points", "plugin_summary", "reload_plugins"]

#: Components of these families are built once, when the daemon starts…
_BUILT_ONCE = ("runtime.", "broker.", "processes.", "ipc.", "workspace.")
#: …except these, which are built whenever one is needed.
_BUILT_OFTEN = {"ipc.connection", "runtime.plugin_store"}


def plugin_summary() -> dict:
    """What every client is told when it connects, so that it can say when it differs."""
    return {"enabled": host.enabled, "active": sum(map(host.is_active, host.plugins))}


def list_plugins() -> dict:
    return {
        "enabled": host.enabled,
        "plugins": [plugin.as_dict() for plugin in host.plugins.values()],
        "problems": list(host.problems),
        "restart_required": _restart_required(),
    }


async def plugin_points() -> dict:
    """Every seam of this process, and which plugin is on it.

    Points and tables are those imported so far: importing the rest would bring
    the TUI into the daemon. Components come from the source.
    """
    from agt.plugins import patcher
    from agt.plugins.reference import components

    # The first call reads the source, for a quarter of a second or more.
    parts = await asyncio.to_thread(components)
    handlers = points.handlers()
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
                    for key in table.all_keys()
                ],
            }
            for table in registries()
        ],
        "components": parts,
        "patches": patcher.active(),
    }


def _restart_required() -> list[str]:
    """The parts of the running daemon that do not follow the plugins as they are now."""
    return [
        name
        for name in outdated_components()
        if (name == "runtime" or name.startswith(_BUILT_ONCE)) and name not in _BUILT_OFTEN
    ]


async def reload_plugins(runtime: Any) -> dict:
    """Unload every plugin, read the files and ``[plugins]`` again, load.

    Tables, points, patches and services change at once. A part the daemon has
    already built stays as it is; ``restart_required`` names those a plugin
    changes now, or did when they were built.
    """
    host.reload()
    await apply_plugin_migrations(runtime.db)
    result = {**list_plugins(), "reloaded": host.enabled}
    active = [plugin.name for plugin in host.plugins.values() if plugin.state == "active"]
    failed = [plugin.name for plugin in host.plugins.values() if plugin.state == "failed"]
    if not host.enabled:
        result["message"] = "plugins are off in this daemon; to use them, run agt stop and start agt again"
    else:
        result["message"] = f"{len(active)} plugin(s) active" + (
            f", {len(failed)} failed: {', '.join(failed)}" if failed else ""
        )
    await runtime.dispatcher.emit(
        "plugins.reloaded", active=active, failed=failed, restart_required=result["restart_required"]
    )
    return result
