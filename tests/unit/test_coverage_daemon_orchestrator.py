"""Coverage for the orchestrator (``agents.orchestrator``) with fakes."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agt.agents.models import AgentStatus
from agt.agents.orchestrator import AgentOrchestrator, _package_checkout, inbox_queue
from agt.config.models import AgtConfig
from agt.exceptions import (
    AuthorizationError,
    LimitExceededError,
    NotFoundError,
    ProcessError,
)


class _Agents:
    def __init__(self):
        self.rows = {}
        self.created = []
        self.transitions = []
        self.active = 0
        self.listed = []

    async def create(self, **kwargs):
        row = {
            "id": f"agent_{len(self.rows) + 1}",
            "status": "created",
            "name": kwargs.get("name", ""),
            "parent_id": kwargs.get("parent_id"),
            **kwargs,
        }
        row.setdefault("model", None)
        self.rows[row["id"]] = row
        self.created.append(kwargs)
        return row

    async def get(self, agent_id):
        return self.rows[agent_id]

    async def transition(self, agent_id, status, reason=None):
        self.transitions.append((agent_id, status, reason))
        row = self.rows[agent_id]
        row["status"] = status.value if hasattr(status, "value") else str(status)
        return row

    async def count_active_global(self):
        return self.active

    async def list(self, session_id=None, statuses=None):
        self.listed.append((session_id, statuses))
        return [row for row in self.rows.values() if session_id is None or row.get("session_id") == session_id]

    @staticmethod
    def is_active_status(status):
        return status in {"created", "starting", "ready", "running", "idle", "waiting", "blocked"}


class _Supervisor:
    def __init__(self):
        self.spawned = []
        self.terminated = []
        self.completed = set()
        self.processes = {}
        self.ready_error = None
        self.terminate_error = None

    async def spawn(self, spec):
        self.spawned.append(spec)
        return SimpleNamespace(instance_id=f"proc_{len(self.spawned)}")

    async def wait_ready(self, agent_id, timeout):
        if self.ready_error is not None:
            raise self.ready_error

    async def terminate_agent(self, agent_id, grace=10.0):
        self.terminated.append(agent_id)
        if self.terminate_error is not None:
            raise self.terminate_error

    def get_by_agent(self, agent_id):
        return self.processes.get(agent_id)

    def mark_completed(self, agent_id):
        self.completed.add(agent_id)


class _Hierarchy:
    def __init__(self, error=None):
        self.checked = []
        self.error = error

    async def validate_spawn_depth(self, parent_id):
        self.checked.append(parent_id)
        if self.error is not None:
            raise self.error
        return 1


class _Repo:
    def __init__(self):
        self.updates = []
        self.rows = []

    async def update_fields(self, agent_id, **fields):
        self.updates.append((agent_id, fields))

    async def list_all(self, statuses=None):
        return list(self.rows)


class _Sessions:
    def __init__(self):
        self.rows = {}
        self.repo_rows = {}
        self.active = []
        self.completed = []
        self.repo = SimpleNamespace(get=self._repo_get)

    async def _repo_get(self, session_id):
        return self.repo_rows.get(session_id)

    async def get(self, session_id):
        return self.rows.get(session_id, {"id": session_id, "status": "active", "prompt": None})

    async def active_session_ids(self):
        return self.active

    async def mark_completed(self, session_id):
        self.completed.append(session_id)


class _Broker:
    def __init__(self):
        self.ensured = []
        self.published = []
        self.queues = SimpleNamespace(ensure=self._ensure)

    async def _ensure(self, name, durable=False):
        self.ensured.append((name, durable))

    async def publish(self, **kwargs):
        self.published.append(kwargs)
        return {"message_id": f"msg_{len(self.published)}"}


class _Workspaces:
    def __init__(self):
        self.worktrees = []
        self.released = []
        self.path = "/workspaces/w1"
        self.by_id = {}

    async def ensure_agent_worktree(self, agent_row):
        return self.worktrees.pop(0) if self.worktrees else None

    async def workspace_path(self, workspace_id):
        return self.path

    async def worktree_by_id(self, worktree_id):
        return self.by_id.get(worktree_id)

    async def release_agent_worktree(self, agent_id, *, cleanup_git=False):
        self.released.append((agent_id, cleanup_git))


class _Conversations:
    def __init__(self):
        self.appended = []

    async def append(self, **kwargs):
        self.appended.append(kwargs)


class _Tasks:
    def __init__(self, rows=None):
        self.rows = rows or []

    async def list_all(self, session_id=None):
        return self.rows


@pytest.fixture()
def config():
    return AgtConfig(
        agents={
            "max_concurrent_agents": 5,
            "spawn_timeout": 1.0,
            "default_restart_policy": "on_failure",
        }
    )


@pytest.fixture()
def env(config):
    values = {
        "config": config,
        "supervisor": _Supervisor(),
        "agents": _Agents(),
        "hierarchy": _Hierarchy(),
        "agents_repo": _Repo(),
        "emitter": _Emitter(),
        "broker": _Broker(),
        "workspaces": _Workspaces(),
        "conversations": _Conversations(),
        "tasks": _Tasks(),
        "sessions": _Sessions(),
        "socket_path": "/run/agt.sock",
    }
    return SimpleNamespace(**values)


class _Emitter:
    def __init__(self):
        self.events = []

    async def __call__(self, event_type, **payload):
        self.events.append((event_type, payload))


def _orchestrator(env, **overrides):
    values = {
        "config": env.config,
        "supervisor": env.supervisor,
        "agent_manager": env.agents,
        "hierarchy": env.hierarchy,
        "agents_repo": env.agents_repo,
        "emitter": env.emitter,
        "broker": env.broker,
        "workspaces": env.workspaces,
        "conversations": env.conversations,
        "tasks": env.tasks,
        "sessions": env.sessions,
        "socket_path": env.socket_path,
    }
    values.update(overrides)
    return AgentOrchestrator(**values)


def _agent_row(agent_id="agent_1", **overrides):
    row = {
        "id": agent_id,
        "session_id": "s1",
        "name": "worker",
        "parent_id": None,
        "model": "m1",
        "workspace_path": None,
        "worktree_id": None,
    }
    row.update(overrides)
    return row


def test_inbox_queue_name():
    assert inbox_queue("agent_1") == "agent:agent_1"


# ── spawning ──────────────────────────────────────────────────────────────
async def test_spawn_root_starts_the_process_and_announces_it(env):
    orchestrator = _orchestrator(env)
    agent = await orchestrator.spawn_root({"id": "s1"})
    assert agent["session_id"] == "s1"
    assert env.agents.created[0]["name"] == "main"
    assert env.agents.created[0]["role"] == "root"
    assert env.agents.created[0]["model"] == env.config.model.name
    assert env.supervisor.spawned
    assert env.broker.ensured == [(inbox_queue(agent["id"]), True)]
    assert env.emitter.events[0][0] == "agent.spawned"
    assert env.emitter.events[0][1]["role"] == "root"


async def test_spawn_root_honours_a_model_override(env):
    orchestrator = _orchestrator(env)
    await orchestrator.spawn_root({"id": "s1"}, model="chosen")
    assert env.agents.created[0]["model"] == "chosen"


async def test_default_model_falls_back_to_the_agents_section(env):
    # Bypass pydantic validation: the section itself refuses an empty name.
    env.config.model.__dict__["name"] = ""
    orchestrator = _orchestrator(env)
    assert orchestrator.default_model == env.config.agents.default_model


async def test_spawn_subagent_checks_depth_and_limits(env):
    parent = await env.agents.create(session_id="s1", name="main", role="root")
    env.hierarchy.error = LimitExceededError("too deep")
    orchestrator = _orchestrator(env)
    with pytest.raises(LimitExceededError):
        await orchestrator.spawn_subagent(parent["id"], "child")

    env.hierarchy.error = None
    env.agents.active = 5
    with pytest.raises(LimitExceededError, match="concurrent agent limit"):
        await orchestrator.spawn_subagent(parent["id"], "child")


async def test_spawn_subagent_from_a_definition(env, tmp_path):
    parent = await env.agents.create(session_id="s1", name="main", role="root")
    env.agents.active = 0
    definition_dir = tmp_path / ".agt" / "agents"
    definition_dir.mkdir(parents=True)
    (definition_dir / "reviewer.md").write_text(
        "---\nname: reviewer\ndescription: Reviews code.\nmodel: defined-model\n---\nReview code.\n"
    )
    env.sessions.rows["s1"] = {"id": "s1", "workspace_id": "w1", "status": "active"}
    env.workspaces.path = str(tmp_path)
    orchestrator = _orchestrator(env)
    agent = await orchestrator.spawn_subagent(parent["id"], "helper", definition="reviewer")
    created = env.agents.created[-1]
    assert created["role"] == "reviewer"
    assert created["model"] == "defined-model"
    assert created["definition"] == "reviewer"
    assert agent["workspace_path"] == env.workspaces.path
    assert env.emitter.events[-1][1]["parent_id"] == parent["id"]


async def test_spawn_subagent_unknown_definition(env):
    parent = await env.agents.create(session_id="s1", name="main", role="root")
    orchestrator = _orchestrator(env)
    with pytest.raises(NotFoundError, match="no agent definition"):
        await orchestrator.spawn_subagent(parent["id"], "helper", definition="ghost")


async def test_workspace_path_for_without_services(env):
    orchestrator = _orchestrator(env, workspaces=None)
    assert await orchestrator._workspace_path_for(_agent_row()) is None
    orchestrator = _orchestrator(env, sessions=None)
    assert await orchestrator._workspace_path_for(_agent_row()) is None
    env.sessions.rows["s1"] = {"id": "s1", "workspace_id": None}
    assert await orchestrator._workspace_path_for(_agent_row()) is None


async def test_start_agent_process_registration_timeout(env):
    env.supervisor.ready_error = ProcessError("no registration")
    orchestrator = _orchestrator(env)
    agent = await env.agents.create(session_id="s1", name="main", role="root")
    with pytest.raises(ProcessError):
        await orchestrator._start_agent_process(agent)
    assert env.agents.transitions[-1] == (agent["id"], AgentStatus.FAILED, "registration timeout")


async def test_start_agent_process_creates_the_worktree(env):
    env.workspaces.worktrees = [{"id": "wt_1", "path": "/tmp/worktree"}]
    orchestrator = _orchestrator(env)
    agent = await env.agents.create(session_id="s1", name="main", role="root")
    await orchestrator._start_agent_process(agent)
    assert ("agent_1", {"worktree_id": "wt_1"}) in env.agents_repo.updates
    spec = env.supervisor.spawned[-1]
    assert spec.cwd == "/tmp/worktree"
    assert spec.env["AGT_WORKTREE_PATH"] == "/tmp/worktree"
    assert env.agents.transitions[-1][1] is AgentStatus.IDLE


async def test_start_agent_process_without_broker_or_workspaces(env):
    orchestrator = _orchestrator(env, broker=None, workspaces=None)
    agent = await env.agents.create(session_id="s1", name="main", role="root")
    await orchestrator._start_agent_process(agent)
    assert env.broker.ensured == []
    assert env.agents_repo.updates[-1] == ("agent_1", {"workspace_path": None})


# ── execution isolation ─────────────────────────────────────────────────
async def test_execution_config_reads_the_session_row(env):
    orchestrator = _orchestrator(env)
    assert await orchestrator._execution_config_for(None) == {}
    assert await orchestrator._execution_config_for("s1") == {}
    env.sessions.repo_rows["s1"] = {"execution_config": None}
    assert await orchestrator._execution_config_for("s1") == {}
    env.sessions.repo_rows["s1"] = {"execution_config": "{broken"}
    assert await orchestrator._execution_config_for("s1") == {}
    env.sessions.repo_rows["s1"] = {"execution_config": json.dumps([1, 2])}
    assert await orchestrator._execution_config_for("s1") == {}
    env.sessions.repo_rows["s1"] = {"execution_config": json.dumps({"backend": "thread"})}
    assert await orchestrator._execution_config_for("s1") == {"backend": "thread"}

    orchestrator = _orchestrator(env, sessions=None)
    assert await orchestrator._execution_config_for("s1") == {}


async def test_apply_session_isolation(env):
    from agt.processes.models import ProcessSpec

    orchestrator = _orchestrator(env)
    spec = ProcessSpec(agent_id="a", session_id="s", argv=["/bin/true"])
    env.sessions.repo_rows["s1"] = {"execution_config": None}
    await orchestrator._apply_session_isolation({"session_id": "s1"}, spec)
    assert spec.backend == ""

    env.sessions.repo_rows["s1"] = {"execution_config": json.dumps({"backend": "nope"})}
    await orchestrator._apply_session_isolation({"session_id": "s1"}, spec)
    assert spec.backend == ""

    env.sessions.repo_rows["s1"] = {"execution_config": json.dumps({"backend": "thread"})}
    await orchestrator._apply_session_isolation({"session_id": "s1"}, spec)
    assert spec.backend == "thread"


async def test_apply_session_isolation_wasmer_paths(env, monkeypatch, tmp_path):
    from agt.processes import sandbox
    from agt.processes.models import ProcessSpec

    checkout = tmp_path / "checkout"
    checkout.mkdir()
    monkeypatch.setattr(sandbox, "sandbox_available", lambda: False)
    orchestrator = _orchestrator(env)
    spec = ProcessSpec(agent_id="a", session_id="s", argv=["/bin/true"])
    env.sessions.repo_rows["s1"] = {"execution_config": json.dumps({"backend": "wasmer"})}
    await orchestrator._apply_session_isolation({"session_id": "s1"}, spec)
    assert spec.backend == ""

    monkeypatch.setattr(sandbox, "sandbox_available", lambda: True)
    monkeypatch.setattr(sandbox, "prepare", lambda spec, checkout=None: False)
    await orchestrator._apply_session_isolation({"session_id": "s1"}, spec)
    assert spec.backend == ""

    prepared = []
    monkeypatch.setattr(sandbox, "prepare", lambda spec, checkout=None: prepared.append(checkout) or True)
    monkeypatch.setattr("agt.agents.orchestrator._package_checkout", lambda: str(checkout))
    await orchestrator._apply_session_isolation({"session_id": "s1"}, spec)
    assert spec.backend == "wasmer"
    assert prepared == [str(checkout)]


# ── spec building ──────────────────────────────────────────────────────
async def test_build_spec_carries_the_agent_environment(env):
    env.config.model.api_key = "sk"
    orchestrator = _orchestrator(env)
    row = _agent_row(
        parent_id="agent_0", model="m2", workspace_path="/workspace", name="worker"
    )
    spec = orchestrator._build_spec(row, "/worktree")
    assert spec.agent_id == "agent_1"
    assert spec.session_id == "s1"
    assert spec.cwd == "/worktree"
    assert spec.restart_policy == "on_failure"
    assert spec.env["AGT_SOCKET_PATH"] == "/run/agt.sock"
    assert spec.env["AGT_PARENT_AGENT_ID"] == "agent_0"
    assert spec.env["AGT_MODEL"] == "m2"
    assert spec.env["AGT_MODEL_API_KEY"] == "sk"
    assert spec.env["AGT_WORKTREE_PATH"] == "/worktree"
    assert spec.env["AGT_WORKSPACE_PATH"] == "/workspace"


async def test_build_spec_adds_the_endpoint_environment(env):
    from agt.ipc.transport import Endpoint

    orchestrator = _orchestrator(env, endpoint=Endpoint("tcp", "127.0.0.1:7777"))
    spec = orchestrator._build_spec(_agent_row(), None)
    assert "AGT_SOCKET_PATH" in spec.env
    assert any(key.startswith("AGT_IPC_") for key in spec.env)
    assert spec.cwd is None


async def test_build_spec_with_a_unix_endpoint_adds_nothing(env):
    from agt.ipc.transport import Endpoint

    orchestrator = _orchestrator(env, endpoint=Endpoint("unix", "/tmp/x.sock"))
    spec = orchestrator._build_spec(_agent_row(), None)
    assert not any(key.startswith("AGT_IPC_") for key in spec.env)


# ── messaging ─────────────────────────────────────────────────────────
async def test_send_to_agent_refuses_cross_session(env):
    orchestrator = _orchestrator(env)
    await env.agents.create(session_id="s1", name="main")
    await env.agents.create(session_id="s2", name="other")
    with pytest.raises(AuthorizationError, match="cross-session"):
        await orchestrator.send_to_agent("agent_2", "hi", sender_agent_id="agent_1")


async def test_send_to_agent_publishes_and_records(env):
    orchestrator = _orchestrator(env)
    target = await env.agents.create(session_id="s1", name="main")
    result = await orchestrator.send_to_agent(target["id"], "hello", sender_agent_id=None)
    assert result["message_id"] == "msg_1"
    assert env.broker.published[0]["queue"] == inbox_queue(target["id"])
    assert env.broker.published[0]["payload"]["kind"] == "user_message"
    assert env.conversations.appended[0]["role"] == "user"
    assert env.emitter.events[-1][0] == "agent.message"

    env.agents.rows[target["id"]]["status"] = AgentStatus.IDLE.value
    await orchestrator.send_to_agent(target["id"], "again", sender_agent_id=target["id"])
    assert env.agents.rows[target["id"]]["status"] == AgentStatus.RUNNING.value
    assert env.conversations.appended[-1]["role"] == "agent"


async def test_send_to_agent_without_conversations(env):
    orchestrator = _orchestrator(env, conversations=None)
    target = await env.agents.create(session_id="s1", name="main")
    await orchestrator.send_to_agent(target["id"], "hello")
    assert len(env.broker.published) == 1


async def test_deliver_prompt_uses_the_prompt_kind(env):
    orchestrator = _orchestrator(env)
    target = await env.agents.create(session_id="s1", name="main")
    await orchestrator.deliver_prompt(target["id"], "do work")
    assert env.broker.published[0]["payload"]["kind"] == "prompt"


# ── lifecycle ─────────────────────────────────────────────────────────
async def test_handle_agent_completed_records_and_notifies_the_parent(env, monkeypatch):
    orchestrator = _orchestrator(env)
    parent = await env.agents.create(session_id="s1", name="main")
    child = await env.agents.create(session_id="s1", name="child", parent_id=parent["id"])
    awaited = []
    monkeypatch.setattr(orchestrator, "_reap_later", lambda agent_id: _record(awaited, agent_id))
    row = await orchestrator.handle_agent_completed(child["id"], "the result")
    assert row["status"] == AgentStatus.COMPLETED.value
    assert env.supervisor.completed == {child["id"]}
    assistant_rows = [
        row for row in env.conversations.appended if row["role"] == "assistant"
    ]
    assert assistant_rows == [
        {
            "session_id": "s1",
            "agent_id": child["id"],
            "role": "assistant",
            "content": "the result",
        }
    ]
    assert env.broker.published[-1]["payload"]["kind"] == "child_result"
    await asyncio.sleep(0)
    assert awaited == [child["id"]]


async def _record(target, value):
    target.append(value)


async def test_handle_agent_completed_without_conversations_or_result(env, monkeypatch):
    orchestrator = _orchestrator(env, conversations=None)
    agent = await env.agents.create(session_id="s1", name="main")
    monkeypatch.setattr(orchestrator, "_reap_later", _noop)
    await orchestrator.handle_agent_completed(agent["id"], None)
    assert env.broker.published == []


async def _noop(*args, **kwargs):
    return None


async def test_handle_agent_failed_notifies_the_parent(env):
    orchestrator = _orchestrator(env)
    parent = await env.agents.create(session_id="s1", name="main")
    child = await env.agents.create(session_id="s1", name="child", parent_id=parent["id"])
    row = await orchestrator.handle_agent_failed(child["id"], "crashed")
    assert row["status"] == AgentStatus.FAILED.value
    assert env.broker.published[-1]["payload"]["kind"] == "child_failed"
    assert "crashed" in env.broker.published[-1]["payload"]["content"]


async def test_handle_agent_failed_without_a_parent(env):
    orchestrator = _orchestrator(env)
    agent = await env.agents.create(session_id="s1", name="main")
    await orchestrator.handle_agent_failed(agent["id"], "")
    assert env.broker.published == []


async def test_reap_later_terminates_a_live_process(env, monkeypatch):
    orchestrator = _orchestrator(env)

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(asyncio, "sleep", no_sleep)
    await orchestrator._reap_later("agent_1")  # no instance
    instance = SimpleNamespace(status=SimpleNamespace(value="running"))
    env.supervisor.processes["agent_1"] = instance
    await orchestrator._reap_later("agent_1")
    assert env.supervisor.terminated == ["agent_1"]

    env.supervisor.terminate_error = NotFoundError("gone")
    await orchestrator._reap_later("agent_1")
    env.supervisor.terminate_error = ProcessError("gone")
    await orchestrator._reap_later("agent_1")

    instance.status = SimpleNamespace(value="exited")
    await orchestrator._reap_later("agent_1")
    assert env.supervisor.terminated == ["agent_1", "agent_1", "agent_1"]


async def test_maybe_complete_session_paths(env):
    orchestrator = _orchestrator(env, sessions=None)
    await orchestrator._maybe_complete_session("s1")

    orchestrator = _orchestrator(env)
    env.sessions.rows["s1"] = {"id": "s1", "status": "terminated"}
    await orchestrator._maybe_complete_session("s1")
    assert env.sessions.completed == []

    env.sessions.rows["s1"] = {"id": "s1", "status": "active"}
    await env.agents.create(session_id="s1", name="active", status="running")
    env.agents.rows["agent_1"]["status"] = "running"
    await orchestrator._maybe_complete_session("s1")
    assert env.sessions.completed == []

    env.agents.rows["agent_1"]["status"] = "completed"
    env.tasks.rows = [{"status": "running"}]
    await orchestrator._maybe_complete_session("s1")
    assert env.sessions.completed == []

    env.tasks.rows = [{"status": "completed"}]
    await orchestrator._maybe_complete_session("s1")
    assert env.sessions.completed == ["s1"]


async def test_maybe_complete_session_idle_status_and_no_tasks(env):
    orchestrator = _orchestrator(env, tasks=None)
    env.sessions.rows["s1"] = {"id": "s1", "status": AgentStatus.IDLE.value}
    await orchestrator._maybe_complete_session("s1")
    assert env.sessions.completed == ["s1"]


# ── control ──────────────────────────────────────────────────────────
async def test_interrupt_and_resume(env):
    orchestrator = _orchestrator(env)
    agent = await env.agents.create(session_id="s1", name="main")
    env.agents.rows[agent["id"]]["status"] = AgentStatus.RUNNING.value
    row = await orchestrator.interrupt_agent(agent["id"])
    assert row["status"] == AgentStatus.WAITING.value
    env.broker.published.clear()
    row = await orchestrator.interrupt_agent(agent["id"])
    assert row["status"] == AgentStatus.WAITING.value
    assert env.broker.published[-1]["payload"]["command"] == "interrupt"

    env.agents.rows[agent["id"]]["status"] = AgentStatus.WAITING.value
    assert (await orchestrator.resume_agent(agent["id"]))["status"] == AgentStatus.RUNNING.value
    env.agents.rows[agent["id"]]["status"] = AgentStatus.BLOCKED.value
    assert (await orchestrator.resume_agent(agent["id"]))["status"] == AgentStatus.RUNNING.value
    env.agents.rows[agent["id"]]["status"] = AgentStatus.IDLE.value
    assert (await orchestrator.resume_agent(agent["id"]))["status"] == AgentStatus.IDLE.value


async def test_terminate_agent_and_session(env):
    orchestrator = _orchestrator(env)
    agent = await env.agents.create(session_id="s1", name="main")
    env.agents.rows[agent["id"]]["status"] = AgentStatus.RUNNING.value
    env.supervisor.terminate_error = NotFoundError("no process")
    row = await orchestrator.terminate_agent(agent["id"])
    assert row["status"] == AgentStatus.TERMINATED.value

    env.agents.rows[agent["id"]]["status"] = AgentStatus.EXITED.value if hasattr(AgentStatus, "EXITED") else "completed"
    row = await orchestrator.terminate_agent(agent["id"])
    assert row["status"] == "completed"

    env.agents.rows[agent["id"]]["status"] = AgentStatus.RUNNING.value
    await orchestrator.terminate_session("s1")
    assert env.workspaces.released == [(agent["id"], True)]


async def test_terminate_session_without_workspaces(env):
    orchestrator = _orchestrator(env, workspaces=None)
    await env.agents.create(session_id="s1", name="main", status="completed")
    await orchestrator.terminate_session("s1")


async def test_resume_session_respawns_a_root(env):
    orchestrator = _orchestrator(env)
    env.sessions.rows["s1"] = {"id": "s1", "status": "active"}
    agent = await env.agents.create(session_id="s1", name="main", model="last-model")
    env.agents.rows[agent["id"]]["status"] = "running"
    await orchestrator.resume_session("s1")
    assert env.supervisor.spawned == []

    env.agents.rows[agent["id"]]["status"] = "completed"
    await orchestrator.resume_session("s1")
    assert env.agents.created[-1]["model"] == "last-model"


# ── recovery ──────────────────────────────────────────────────────────
async def test_recover_without_sessions(env):
    """No session manager means no active session: the agent is interrupted."""
    env.agents_repo.rows = [
        {"id": "a1", "session_id": "s1", "status": "running"},
    ]
    env.agents.rows["a1"] = dict(env.agents_repo.rows[0])
    orchestrator = _orchestrator(env, sessions=None)
    assert await orchestrator.recover() == []
    assert env.agents.transitions == [("a1", AgentStatus.INTERRUPTED, "session inactive")]


async def test_recover_paths(env, monkeypatch):
    env.sessions.active = ["s1"]
    env.agents_repo.rows = [
        {"id": "done", "session_id": "s1", "status": "completed"},
        {"id": "inactive", "session_id": "gone", "status": "running"},
        {"id": "created", "session_id": "s1", "status": "created"},
        {"id": "restart", "session_id": "s1", "status": "running"},
        {"id": "broken", "session_id": "s1", "status": "running"},
    ]
    env.agents.rows.update({row["id"]: dict(row) for row in env.agents_repo.rows})
    orchestrator = _orchestrator(env)

    async def start_from_row(row):
        if row["id"] == "broken":
            raise ProcessError("cannot spawn")

    monkeypatch.setattr(orchestrator, "_start_agent_process_from_row", start_from_row)
    recovered = await orchestrator.recover()
    assert recovered == ["created", "restart"]
    transitions = {agent_id: status for agent_id, status, _ in env.agents.transitions}
    assert transitions["inactive"] == AgentStatus.INTERRUPTED
    assert transitions["broken"] == AgentStatus.FAILED
    assert "done" not in transitions


async def test_recover_swallows_a_failing_failure_transition(env, monkeypatch):
    env.sessions.active = ["s1"]
    env.agents_repo.rows = [{"id": "broken", "session_id": "s1", "status": "running"}]
    env.agents.rows["broken"] = dict(env.agents_repo.rows[0])
    orchestrator = _orchestrator(env)

    async def start_from_row(row):
        raise ProcessError("cannot spawn")

    async def broken_transition(agent_id, status, reason=None):
        if status is AgentStatus.FAILED:
            raise RuntimeError("db gone")
        env.agents.transitions.append((agent_id, status, reason))

    monkeypatch.setattr(orchestrator, "_start_agent_process_from_row", start_from_row)
    monkeypatch.setattr(env.agents, "transition", broken_transition)
    assert await orchestrator.recover() == []


async def test_start_agent_process_from_row(env):
    env.workspaces.by_id["wt_1"] = {"id": "wt_1", "path": "/worktree"}
    env.agents.rows["agent_1"] = _agent_row(worktree_id="wt_1")
    orchestrator = _orchestrator(env)
    await orchestrator._start_agent_process_from_row(_agent_row(worktree_id="wt_1"))
    assert env.supervisor.spawned[-1].cwd == "/worktree"
    assert env.broker.ensured[-1] == (inbox_queue("agent_1"), True)
    assert env.agents.transitions[-1][1] is AgentStatus.IDLE

    env.workspaces.by_id.clear()
    await orchestrator._start_agent_process_from_row(_agent_row(worktree_id="wt_gone"))
    assert env.supervisor.spawned[-1].cwd is None


async def test_start_agent_process_from_row_without_workspaces_or_broker(env):
    orchestrator = _orchestrator(env, workspaces=None, broker=None)
    env.agents.rows["agent_1"] = _agent_row(worktree_id="wt_1")
    await orchestrator._start_agent_process_from_row(_agent_row(worktree_id="wt_1"))
    assert env.supervisor.spawned[-1].cwd is None


# ── inspection ───────────────────────────────────────────────────────
async def test_describe_command(env):
    orchestrator = _orchestrator(env)
    assert await orchestrator.describe_command() == " ".join(env.config.agents.default_agent_command)


async def test_context_for(env):
    orchestrator = _orchestrator(env)
    env.agents.rows["agent_1"] = _agent_row(worktree_id="wt_1")
    env.workspaces.by_id["wt_1"] = {"id": "wt_1", "path": "/worktree"}
    env.sessions.rows["s1"] = {"id": "s1", "status": "active", "prompt": "the prompt"}
    context = await orchestrator.context_for("agent_1")
    assert context["worktree_path"] == "/worktree"
    assert context["prompt"] == "the prompt"
    assert context["inbox_queue"] == "agent:agent_1"
    assert context["parent_id"] is None


async def test_context_for_without_sessions_or_worktree(env):
    orchestrator = _orchestrator(env, sessions=None)
    env.agents.rows["agent_1"] = _agent_row(worktree_id="wt_1")
    context = await orchestrator.context_for("agent_1")
    assert context["prompt"] is None
    assert context["worktree_path"] is None


# ── package checkout ─────────────────────────────────────────────────
def test_package_checkout_finds_a_src_layout(monkeypatch, tmp_path):
    import agt

    root = tmp_path / "project"
    package = root / "src" / "agt"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    monkeypatch.setattr(agt, "__file__", str(package / "__init__.py"))
    assert _package_checkout() == str(root)


def test_package_checkout_finds_a_flat_layout(monkeypatch, tmp_path):
    import agt

    package = tmp_path / "agt"
    package.mkdir()
    (package / "__init__.py").write_text("")
    monkeypatch.setattr(agt, "__file__", str(package / "__init__.py"))
    # The parent directory is not called ``src``, so the flat layout is used.
    assert _package_checkout() == str(tmp_path)


def test_package_checkout_is_none_without_a_checkout(monkeypatch, tmp_path):
    import agt

    package = tmp_path / "site-packages" / "agt_installed"
    package.mkdir(parents=True)
    (package / "__init__.py").write_text("")
    monkeypatch.setattr(agt, "__file__", str(package / "__init__.py"))
    assert _package_checkout() is None
