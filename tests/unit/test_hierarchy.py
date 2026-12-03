"""Unit tests: agent hierarchy depth, tree rendering and limits."""

from __future__ import annotations

import pytest

from agt.agents.hierarchy import Hierarchy
from agt.config.models import AgentsSection
from agt.exceptions import LimitExceededError, NotFoundError
from agt.persistence.database import Database
from agt.persistence.migrations import Migrator
from agt.persistence.repositories.agents import AgentRepository
from agt.persistence.repositories.sessions import SessionRepository


async def insert_agent(repo: AgentRepository, agent_id: str, parent_id: str | None, session_id="s1") -> None:
    await repo.insert(
        agent_id=agent_id,
        session_id=session_id,
        parent_id=parent_id,
        name=agent_id.split("_")[-1],
        role=None,
        status="idle",
        model=None,
        workspace_path=None,
        worktree_id=None,
    )


@pytest.fixture()
async def repo(tmp_path) -> AgentRepository:
    db = Database(tmp_path / "h.db")
    await db.connect()
    await Migrator(db).migrate()
    await SessionRepository(db).insert(
        session_id="s1", name="demo", status="active", root_agent_id=None,
        workspace_id=None, prompt=None,
    )
    yield AgentRepository(db)
    await db.close()


async def test_depth_of_root_and_children(repo):
    hierarchy = Hierarchy(repo, AgentsSection(max_hierarchy_depth=5))
    await insert_agent(repo, "agent_root", None)
    await insert_agent(repo, "agent_child", "agent_root")
    await insert_agent(repo, "agent_grandchild", "agent_child")
    assert await hierarchy.depth_of("agent_root") == 0
    assert await hierarchy.depth_of("agent_child") == 1
    assert await hierarchy.depth_of("agent_grandchild") == 2


async def test_validate_spawn_depth_limit(repo):
    hierarchy = Hierarchy(repo, AgentsSection(max_hierarchy_depth=2))
    await insert_agent(repo, "agent_a", None)
    await insert_agent(repo, "agent_b", "agent_a")
    await insert_agent(repo, "agent_c", "agent_b")
    assert await hierarchy.validate_spawn_depth(None) == 0
    assert await hierarchy.validate_spawn_depth("agent_a") == 1
    assert await hierarchy.validate_spawn_depth("agent_b") == 2
    with pytest.raises(LimitExceededError):
        await hierarchy.validate_spawn_depth("agent_c")


async def test_depth_unknown_agent_raises(repo):
    hierarchy = Hierarchy(repo, AgentsSection())
    with pytest.raises(NotFoundError):
        await hierarchy.depth_of("agent_missing")


async def test_tree_annotation(repo):
    hierarchy = Hierarchy(repo, AgentsSection())
    await insert_agent(repo, "agent_r", None)
    await insert_agent(repo, "agent_c1", "agent_r")
    await insert_agent(repo, "agent_c2", "agent_r")
    tree = await hierarchy.tree("s1")
    depths = {row["id"]: row["depth"] for row in tree}
    assert depths == {"agent_r": 0, "agent_c1": 1, "agent_c2": 1}
    ascii_tree = hierarchy.render_ascii(tree)
    assert "agent_r" in ascii_tree
    assert "agent_c1" in ascii_tree


async def test_count_descendants(repo):
    hierarchy = Hierarchy(repo, AgentsSection())
    await insert_agent(repo, "agent_r", None)
    await insert_agent(repo, "agent_c", "agent_r")
    await insert_agent(repo, "agent_gc", "agent_c")
    assert await hierarchy.count_descendants("agent_r") == 2
