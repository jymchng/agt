"""The plugin system: everything in agt can be changed from outside it.

For a plugin author, :class:`PluginAPI` is the whole surface (``docs/plugins.md``).
For agt's own code, a seam is one of:

* ``registry("tools", {...})`` for a table something is looked up in;
* ``build("runtime.broker", Broker, ...)`` for a part agt constructs;
* ``points.emit`` / ``points.apply`` / ``points.call`` for a moment in a flow.

This package imports nothing from the rest of agt at module level, and never
Textual, so any module may import it.
"""

from typing import TYPE_CHECKING, Any

from agt.plugins.components import build, component
from agt.plugins.host import NO_PLUGINS_ENV, Plugin, PluginAPI, PluginHost, bootstrap, host, plugins_differ
from agt.plugins.points import NONE, PluginVeto, points
from agt.plugins.registry import Registry, registries, registry

if TYPE_CHECKING:
    from agt.plugins.patching import PatchError, patcher

__all__ = [
    "NONE",
    "NO_PLUGINS_ENV",
    "PatchError",
    "Plugin",
    "PluginAPI",
    "PluginHost",
    "PluginVeto",
    "Registry",
    "bootstrap",
    "build",
    "component",
    "host",
    "patcher",
    "plugins_differ",
    "points",
    "registries",
    "registry",
]


def __getattr__(name: str) -> Any:
    # The patcher is loaded by the first patch: most processes never make one.
    if name in ("PatchError", "patcher"):
        from agt.plugins import patching

        return getattr(patching, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
