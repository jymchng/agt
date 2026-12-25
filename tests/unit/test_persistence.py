"""Unit tests: database, migrations and repository basics."""

from __future__ import annotations

import pytest

from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.persistence.repositories.broker import BrokerRepository
from agt.persistence.repositories.conversations import ConversationRepository
from agt.persistence.repositories.events import EventRepository
from agt.persistence.repositories.permissions import PermissionRepository
from agt.persistence.repositories.sessions import SessionRepository


@pytest.fixture()
async def db(tmp_path) -> Database:
    database = Database(tmp_path / "test.db")
    await database.connect()
    await Migrator(database).migrate()
    yield database
    await database.close()


async def test_migrations_idempotent(db):
    migrator = Migrator(db)
    applied = await migrator.applied_versions()
    second = await migrator.migrate()
    expected = [
        "0001_init",
        "0002_session_execution_config",
        "0003_parity_core",
        "0004_agent_definition",
        # COMP-17: ``turn.submit``'s payload (the structured ``@`` references)
        # needed a column of its own; it was accepted and dropped before this.
        "0005_turn_payload",
        # CMD-06: a session's own model and effort.
        "0006_session_model",
        # STANCE-04: a monitor's line filter, so an unmatched burst never costs
        # a model turn.
        "0007_monitor_pattern",
        "0008_snapshot_resolved",
        "0009_agent_tools",
    ]
    assert applied == expected
    assert second == []
    fresh = Migrator(Database(db.path.parent / "fresh.db"))
    first = await fresh.migrate()
    assert first == expected


async def test_integrity_check(db):
    assert await db.integrity_check() is True


async def test_transaction_rollback(db):
    await db.execute("CREATE TABLE IF NOT EXISTS scratch (id INTEGER)")
    from agt.exceptions import PersistenceError

    with pytest.raises(PersistenceError):
        await db.execute_many(
            [("INSERT INTO scratch (id) VALUES (?)", (1,)), ("INSERT INTO missing_table VALUES (?)", (2,))]
        )
    rows = await db.fetch_all("SELECT * FROM scratch")
    assert rows == []


async def test_backup(db, tmp_path):
    await db.execute("CREATE TABLE IF NOT EXISTS scratch (id INTEGER)")
    await db.execute("INSERT INTO scratch (id) VALUES (1)")
    dest = tmp_path / "backup.db"
    await db.backup(dest)
    assert dest.exists()


async def test_session_repository(db):
    repo = SessionRepository(db)
    await repo.insert(session_id="s1", name="demo", status="active", root_agent_id=None, workspace_id=None, prompt="hi")
    row = await repo.get("s1")
    assert row["name"] == "demo"
    await repo.update_fields("s1", name="renamed")
    assert (await repo.get("s1"))["name"] == "renamed"
    assert await repo.count_by_status(["active"]) == 1
    await repo.delete("s1")
    assert await repo.get("s1") is None


async def test_event_repository_ordering(db):
    repo = EventRepository(db)
    for i in range(5):
        await repo.append(event_id=f"e{i}", event_type="test.event", session_id="s1", agent_id=None, payload={"i": i})
    rows = await repo.query(session_id="s1", limit=10)
    assert [row["seq"] for row in rows] == [1, 2, 3, 4, 5]
    assert await repo.max_seq() == 5
    page = await repo.query(session_id="s1", limit=2, ascending=False)
    assert len(page) == 2


async def test_conversation_repository(db):
    repo = ConversationRepository(db)
    await repo.append(session_id="s1", agent_id=None, role="user", content="hello")
    await repo.append(session_id="s1", agent_id="a1", role="assistant", content="hi")
    assert len(await repo.list_messages("s1")) == 2
    assert len(await repo.list_messages("s1", agent_id="a1")) == 1


async def test_broker_repository_states(db):
    repo = BrokerRepository(db)
    await repo.save_queue("q1", durable=True, capacity=10, visibility_timeout=1.0, max_retries=2)
    await repo.save_message(message_id="m1", queue="q1", payload={"a": 1}, max_retries=2, expire_at=None)
    assert await repo.message_exists("m1", "q1") is True
    assert await repo.message_exists("m1", "q2") is False
    assert len(await repo.pending_messages("q1")) == 1
    await repo.update_message("m1", "q1", state="inflight")
    assert len(await repo.pending_messages("q1")) == 0
    assert len(await repo.inflight_messages("q1")) == 1
    assert (await repo.queue_depth("q1"))["inflight"] == 1
    await repo.delete_message("m1", "q1")
    assert (await repo.queue_depth("q1"))["total"] == 0
    assert len(await repo.pending_messages_all()) == 0


async def test_permission_repository(db):
    repo = PermissionRepository(db)
    await repo.insert(
        request_id="p1", session_id="s1", agent_id="a1", category="shell", operation="exec", args={}, reason=None
    )
    assert len(await repo.list_pending()) == 1
    await repo.resolve("p1", "approved", "user", note="ok")
    pending = await repo.list_pending()
    assert pending == []
    row = await repo.get("p1")
    assert row["status"] == "approved"
    assert row["note"] == "ok"


async def test_a_migration_whose_column_already_exists_does_not_wedge_the_daemon(tmp_path):
    """The bug the tmux gate found: a replay-safe ADD COLUMN.

    CMD-06's migration was ``0005_session_model`` on one machine and
    ``0006_session_model`` on another (COMP-17 took ``0005`` in between), so the
    live database had the ``sessions.model`` column *and* a version row that the
    new list did not match. SQLite DDL auto-commits, so the ALTER cannot be
    rolled back with the version insert either — every daemon start then failed
    with "duplicate column name: model" and the TUI never came up.

    Applying the migration must notice the column is there and finish the job:
    record the version, start normally, and stay idempotent afterwards.
    """
    from agt.persistence.migrations.manager import MIGRATIONS

    path = tmp_path / "ahead.db"
    database = Database(path)
    await database.connect()
    await Migrator(database).migrate()
    # Simulate the earlier history: the column exists, the 0006 row does not.
    await database.execute("DELETE FROM schema_migrations WHERE version = '0006_session_model'")
    assert "0006_session_model" not in await Migrator(database).applied_versions()

    applied = await Migrator(database).migrate()

    assert applied == ["0006_session_model"]
    assert "0006_session_model" in await Migrator(database).applied_versions()
    assert await Migrator(database).migrate() == []
    columns = [row["name"] for row in await database.fetch_all("PRAGMA table_info(sessions)")]
    assert "model" in columns and "effort" in columns
    assert len([name for name, _ in MIGRATIONS]) == len(set(name for name, _ in MIGRATIONS))
    await database.close()
