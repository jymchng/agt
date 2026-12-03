"""Async SQLite access with durability settings, transactions and backups."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import aiosqlite

from agt.exceptions import PersistenceError

logger = logging.getLogger(__name__)

BUSY_TIMEOUT_MS = 5000


class Database:
    """A single async SQLite connection shared by the runtime.

    All writes are serialized through an internal asyncio lock so callers
    never block the event loop and never interleave transactions. Reads run
    concurrently with the same connection (SQLite serializes internally).
    """

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self._conn: aiosqlite.Connection | None = None
        self._write_lock = asyncio.Lock()

    @property
    def connected(self) -> bool:
        return self._conn is not None

    async def connect(self) -> None:
        """Open the connection and apply durability pragmas."""
        if self._conn is not None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._conn = await aiosqlite.connect(self.path)
            await self._conn.execute("PRAGMA journal_mode=WAL")
            await self._conn.execute("PRAGMA foreign_keys=ON")
            await self._conn.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
            await self._conn.execute("PRAGMA synchronous=NORMAL")
            await self._conn.commit()
        except Exception as exc:
            raise PersistenceError(f"cannot open database at {self.path}: {exc}") from exc

    async def close(self) -> None:
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise PersistenceError("database is not connected")
        return self._conn

    async def execute(self, sql: str, params: tuple | list = ()) -> None:
        """Run a single write statement inside the write lock and commit."""
        conn = self._require_conn()
        async with self._write_lock:
            try:
                await conn.execute(sql, params)
                await conn.commit()
            except Exception as exc:
                raise PersistenceError(f"execute failed: {exc} (sql={sql!r})") from exc

    async def execute_many(self, statements: list[tuple[str, tuple | list]]) -> None:
        """Run several write statements atomically in one transaction."""
        conn = self._require_conn()
        async with self._write_lock:
            try:
                for sql, params in statements:
                    await conn.execute(sql, params)
                await conn.commit()
            except Exception as exc:
                await conn.rollback()
                raise PersistenceError(f"transaction failed: {exc}") from exc

    async def fetch_one(self, sql: str, params: tuple | list = ()) -> dict | None:
        conn = self._require_conn()
        conn.row_factory = aiosqlite.Row
        async with conn.execute(sql, params) as cursor:
            row = await cursor.fetchone()
        return dict(row) if row is not None else None

    async def fetch_all(self, sql: str, params: tuple | list = ()) -> list[dict]:
        conn = self._require_conn()
        conn.row_factory = aiosqlite.Row
        async with conn.execute(sql, params) as cursor:
            rows = await cursor.fetchall()
        return [dict(row) for row in rows]

    async def backup(self, destination: str | Path) -> None:
        """Create a consistent backup using SQLite ``VACUUM INTO``."""
        dest = Path(destination)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            dest.unlink()
        await self.execute("VACUUM INTO ?", (str(dest),))
        logger.info("database backed up to %s", dest)

    async def integrity_check(self) -> bool:
        """Run ``PRAGMA integrity_check``; return True when healthy."""
        row = await self.fetch_one("PRAGMA integrity_check")
        return bool(row) and str(next(iter(row.values()))).lower() == "ok"
