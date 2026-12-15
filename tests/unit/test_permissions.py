"""Unit tests: permission policies, auto-decisions and ask/approval flow."""

from __future__ import annotations

import asyncio

import pytest

from agt.events.bus import EventBus
from agt.exceptions import PermissionDeniedError
from agt.permissions.manager import PermissionManager
from agt.permissions.models import PermissionCategory, PermissionPolicyTable
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.persistence.repositories.permissions import PermissionRepository


@pytest.fixture()
async def db(tmp_path) -> Database:
    database = Database(tmp_path / "p.db")
    await database.connect()
    await Migrator(database).migrate()
    yield database
    await database.close()


def make_manager(db, overrides=None, timeout=None) -> PermissionManager:
    bus = EventBus()
    from agt.events.store import EventStore
    from agt.persistence.repositories.events import EventRepository

    store = EventStore(EventRepository(db))
    from agt.events.dispatcher import EventDispatcher

    dispatcher = EventDispatcher(store, bus)
    return PermissionManager(db_repo(db), dispatcher.emit, policy_overrides=overrides, request_timeout=timeout)


def db_repo(db):
    return PermissionRepository(db)


async def test_policy_table_defaults():
    table = PermissionPolicyTable()
    assert table.decide(PermissionCategory.SHELL) == "ask"
    assert table.decide(PermissionCategory.FILE_DELETE) == "deny"
    assert table.decide(PermissionCategory.GIT) == "allow"
    assert table.decide("unknown-category") == "ask"


async def test_policy_overrides():
    table = PermissionPolicyTable({"shell": "allow", "network": "deny"})
    assert table.decide("shell") == "allow"
    assert table.decide("network") == "deny"
    snapshot = table.snapshot()
    assert snapshot["shell"] == "allow"


async def test_allow_auto_approves(db):
    manager = make_manager(db, overrides={"git": "allow"})
    result = await manager.request(
        agent_id="a1", session_id="s1", category="git", operation="commit", args={}
    )
    assert result["status"] == "auto_approved"


async def test_deny_raises(db):
    manager = make_manager(db, overrides={"shell": "deny"})
    with pytest.raises(PermissionDeniedError):
        await manager.request(
            agent_id="a1", session_id="s1", category="shell", operation="exec", args={}
        )


async def test_ask_flow_approve(db):
    manager = make_manager(db, overrides={"shell": "ask"})
    task = asyncio.create_task(
        manager.request(
            agent_id="a1", session_id="s1", category="shell", operation="exec", args={"argv": ["ls"]}
        )
    )
    await asyncio.sleep(0.05)
    pending = await manager.list_pending()
    assert len(pending) == 1
    request_id = pending[0]["id"]
    await manager.respond(request_id, True, by="user")
    result = await asyncio.wait_for(task, timeout=2)
    assert result["status"] == "approved"


async def test_ask_flow_reject(db):
    manager = make_manager(db, overrides={"shell": "ask"})
    task = asyncio.create_task(
        manager.request(agent_id="a1", session_id="s1", category="shell", operation="exec", args={})
    )
    await asyncio.sleep(0.05)
    request_id = (await manager.list_pending())[0]["id"]
    await manager.respond(request_id, False)
    result = await asyncio.wait_for(task, timeout=2)
    assert result["status"] == "rejected"


async def test_ask_flow_timeout_denies(db):
    manager = make_manager(db, overrides={"shell": "ask"}, timeout=0.05)
    with pytest.raises(PermissionDeniedError):
        await manager.request(agent_id="a1", session_id="s1", category="shell", operation="exec", args={})


async def test_respond_unknown_request(db):
    manager = make_manager(db)
    from agt.exceptions import NotFoundError

    with pytest.raises(NotFoundError):
        await manager.respond("perm_missing", True)


async def test_double_respond_rejected(db):
    manager = make_manager(db, overrides={"shell": "ask"})
    task = asyncio.create_task(
        manager.request(agent_id="a1", session_id="s1", category="shell", operation="exec", args={})
    )
    await asyncio.sleep(0.05)
    request_id = (await manager.list_pending())[0]["id"]
    await manager.respond(request_id, True)
    await asyncio.wait_for(task, timeout=2)
    from agt.exceptions import NotFoundError

    with pytest.raises(NotFoundError):
        await manager.respond(request_id, True)


def test_permission_config_overrides_are_validated():
    from pydantic import ValidationError

    from agt.config.models import AgtConfig

    config = AgtConfig(permissions={"shell": "deny", "git": "ask"})
    assert config.permissions.model_dump()["shell"] == "deny"
    assert config.permissions.model_dump()["git"] == "ask"
    with pytest.raises(ValidationError, match="permission decisions"):
        AgtConfig(permissions={"shell": "sometimes"})
