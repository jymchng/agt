"""Copies agt's database every day, and when the daemon stops.

    [plugins.settings.backup]
    hours = 24
    keep = 7
    directory = "~/agt-backups"         # default: backups/ next to the database

Shows: a background service, an event, and settings.
"""

import asyncio
import contextlib
import sqlite3
from datetime import datetime
from pathlib import Path

version = "1.0"


def activate(api):
    seconds = float(api.config.get("hours", 24)) * 3600
    keep = max(1, int(api.config.get("keep", 7)))

    def copy(database):
        folder = Path(api.config.get("directory") or database.parent / "backups").expanduser()
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        target = folder / f"agt-{datetime.now():%Y%m%d-%H%M%S-%f}.db"
        target.touch(mode=0o600)  # it holds every conversation
        with contextlib.closing(sqlite3.connect(database)) as now, contextlib.closing(sqlite3.connect(target)) as then:
            now.backup(then)  # consistent while the daemon goes on writing
        for old in sorted(folder.glob("agt-*.db"))[:-keep]:
            old.unlink()
        api.log.info("database copied to %s", target)

    async def back_up(runtime):
        await asyncio.to_thread(copy, Path(runtime.config.runtime.database_path))

    async def daily(runtime):
        while True:
            try:
                await back_up(runtime)
            except (OSError, sqlite3.Error) as exc:  # a full disk today may not be one tomorrow
                api.log.warning("no backup: %s", exc)
            await asyncio.sleep(seconds)

    api.registry("runtime.services").add("backup", daily)

    @api.on("runtime.stopping")
    async def last_one(runtime, **_):
        await back_up(runtime)
