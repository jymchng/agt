"""Database migrations.

Each migration is ``(version, sql_script)`` applied atomically and recorded
in ``schema_migrations``. Applying migrations is idempotent.
"""

from __future__ import annotations

import logging

from agt.persistence.database import Database
from agt.plugins import points
from agt.utils import iso_now

logger = logging.getLogger(__name__)

MIGRATE = points.declare(
    "db.migrate", "around", "The database is opened, checked and migrated: (database) -> versions applied."
)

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

MIGRATION_0003_PARITY_CORE = """
ALTER TABLE sessions ADD COLUMN permission_mode TEXT NOT NULL DEFAULT 'default';
ALTER TABLE sessions ADD COLUMN plan_state TEXT NOT NULL DEFAULT '{}';
ALTER TABLE sessions ADD COLUMN context_state TEXT NOT NULL DEFAULT '{}';
ALTER TABLE sessions ADD COLUMN title TEXT;
ALTER TABLE sessions ADD COLUMN parent_session_id TEXT;
ALTER TABLE sessions ADD COLUMN forked_from_message_id TEXT;
ALTER TABLE sessions ADD COLUMN team_id TEXT;
ALTER TABLE sessions ADD COLUMN background INTEGER NOT NULL DEFAULT 0;

CREATE TABLE IF NOT EXISTS turns (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    agent_id TEXT,
    source TEXT NOT NULL DEFAULT 'user',
    prompt TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'queued',
    permission_mode TEXT,
    model TEXT,
    effort TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cache_read_tokens INTEGER,
    cache_write_tokens INTEGER,
    cost_micro_usd INTEGER,
    stop_reason TEXT,
    error TEXT,
    queued_at TEXT NOT NULL,
    started_at TEXT,
    ended_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_turns_session ON turns(session_id, queued_at);

CREATE TABLE IF NOT EXISTS conversation_items (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    agent_id TEXT,
    turn_id TEXT,
    seq INTEGER NOT NULL,
    kind TEXT NOT NULL,
    role TEXT,
    content TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    rewound_at TEXT,
    compacted_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_items_session ON conversation_items(session_id, seq);

CREATE TABLE IF NOT EXISTS session_grants (
    id TEXT PRIMARY KEY,
    session_id TEXT,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL,
    pattern TEXT NOT NULL,
    decision TEXT NOT NULL DEFAULT 'allow',
    created_at TEXT NOT NULL,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_grants_session ON session_grants(session_id, scope);

CREATE TABLE IF NOT EXISTS workspace_trust (
    workspace_path TEXT PRIMARY KEY,
    trusted INTEGER NOT NULL DEFAULT 1,
    recorded_at TEXT NOT NULL,
    recorded_by TEXT
);

CREATE TABLE IF NOT EXISTS permission_rules (
    id TEXT PRIMARY KEY,
    scope TEXT NOT NULL,
    kind TEXT NOT NULL,
    pattern TEXT NOT NULL,
    decision TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS questions (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    agent_id TEXT,
    turn_id TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    answer TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    answered_at TEXT,
    answered_by TEXT
);
CREATE INDEX IF NOT EXISTS idx_questions_status ON questions(session_id, status);

CREATE TABLE IF NOT EXISTS todo_items (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    subject TEXT NOT NULL,
    active_form TEXT,
    status TEXT NOT NULL DEFAULT 'pending',
    position INTEGER NOT NULL DEFAULT 0,
    owner_agent_id TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_todos_session ON todo_items(session_id, position);

CREATE TABLE IF NOT EXISTS monitors (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    agent_id TEXT,
    process_instance_id TEXT,
    description TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'process',
    state TEXT NOT NULL DEFAULT 'running',
    deadline_at TEXT,
    batch_seconds REAL NOT NULL DEFAULT 0.5,
    max_events INTEGER,
    events_seen INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    ended_at TEXT,
    end_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_monitors_session ON monitors(session_id, state);

CREATE TABLE IF NOT EXISTS schedules (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'cron',
    spec TEXT NOT NULL,
    prompt TEXT NOT NULL,
    recurring INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    next_run_at TEXT,
    expires_at TEXT,
    paused INTEGER NOT NULL DEFAULT 0,
    last_run_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(paused, next_run_at);

CREATE TABLE IF NOT EXISTS goals (
    session_id TEXT PRIMARY KEY,
    condition TEXT NOT NULL,
    state TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    last_verdict TEXT,
    attempts INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS usage_records (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    agent_id TEXT,
    turn_id TEXT,
    model TEXT,
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    cache_write_tokens INTEGER NOT NULL DEFAULT 0,
    cost_micro_usd INTEGER,
    priced INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_session ON usage_records(session_id, created_at);

CREATE TABLE IF NOT EXISTS checkpoints (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_id TEXT,
    item_id TEXT,
    prompt TEXT,
    prompt_at TEXT,
    created_at TEXT NOT NULL,
    files TEXT NOT NULL DEFAULT '[]'
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_session ON checkpoints(session_id, created_at);

CREATE TABLE IF NOT EXISTS file_snapshots (
    id TEXT PRIMARY KEY,
    checkpoint_id TEXT NOT NULL,
    path TEXT NOT NULL,
    existed INTEGER NOT NULL DEFAULT 1,
    content TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS settings_values (
    scope TEXT NOT NULL,
    key TEXT NOT NULL,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY (scope, key)
);

CREATE TABLE IF NOT EXISTS pending_inputs (
    id TEXT PRIMARY KEY,
    session_id TEXT NOT NULL,
    turn_id TEXT,
    kind TEXT NOT NULL DEFAULT 'text',
    content TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    delivered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_pending_inputs ON pending_inputs(session_id, turn_id);

CREATE TABLE IF NOT EXISTS session_messages (
    id TEXT PRIMARY KEY,
    sender_session_id TEXT,
    target_session_id TEXT,
    content TEXT NOT NULL,
    kind TEXT NOT NULL DEFAULT 'text',
    read_at TEXT,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_session_messages ON session_messages(target_session_id, read_at);

CREATE TABLE IF NOT EXISTS trust_records (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    payload TEXT NOT NULL DEFAULT '{}',
    decision TEXT NOT NULL DEFAULT 'pending',
    recorded_at TEXT NOT NULL
);
"""

#: Agent definitions (``.agt/agents/*.md``): an agent remembers which one it was
#: spawned from by *name*, so its prompt can be rebuilt after a restart and two
#: agents of one type share a single file.
MIGRATION_0004_AGENT_DEFINITION = """
ALTER TABLE agents ADD COLUMN definition TEXT;
"""


#: ``turn.submit``'s ``payload`` — which carries the structured file references
#: an ``@`` mention produces (COMP-17) — was accepted by the route and then
#: dropped on the floor, because ``turns`` had no column for it. Without it the
#: model saw only the words ``@src/agt/tui/mentions.py`` and had to guess.
MIGRATION_0005_TURN_PAYLOAD = """
ALTER TABLE turns ADD COLUMN payload TEXT NOT NULL DEFAULT '{}';
"""

#: A session's own model and effort (CMD-06). ``NULL`` means "follow the user
#: default, then ``[model]``" — the absence of a choice, not a zero value.
MIGRATION_0006_SESSION_MODEL = """
ALTER TABLE sessions ADD COLUMN model TEXT;
ALTER TABLE sessions ADD COLUMN effort TEXT;
"""


#: A monitor's line filter (STANCE-04): when a pattern is set, only output lines
#: matching it reach the model, so a noisy command can be left running without
#: spending a turn on every burst. ``regex`` records whether the pattern is a
#: regular expression or a plain substring, so the filter can be re-read from the
#: database without having to guess what the user meant.
MIGRATION_0007_MONITOR_PATTERN = """
ALTER TABLE monitors ADD COLUMN pattern TEXT;
ALTER TABLE monitors ADD COLUMN pattern_is_regex INTEGER NOT NULL DEFAULT 0;
"""


#: Whether ``path`` was recorded with every link followed. Then a link found on
#: it later is new, and a rewind does not go through it.
MIGRATION_0008_SNAPSHOT_RESOLVED = """
ALTER TABLE file_snapshots ADD COLUMN resolved INTEGER NOT NULL DEFAULT 0;
"""


#: The tools an agent may use, worked out when it is created
#: (:mod:`agt.agents.tool_limits`). ``NULL`` is no limit, except beside a
#: ``definition``: the daemon fills those in when it starts.
MIGRATION_0009_AGENT_TOOLS = """
ALTER TABLE agents ADD COLUMN tools TEXT;
"""


MIGRATIONS: list[tuple[str, str]] = [
    ("0001_init", MIGRATION_0001_INIT),
    ("0002_session_execution_config", MIGRATION_0002_NOTIFICATION_PREFERENCES),
    ("0003_parity_core", MIGRATION_0003_PARITY_CORE),
    ("0004_agent_definition", MIGRATION_0004_AGENT_DEFINITION),
    ("0005_turn_payload", MIGRATION_0005_TURN_PAYLOAD),
    ("0006_session_model", MIGRATION_0006_SESSION_MODEL),
    ("0007_monitor_pattern", MIGRATION_0007_MONITOR_PATTERN),
    ("0008_snapshot_resolved", MIGRATION_0008_SNAPSHOT_RESOLVED),
    ("0009_agent_tools", MIGRATION_0009_AGENT_TOOLS),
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
            statements = split_statements(script)
            # ``ALTER TABLE … ADD COLUMN`` is not replay-safe, and a migration
            # can legitimately find its column already there: SQLite DDL
            # auto-commits, so a crash between the ALTER and the version insert
            # leaves the schema ahead of ``schema_migrations``, and a database
            # written by an earlier number of this same migration carries the
            # column under a different version name. Either way the honest read
            # is "the schema change is in", so the column is skipped rather than
            # failing every future daemon start with "duplicate column name".
            planned: list[tuple[str, tuple]] = []
            for statement in statements:
                target = _add_column_target(statement)
                if target is not None and await _column_exists(self.db, *target):
                    logger.info(
                        "migration %s: %s.%s already exists, skipping",
                        version,
                        target[0],
                        target[1],
                    )
                    continue
                planned.append((statement, ()))
            await self.db.execute_many(
                [*planned, ("INSERT INTO schema_migrations (version, applied_at) VALUES (?, ?)", (version, iso_now()))]
            )
            newly_applied.append(version)
        return newly_applied

    async def migrate(self) -> list[str]:
        """Connect if needed, apply migrations, and handle corruption explicitly."""
        return await points.call(MIGRATE, self._migrate, self.db)

    async def _migrate(self, _database: Database) -> list[str]:
        if not self.db.connected:
            await self.db.connect()
        healthy = await self.db.integrity_check()
        if not healthy:
            logger.error("database integrity check failed at %s", self.db.path)
            raise RuntimeError(
                f"database corruption detected at {self.db.path}; "
                "restore from a backup or move the file aside"
            )
        applied = await self.apply_all()
        # Plugins last: their tables may refer to agt's, never the reverse.
        from agt.persistence.plugin_data import apply_plugin_migrations

        await apply_plugin_migrations(self.db)
        return applied


def _add_column_target(statement: str) -> tuple[str, str] | None:
    """``ALTER TABLE t ADD COLUMN c …`` → ``(t, c)``; anything else → ``None``."""
    import re

    match = re.match(
        r"^\s*ALTER\s+TABLE\s+(\w+)\s+ADD\s+COLUMN\s+(\w+)",
        statement,
        re.IGNORECASE,
    )
    if match is None:
        return None
    return match.group(1), match.group(2)


async def _column_exists(db, table: str, column: str) -> bool:
    rows = await db.fetch_all(f"PRAGMA table_info({table})")
    return any(str(row["name"]).lower() == column.lower() for row in rows)


def split_statements(script: str) -> list[str]:
    """Split a SQL script on semicolons, keeping non-empty statements."""
    statements = [statement.strip() for statement in script.split(";")]
    return [statement for statement in statements if statement]
