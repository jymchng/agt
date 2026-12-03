"""Unit tests: agent/task/session state machines and models."""

from __future__ import annotations

import pytest

from agt.agents.models import Agent, AgentStatus, validate_transition
from agt.exceptions import StateTransitionError
from agt.sessions.models import Session, validate_session_transition
from agt.tasks.models import (
    Task,
    TaskStatus,
    dependencies_satisfied,
    validate_task_transition,
)


class TestAgentTransitions:
    def test_valid_path(self):
        validate_transition("created", "starting")
        validate_transition("starting", "idle")
        validate_transition("idle", "running")
        validate_transition("running", "completed")

    def test_terminal_states(self):
        with pytest.raises(StateTransitionError):
            validate_transition("completed", "running")
        with pytest.raises(StateTransitionError):
            validate_transition("completed", "completed")
        with pytest.raises(StateTransitionError):
            validate_transition("terminated", "running")

    def test_invalid_jump(self):
        with pytest.raises(StateTransitionError):
            validate_transition("created", "completed")

    def test_failure_allows_termination_only(self):
        validate_transition("failed", "terminated")
        with pytest.raises(StateTransitionError):
            validate_transition("failed", "running")

    def test_interrupted_can_restart(self):
        validate_transition("interrupted", "starting")
        validate_transition("interrupted", "terminated")

    def test_agent_model_roundtrip(self):
        agent = Agent(agent_id="agent_1", session_id="s1", name="main", role="root")
        row = agent.to_dict()
        restored = Agent.from_row(row)
        assert restored.id == agent.id
        assert restored.status is AgentStatus.CREATED
        assert restored.is_active


class TestSessionTransitions:
    def test_active_to_terminal(self):
        for target in ("archived", "suspended", "completed", "failed", "terminated"):
            validate_session_transition("active", target)

    def test_terminated_is_final(self):
        with pytest.raises(StateTransitionError):
            validate_session_transition("terminated", "active")

    def test_suspended_resumes(self):
        validate_session_transition("suspended", "active")

    def test_session_model_roundtrip(self):
        session = Session(session_id="s1", name="demo", prompt="hi")
        restored = Session.from_row({**session.to_dict(), "execution_config": '{"a": 1}'})
        assert restored.execution_config == {"a": 1}


class TestTaskTransitions:
    def test_valid_flow(self):
        validate_task_transition("pending", "ready")
        validate_task_transition("ready", "running")
        validate_task_transition("running", "completed")

    def test_pending_cannot_complete_directly(self):
        with pytest.raises(StateTransitionError):
            validate_task_transition("pending", "completed")

    def test_completed_is_final(self):
        with pytest.raises(StateTransitionError):
            validate_task_transition("completed", "running")

    def test_failed_can_be_retried(self):
        validate_task_transition("failed", "ready")


def test_dependencies_satisfied():
    assert dependencies_satisfied(["a", "b"], lambda dep: "completed" if dep == "a" else "pending") is False
    assert dependencies_satisfied(["a"], {"a": "completed"}) is True
    assert dependencies_satisfied([], {"a": "pending"}) is True


def test_task_model_roundtrip():
    task = Task(task_id="t1", session_id="s1", title="demo", depends_on=["t0"])
    restored = Task.from_row(task.to_dict())
    assert restored.depends_on == ["t0"]
    assert restored.status is TaskStatus.PENDING
