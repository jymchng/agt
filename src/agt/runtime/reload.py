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
from agt.plugins import points, registry

__all__ = ["DEFERRED_SECTIONS", "FIXED_RUNTIME_FIELDS", "RELOADABLE_SECTIONS", "reload_config"]

#: Sections replaced in place: every consumer reads them per use.
RELOADABLE_SECTIONS = registry(
    "config.live_sections",
    dict.fromkeys(("model", "ui", "notifications"), True),
    "Config sections a reload applies at once (the keys).",
)

#: Sections that only affect agents spawned after the reload.
DEFERRED_SECTIONS = registry(
    "config.deferred_sections",
    dict.fromkeys(("agents", "workspaces", "broker"), True),
    "Config sections a reload applies to what is started afterwards (the keys).",
)

#: ``[runtime]`` fields bound at startup; a change needs a daemon restart.
FIXED_RUNTIME_FIELDS = ("socket_path", "database_path", "log_file", "log_level")

RELOAD = points.declare("config.reload", "around", "The configuration file is read again: (runtime) -> report.")
SET = points.declare("config.set", "around", "One setting is written and applied: (runtime, key, value) -> dict.")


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
    return await points.call(RELOAD, _reload_config, runtime)


async def _reload_config(runtime) -> dict:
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
    # A plugin reads its own table when it needs it, so that is live too.
    live = (*RELOADABLE_SECTIONS, *current.plugin_sections())
    for name in live:
        old = _flatten(current.section(name).model_dump(), f"{name}.")
        new = _flatten(fresh.section(name).model_dump(), f"{name}.")
        changed.extend(key for key, value in new.items() if old.get(key) != value)
    restart_required = [
        f"runtime.{field}"
        for field in FIXED_RUNTIME_FIELDS
        if getattr(current.runtime, field) != getattr(fresh.runtime, field)
    ]
    for name in (*live, *DEFERRED_SECTIONS):
        # Assigning the section object in place matters: subsystems hold a
        # reference to the parent config (the orchestrator keeps
        # ``config.agents``), so a rebuild would leave them on the old values.
        current.adopt(name, fresh)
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


#: The ``config.toml`` tables a settings row may write. A key outside these is
#: refused rather than invented: the settings screen edits display preferences
#: and the model block, not the socket the daemon is already bound to.
WRITABLE_TABLES = registry(
    "config.writable_tables",
    dict.fromkeys(("ui", "notifications", "model"), True),
    "Config tables ``config.set`` may write (the keys).",
)


def _check_writable(key: str) -> tuple[str, str]:
    """Split ``"ui.theme"`` into its table and name, refusing anything unowned."""
    table, _, name = key.partition(".")
    if not table or not name:
        raise ValueError(f"a settings key is 'table.name', got {key!r}")
    if table not in WRITABLE_TABLES:
        raise ValueError(
            f"{table!r} is not settable from the settings screen "
            f"(writable: {', '.join(WRITABLE_TABLES)})"
        )
    return table, name


async def set_config_value(runtime, key: str, value: object) -> dict:
    """Write one ``table.name`` setting to ``config.toml`` and apply it live.

    The order matters, and it is why this lives in the daemon and not the TUI:

    1. **Validate before writing.** The candidate section is built from the
       current values with the new one substituted, so a refused value (an
       unknown theme, a negative speed) fails here — the file is never left
       holding something the loader would reject on the next start.
    2. **Write through the text editor**, not a re-serialised model:
       :func:`agt.config.writer.write_table_setting` edits one assignment and
       keeps unknown keys, comments and the file's other tables byte for byte.
    3. **Re-read the file** and swap the section in place, so what the caller is
       told is what a restart would load, not what we hoped we wrote.
    """
    return await points.call(SET, _set_config_value, runtime, key, value)


async def _set_config_value(runtime, key: str, value: object) -> dict:
    from pydantic import ValidationError

    from agt.config import load_config
    from agt.config.writer import write_table_setting

    table, name = _check_writable(key)
    current_section = runtime.config.section(table)
    candidate = {**current_section.model_dump(), name: value}
    section_type = type(current_section)
    try:
        section_type(**candidate)
    except ValidationError as exc:
        first = exc.errors()[0]
        where = ".".join(str(part) for part in first.get("loc", ())) or name
        raise ValueError(f"{key}: {first.get('msg', 'invalid value')} ({where})") from None

    source = getattr(runtime, "config_path", None)
    path = write_table_setting(table, name, value, source or None)
    fresh = load_config(source or path)
    runtime.config.adopt(table, fresh)
    return {
        "key": key,
        "value": getattr(runtime.config.section(table), name),
        "path": str(path),
        "table": table,
    }
