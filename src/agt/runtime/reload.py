"""Reloading ``config.toml`` under a live daemon.

A daemon holds three kinds of configuration, and they cannot all be reloaded
the same way:

* **Live** — the UI preferences and the ``[model]`` block. Every consumer reads
  them per use, so replacing them takes effect immediately.
* **Deferred** — agent spawn settings. New agents pick them up; agents already
  running keep the environment they were started with.
* **Fixed** — the socket path, the database path and the log destination. They
  were bound at startup, and moving them would need a restart.

:func:`reload_config` applies the first two and *says* where the third differs,
so ``/reload`` never claims more than it did.
"""

from __future__ import annotations

from agt.config import load_config

__all__ = ["DEFERRED_SECTIONS", "FIXED_RUNTIME_FIELDS", "RELOADABLE_SECTIONS", "reload_config"]

#: Sections replaced in place: every consumer reads them per use.
RELOADABLE_SECTIONS = ("model", "ui", "notifications")

#: Sections that only affect agents spawned after the reload.
DEFERRED_SECTIONS = ("agents", "workspaces", "broker")

#: ``[runtime]`` fields bound at startup; a change needs a daemon restart.
FIXED_RUNTIME_FIELDS = ("socket_path", "database_path", "log_file", "log_level")


def _flatten(section: dict, prefix: str = "") -> dict[str, object]:
    """``{"ui": {"theme": "dark"}}`` → ``{"ui.theme": "dark"}``."""
    flat: dict[str, object] = {}
    for key, value in section.items():
        name = f"{prefix}{key}"
        if isinstance(value, dict):
            flat.update(_flatten(value, f"{name}."))
        else:
            flat[name] = value
    return flat


async def reload_config(runtime) -> dict:
    """Re-read the configuration file and report exactly what changed."""
    source = getattr(runtime, "config_path", None)
    if not source:
        return {
            "reloaded": False,
            "changed": [],
            "restart_required": [],
            "message": "no config.toml in use; nothing to reload",
        }
    try:
        fresh = load_config(source)
    except Exception as exc:
        return {
            "reloaded": False,
            "changed": [],
            "restart_required": [],
            "message": f"reload failed: {exc}",
        }

    current = runtime.config
    changed: list[str] = []
    for name in RELOADABLE_SECTIONS:
        old = _flatten(getattr(current, name).model_dump(), f"{name}.")
        new = _flatten(getattr(fresh, name).model_dump(), f"{name}.")
        changed.extend(key for key, value in new.items() if old.get(key) != value)
    restart_required = [
        f"runtime.{field}"
        for field in FIXED_RUNTIME_FIELDS
        if getattr(current.runtime, field) != getattr(fresh.runtime, field)
    ]
    for name in (*RELOADABLE_SECTIONS, *DEFERRED_SECTIONS):
        # Assigning the section object in place matters: subsystems hold a
        # reference to the parent config (the orchestrator keeps
        # ``config.agents``), so a rebuild would leave them on the old values.
        setattr(current, name, getattr(fresh, name))
    return {
        "reloaded": True,
        "changed": sorted(changed),
        "restart_required": restart_required,
        "message": (
            f"reloaded {source}: {len(changed)} value(s) changed"
            if changed
            else f"reloaded {source}: no changes"
        ),
    }
