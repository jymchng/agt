"""Database migrations.

Each migration is ``(version, sql_script)`` applied atomically and recorded
in ``schema_migrations``. Applying migrations is idempotent.
"""

from __future__ import annotations

import logging

from agt.persistence.database import Database
from agt.utils import iso_now

logger = logging.getLogger(__name__)

MIGRATION_0001_INIT = """
CREATE TABLE IF NOT EXISTS sessions (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    root_agent_id TEXT,
    workspace_id TEXT,
    prompt TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_status ON sessions(status);

CREATE TABLE IF NOT EXISTS agents (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    parent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    name TEXT NOT NULL,
    role TEXT,
    status TEXT NOT NULL DEFAULT 'created',
    model TEXT,
    workspace_path TEXT,
    worktree_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_agents_session ON agents(session_id);
CREATE INDEX IF NOT EXISTS idx_agents_parent ON agents(parent_id);
CREATE INDEX IF NOT EXISTS idx_agents_status ON agents(status);

CREATE TABLE IF NOT EXISTS processes (
    instance_id TEXT PRIMARY KEY,
    agent_id TEXT NOT NULL,
    session_id TEXT,
    os_pid INTEGER,
    parent_instance_id TEXT,
    status TEXT NOT NULL,
    argv TEXT NOT NULL DEFAULT '[]',
    restart_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    last_heartbeat TEXT,
    exit_code INTEGER,
    exit_at TEXT,
    exit_signal TEXT
);
CREATE INDEX IF NOT EXISTS idx_processes_agent ON processes(agent_id);
CREATE INDEX IF NOT EXISTS idx_processes_status ON processes(status);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    agent_id TEXT REFERENCES agents(id) ON DELETE SET NULL,
    parent_task_id TEXT REFERENCES tasks(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    progress REAL NOT NULL DEFAULT 0,
    result TEXT,
    failure_reason TEXT,
    depends_on TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_session ON tasks(session_id);
CREATE INDEX IF NOT EXISTS idx_tasks_agent ON tasks(agent_id);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);

CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL UNIQUE,
    event_type TEXT NOT NULL,
    session_id TEXT,
    agent_id TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, seq);
CREATE INDEX IF NOT EXISTS idx_events_type ON events(event_type, seq);
CREATE INDEX IF NOT EXISTS idx_events_agent ON events(agent_id, seq);

CREATE TABLE IF NOT EXISTS conversations (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    agent_id TEXT,
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_conversations_session ON conversations(session_id, created_at);

CREATE TABLE IF NOT EXISTS workspaces (
    id TEXT PRIMARY KEY,
    path TEXT NOT NULL UNIQUE,
    name TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS worktrees (
    id TEXT PRIMARY KEY,
    workspace_id TEXT NOT NULL REFERENCES workspaces(id) ON DELETE CASCADE,
    agent_id TEXT,
    path TEXT NOT NULL,
    branch TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    removed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_worktrees_workspace ON worktrees(workspace_id);
CREATE INDEX IF NOT EXISTS idx_worktrees_agent ON worktrees(agent_id);

CREATE TABLE IF NOT EXISTS permission_requests (
    id TEXT PRIMARY KEY,
    session_id TEXT,
    agent_id TEXT,
    category TEXT NOT NULL,
    operation TEXT NOT NULL,
    args TEXT NOT NULL DEFAULT '{}',
    reason TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    resolved_at TEXT,
    resolved_by TEXT,
    note TEXT
);
CREATE INDEX IF NOT EXISTS idx_permissions_status ON permission_requests(status);

CREATE TABLE IF NOT EXISTS broker_queues (
    name TEXT PRIMARY KEY,
    durable INTEGER NOT NULL DEFAULT 1,
    capacity INTEGER NOT NULL,
    visibility_timeout REAL,
    max_retries INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS broker_messages (
    message_id TEXT NOT NULL,
    queue TEXT NOT NULL,
    payload TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending',
    retries INTEGER NOT NULL DEFAULT 0,
    max_retries INTEGER,
    created_at TEXT NOT NULL,
    expire_at TEXT,
    visible_at TEXT,
    PRIMARY KEY (message_id, queue)
);
CREATE INDEX IF NOT EXISTS idx_broker_messages_state ON broker_messages(queue, state);
"""

MIGRATION_0002_NOTIFICATION_PREFERENCES = """
ALTER TABLE sessions ADD COLUMN execution_config TEXT NOT NULL DEFAULT '{}';
"""

MIGRATIONS: list[tuple[str, str]] = [
    ("0001_init", MIGRATION_0001_INIT),
    ("0002_session_execution_config", MIGRATION_0002_NOTIFICATION_PREFERENCES),
]


class Migrator:
    """Applies pending migrations in order inside transactions."""

    def __init__(self, db: Database) -> None:
        self.db = db

    async def applied_versions(self) -> list[str]:
        rows = await self.db.fetch_all(
            "SELECT version FROM schema_migrations ORDER BY version"
        )
        return [row["version"] for row in rows]

    async def apply_all(self) -> list[str]:
        """Apply all pending migrations; returns versions applied this run."""
        await self.db.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations ("
            "version TEXT PRIMARY KEY, applied_at TEXT NOT NULL)"
        )
        applied = set(await self.applied_versions())
        newly_applied: list[str] = []
        for version, script in MIGRATIONS:
            if version in applied:
                continue
            logger.info("applying migration %s", version)
            await self.db.execute_many(
                [(stmt, ()) for stmt in _split_statements(script)]
                + [
                    (
                        "INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)",
                        (version, iso_now()),
                    )
                ]
            )
            newly_applied.append(version)
        return newly_applied

    async def migrate(self) -> list[str]:
        """Connect if needed, apply migrations, and handle corruption explicitly."""
        if not self.db.connected:
            await self.db.connect()
        healthy = await self.db.integrity_check()
        if not healthy:
            logger.error("database integrity check failed at %s", self.db.path)
            raise RuntimeError(
                f"database corruption detected at {self.db.path}; "
                "restore from a backup or move the file aside"
            )
        return await self.apply_all()


def _split_statements(script: str) -> list[str]:
    """Split a SQL script on semicolons, keeping non-empty statements."""
    statements = [statement.strip() for statement in script.split(";")]
    return [statement for statement in statements if statement]
