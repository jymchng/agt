"""MySQL storage for shared device attempts and app sessions."""

import json
import os
import time
from collections.abc import Iterator
from contextlib import contextmanager

import pymysql
from pymysql.cursors import Cursor

from agt.session_api.sessions import SessionTransaction, key_digest


class MySQLStore:
    def connect(self) -> pymysql.Connection:
        return pymysql.connect(
            host=os.environ["DB_HOST"],
            port=int(os.environ.get("DB_PORT", "3306")),
            user=os.environ["DB_USERNAME"],
            password=os.environ["DB_PASSWORD"],
            database=os.environ["DB_NAME"],
            connect_timeout=5,
            read_timeout=35,
            write_timeout=10,
        )

    def initialize(self) -> None:
        with self.connect() as connection, connection.cursor() as cursor:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS agt_sessions (
                    token BINARY(32) PRIMARY KEY,
                    expires DOUBLE NOT NULL,
                    payload TEXT NOT NULL,
                    INDEX expires_at (expires)
                ) ENGINE=InnoDB
            """)

    @contextmanager
    def transaction(self) -> Iterator[SessionTransaction]:
        with self.connect() as connection, connection.cursor() as cursor:
            yield MySQLTransaction(cursor)
            connection.commit()


class MySQLTransaction:
    def __init__(self, cursor: Cursor) -> None:
        self.cursor = cursor

    def create(self, key: str, expires: float, payload: dict) -> None:
        self.cursor.execute("DELETE FROM agt_sessions WHERE expires <= %s", (time.time(),))
        self.cursor.execute(
            "INSERT INTO agt_sessions (token, expires, payload) VALUES (%s, %s, %s)",
            (key_digest(key), expires, json.dumps(payload)),
        )

    def get(self, key: str, *, lock: bool = False) -> dict | None:
        query = "SELECT payload FROM agt_sessions WHERE token = %s AND expires > %s"
        if lock:
            query += " FOR UPDATE"
        self.cursor.execute(query, (key_digest(key), time.time()))
        row = self.cursor.fetchone()
        return json.loads(row[0]) if row else None

    def update(self, key: str, expires: float, payload: dict) -> None:
        self.cursor.execute(
            "UPDATE agt_sessions SET expires = %s, payload = %s WHERE token = %s",
            (expires, json.dumps(payload), key_digest(key)),
        )

    def delete(self, key: str) -> None:
        self.cursor.execute("DELETE FROM agt_sessions WHERE token = %s", (key_digest(key),))
