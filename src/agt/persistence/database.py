"""Async SQLite access with durability settings, transactions and backups."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import aiosqlite

from agt.exceptions import PersistenceError
from agt.plugins import points, registry

logger = logging.getLogger(__name__)

BUSY_TIMEOUT_MS = 5000

PRAGMAS = registry(
    "db.pragmas",
    {
        "journal_mode": "WAL",
        "foreign_keys": "ON",
        "busy_timeout": str(BUSY_TIMEOUT_MS),
        "synchronous": "NORMAL",
    },
    "SQLite pragmas set on a new connection, in order: name -> value.",
)

CONNECTED = points.declare(
    "db.connected",
    "event",
    "A connection was opened, before any query: load extensions, add functions (context: database, connection).",
)
WRITE = points.declare(
    "db.write", "around", "Statements are written in one transaction: ([(sql, params), …])."
)
READ = points.declare("db.read", "around", "Rows are read: (sql, params, one: bool) -> list of dicts.")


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
        #: Held while plugin migrations run: a start and a reload may both ask.
        self.migration_lock = asyncio.Lock()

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
            for name, value in PRAGMAS.items():
                await self._conn.execute(f"PRAGMA {name}={value}")
            await self._conn.commit()
        except Exception as exc:
            raise PersistenceError(f"cannot open database at {self.path}: {exc}") from exc
        await points.emit_async(CONNECTED, database=self, connection=self._conn)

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
        await points.call(WRITE, self._write, [(sql, params)])

    async def _write(self, statements: list[tuple[str, tuple | list]]) -> None:
        if len(statements) != 1:
            await self._transaction(statements)
            return
        sql, params = statements[0]
        conn = self._require_conn()
        async with self._write_lock:
            try:
                await conn.execute(sql, params)
                await conn.commit()
            except Exception as exc:
                raise PersistenceError(f"execute failed: {exc} (sql={sql!r})") from exc

    async def execute_many(self, statements: list[tuple[str, tuple | list]]) -> None:
        """Run several write statements atomically in one transaction."""
        await points.call(WRITE, self._transaction, statements)

    async def _transaction(self, statements: list[tuple[str, tuple | list]]) -> None:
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
        rows = await points.call(READ, self._read, sql, params, True)
        return rows[0] if rows else None

    async def fetch_all(self, sql: str, params: tuple | list = ()) -> list[dict]:
        return await points.call(READ, self._read, sql, params, False)

    async def _read(self, sql: str, params: tuple | list, one: bool) -> list[dict]:
        conn = self._require_conn()
        conn.row_factory = aiosqlite.Row
        async with conn.execute(sql, params) as cursor:
            if one:
                row = await cursor.fetchone()
                return [] if row is None else [dict(row)]
            return [dict(row) for row in await cursor.fetchall()]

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
