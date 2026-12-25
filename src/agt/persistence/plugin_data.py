"""What plugins keep in agt's database: a key/value store and their own tables.

Both are kept apart from agt's schema. The store is one table with the plugin's
name in its key. A plugin's migrations are recorded in ``plugin_migrations``
under its name, never in ``schema_migrations``, so they cannot take, shift or
block a version number of agt's. Neither table exists until a plugin needs it.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any

from agt.persistence.database import Database
from agt.persistence.migrations.manager import split_statements
from agt.plugins import host, registry
from agt.utils import iso_now

__all__ = ["PLUGIN_MIGRATIONS", "PluginStore", "apply_plugin_migrations"]

logger = logging.getLogger(__name__)

type Script = str | Sequence[str]

PLUGIN_MIGRATIONS = registry(
    "db.migrations",
    {},
    "Plugin-owned schema: plugin name -> [(version, SQL script or list of statements), …], in order.",
)

_STORE_TABLE = (
    "CREATE TABLE IF NOT EXISTS plugin_storage ("
    "plugin TEXT NOT NULL, key TEXT NOT NULL, value TEXT NOT NULL, updated_at TEXT NOT NULL,"
    " PRIMARY KEY (plugin, key))"
)
_MIGRATIONS_TABLE = (
    "CREATE TABLE IF NOT EXISTS plugin_migrations ("
    "plugin TEXT NOT NULL, version TEXT NOT NULL, applied_at TEXT NOT NULL, PRIMARY KEY (plugin, version))"
)


class PluginStore:
    """One plugin's keys. Values are anything JSON can hold."""

    def __init__(self, db: Database, plugin: str) -> None:
        self.db = db
        self.plugin = plugin
        self._ready = False

    async def _open(self) -> None:
        if not self._ready:
            await self.db.execute(_STORE_TABLE)
            self._ready = True

    async def get(self, key: str, default: Any = None) -> Any:
        await self._open()
        row = await self.db.fetch_one(
            "SELECT value FROM plugin_storage WHERE plugin = ? AND key = ?", (self.plugin, key)
        )
        return default if row is None else json.loads(row["value"])

    async def set(self, key: str, value: Any) -> None:
        text = json.dumps(value)
        await self._open()
        await self.db.execute(
            "INSERT INTO plugin_storage (plugin, key, value, updated_at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (plugin, key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
            (self.plugin, key, text, iso_now()),
        )

    async def delete(self, key: str) -> None:
        await self._open()
        await self.db.execute(
            "DELETE FROM plugin_storage WHERE plugin = ? AND key = ?", (self.plugin, key)
        )

    async def items(self, prefix: str = "") -> dict[str, Any]:
        """Every key that starts with *prefix*, with its value, sorted by key."""
        await self._open()
        rows = await self.db.fetch_all(
            "SELECT key, value FROM plugin_storage WHERE plugin = ? AND substr(key, 1, ?) = ? ORDER BY key",
            (self.plugin, len(prefix), prefix),
        )
        return {row["key"]: json.loads(row["value"]) for row in rows}

    async def clear(self) -> None:
        await self._open()
        await self.db.execute("DELETE FROM plugin_storage WHERE plugin = ?", (self.plugin,))


async def apply_plugin_migrations(db: Database) -> dict[str, list[str]]:
    """Apply what is pending; returns the versions applied, by plugin.

    Each migration is one transaction. One that fails is recorded against its
    plugin and stops that plugin's later ones, and nothing else.
    """
    wanted = {name: list(steps) for name, steps in PLUGIN_MIGRATIONS.items()}
    if not wanted:
        return {}
    async with db.migration_lock:
        await db.execute(_MIGRATIONS_TABLE)
        rows = await db.fetch_all("SELECT plugin, version FROM plugin_migrations")
        applied = {(row["plugin"], row["version"]) for row in rows}
        done: dict[str, list[str]] = {}
        for plugin, steps in wanted.items():
            for version, script in steps:
                if (plugin, version) in applied:
                    continue
                try:
                    await _apply(db, plugin, version, script)
                except Exception as exc:
                    host.report(PLUGIN_MIGRATIONS.owners(plugin)[-1], f"db.migrations[{plugin}] {version}", exc)
                    break
                logger.info("applied migration %s of plugin %s", version, plugin)
                done.setdefault(plugin, []).append(version)
        return done


async def _apply(db: Database, plugin: str, version: str, script: Script) -> None:
    # A list is taken as it is: a trigger body has semicolons of its own.
    statements = split_statements(script) if isinstance(script, str) else list(script)
    await db.execute_many(
        [
            # Without it SQLite commits every DDL statement by itself.
            ("BEGIN", ()),
            *((statement, ()) for statement in statements),
            (
                "INSERT INTO plugin_migrations (plugin, version, applied_at) VALUES (?, ?, ?)",
                (plugin, version, iso_now()),
            ),
        ]
    )
