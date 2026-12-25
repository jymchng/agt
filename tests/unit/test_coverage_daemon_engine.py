"""Coverage for the turn engine's helper and edge paths (``turns.engine``)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from agt.config.models import ModelSection
from agt.exceptions import ProtocolError
from agt.providers.base import Usage
from agt.turns.engine import (
    TurnEngine,
    _head_lines,
    _idem_id,
    _is_protected,
    _merge_roles,
    _trim_data,
    _usage_fields,
)
from agt.turns.tools import subject_for
from agt.workspaces.worktrees import WorktreeManager


# ── pure helpers ─────────────────────────────────────────────────────────
def test_merge_roles_joins_consecutive_text_messages():
    messages = [
        {"role": "user", "content": "one"},
        {"role": "user", "content": "two"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": [{"type": "tool_result"}]},
        {"role": "user", "content": "after tools"},
    ]
    assert _merge_roles(messages) == [
        {"role": "user", "content": "one\n\ntwo"},
        {"role": "assistant", "content": "answer"},
        {"role": "user", "content": [{"type": "tool_result"}]},
        {"role": "user", "content": "after tools"},
    ]
    assert _merge_roles([]) == []


def test_is_protected_covers_system_paths_and_destructive_commands():
    assert _is_protected({"command": "cat /etc/passwd"}) is True
    assert _is_protected({"file_path": "/usr/lib/python"}) is True
    assert _is_protected({"path": "/bin/sh"}) is True
    assert _is_protected({"command": "rm -rf /"}) is True
    assert _is_protected({"command": "rm -rf ~/work"}) is True
    assert _is_protected({"command": "ls -la", "file_path": "src/a.py"}) is False
    assert _is_protected({}) is False


def test_trim_data_truncates_only_long_strings():
    long = "x" * 8001
    trimmed = _trim_data({"long": long, "short": "ok", "number": 3, "exact": "y" * 8000})
    assert trimmed["long"] == "x" * 8000 + "…"
    assert trimmed["short"] == "ok"
    assert trimmed["number"] == 3
    assert trimmed["exact"] == "y" * 8000


def test_subject_for_each_tool_shape():
    assert subject_for("Bash", {"command": "  ls -la  "}) == "ls -la"
    assert subject_for("Read", {"file_path": "a.py"}) == "a.py"
    assert subject_for("Grep", {"pattern": "needle"}) == "needle"
    assert subject_for("Glob", {"path": "src"}) == "src"
    assert subject_for("TodoWrite", {}) == ""


def test_head_lines_and_usage_fields():
    assert _head_lines("a\nb\nc\nd") == ["a", "b", "c"]
    assert _head_lines("a", count=5) == ["a"]
    usage = Usage(input_tokens=1, output_tokens=2, cache_read_tokens=3, cache_write_tokens=4)
    assert _usage_fields(usage) == {
        "input_tokens": 1,
        "output_tokens": 2,
        "cache_read_tokens": 3,
        "cache_write_tokens": 4,
    }


def test_idem_id_is_stable_and_session_scoped():
    first = _idem_id("s1", "key")
    assert first == _idem_id("s1", "key")
    assert first != _idem_id("s2", "key")
    assert first != _idem_id("s1", "other")
    assert first.startswith("turn_")


# ── a small fake runtime ────────────────────────────────────────────────
class _Dispatcher:
    def __init__(self):
        self.events = []

    async def emit(self, event_type, **payload):
        self.events.append((event_type, payload))
        return True


class _Items:
    def __init__(self):
        self.appended = []

    async def append(self, session_id, kind, **kwargs):
        self.appended.append((session_id, kind, kwargs))
        return {"id": "item_1", "seq": len(self.appended)}


class _TurnStore:
    def __init__(self):
        self.enqueued = []
        self.rows = {}

    async def enqueue(self, **kwargs):
        row = {"id": kwargs.get("turn_id") or f"turn_{len(self.enqueued) + 1}", "status": "queued", **kwargs}
        self.enqueued.append(kwargs)
        self.rows[row["id"]] = row
        return row

    async def running(self, session_id):
        return None


class _Skills:
    def __init__(self, error=None):
        self.error = error
        self.workspaces = []

    def index(self, workspace):
        self.workspaces.append(workspace)
        if self.error is not None:
            raise self.error
        return [{"name": "deploy", "description": "ship it"}]


def _runtime(**overrides):
    values = {
        "config": SimpleNamespace(model=ModelSection()),
        "dispatcher": _Dispatcher(),
        "items": _Items(),
        "turn_store": _TurnStore(),
        "skills": _Skills(),
        "db": None,
        "models": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _engine(runtime=None):
    runtime = runtime or _runtime()
    return TurnEngine(runtime, lambda config: None), runtime


def test_current_turn_reads_the_session_lock():
    engine, _runtime = _engine()
    assert engine.current_turn("s1") is None
    lock = SimpleNamespace(_turn_id="turn_1")
    engine._locks["s1"] = lock
    assert engine.current_turn("s1") == "turn_1"
    lock_no_id = SimpleNamespace()
    engine._locks["s2"] = lock_no_id
    assert engine.current_turn("s2") is None


def test_is_running_checks_the_task_state():
    engine, _ = _engine()

    class _Task:
        def __init__(self, done):
            self._done = done

        def done(self):
            return self._done

    assert engine.is_running("s1") is False
    engine._running["s1"] = _Task(False)
    assert engine.is_running("s1") is True
    engine._running["s1"] = _Task(True)
    assert engine.is_running("s1") is False


def test_tools_for_reads_a_list_a_json_string_or_nothing():
    engine, _ = _engine()
    assert [tool.name for tool in engine._tools_for("s1", {"tools": ["Read"]})] == ["Read"]
    assert [tool.name for tool in engine._tools_for("s1", {"tools": '["Read", "Grep"]'})] == ["Read", "Grep"]
    assert engine._tools_for("s1", {"tools": "[broken"}) == []  # what cannot be read gives nothing
    assert engine._tools_for("s1", {"tools": []}) == []
    assert len(engine._tools_for("s1", {})) > 2


async def test_skills_index_degrades_instead_of_failing():
    engine, runtime = _engine()
    assert [row["name"] for row in await engine._skills_index("/w")] == ["deploy"]
    assert runtime.skills.workspaces == ["/w"]
    runtime.skills = _Skills(error=RuntimeError("bad manifest"))
    assert await engine._skills_index("/w") == []
    runtime.skills = None
    assert await engine._skills_index("/w") == []


def test_with_references_returns_the_words_when_nothing_renders():
    engine, _ = _engine()
    item = {"content": "hello", "payload": {}}
    assert engine._with_references(item, "/workspace") == "hello"
    item = {"content": "hello", "payload": {"references": [{"path": "a.py"}]}}
    assert engine._with_references(item, None) == "hello"
    # References that survive the truthiness check but not the path filter.
    filtered = {"content": "hello", "payload": {"references": [{"kind": "file"}]}}
    assert engine._with_references(filtered, "/workspace") == "hello"


def test_with_references_renders_a_real_file(tmp_path):
    (tmp_path / "a.py").write_text("print('hi')\n")
    engine, _ = _engine()
    item = {
        "content": "look at this",
        "payload": {"references": [{"path": "a.py", "kind": "file"}, {"path": ""}, "junk"]},
    }
    rendered = engine._with_references(item, str(tmp_path))
    assert rendered.startswith("look at this\n\n")
    assert "print('hi')" in rendered


async def test_snapshot_files_only_for_editing_tools(tmp_path):
    created = []

    class _Checkpoints:
        async def create(self, **kwargs):
            created.append(kwargs)

    runtime = _runtime(checkpoints=_Checkpoints())
    engine, _ = _engine(runtime)

    async def resolve(session_id):
        return str(tmp_path)

    runtime._resolve_session_workspace = resolve
    runtime._validate_tool_path = WorktreeManager.validate_within_workspace
    read_tool = SimpleNamespace(edits_files=False)
    edit_tool = SimpleNamespace(edits_files=True)
    await engine._snapshot_files("s1", {"prompt": "p", "id": "t1"}, read_tool, {"file_path": "a"})
    assert created == []
    await engine._snapshot_files("s1", {"prompt": "p", "id": "t1"}, edit_tool, {})
    assert created == []
    await engine._snapshot_files(
        "s1", {"prompt": "p", "id": "t1"}, edit_tool, {"file_path": "a.py"}
    )
    assert created[-1]["files"] == [str(tmp_path / "a.py")]
    await engine._snapshot_files(
        "s1", {"prompt": "p", "id": "t1"}, edit_tool, {"path": str(tmp_path / "b.py")}
    )
    assert created[-1]["files"] == [str(tmp_path / "b.py")]
    # The tool is refused a path outside the workspace; a rewind must not have it.
    before = len(created)
    await engine._snapshot_files(
        "s1", {"prompt": "p", "id": "t1"}, edit_tool, {"path": "/absolute/a.py"}
    )
    assert len(created) == before

    async def no_root(session_id):
        return None

    runtime._resolve_session_workspace = no_root
    before = len(created)
    await engine._snapshot_files("s1", {"prompt": "p", "id": "t1"}, edit_tool, {"file_path": "a.py"})
    assert len(created) == before


async def test_output_emitter_emits_the_tool_output():
    engine, runtime = _engine()
    emit = engine._output_emitter("s1", {"id": "a1"}, "exec_1", "Bash")
    await emit("line one")
    event, payload = runtime.dispatcher.events[-1]
    assert event == "tool.execution.output"
    assert payload == {
        "session_id": "s1",
        "agent_id": "a1",
        "execution_id": "exec_1",
        "tool": "Bash",
        "output": "line one",
    }


def test_cost_is_none_without_prices_and_computed_with_them():
    engine, runtime = _engine()
    usage = Usage(input_tokens=1_000_000, output_tokens=500_000, cache_read_tokens=100, cache_write_tokens=200)
    assert engine._cost("m", usage) is None
    runtime.config.model.input_price = 3.0
    runtime.config.model.output_price = 15.0
    assert engine._cost("m", usage) == 10_500_000
    runtime.config.model.cache_read_price = 0.3
    runtime.config.model.cache_write_price = 3.75
    assert engine._cost("m", usage) == 10_500_780


def test_model_config_resolution_order():
    engine, runtime = _engine()
    cfg = engine._model_config({"model": "turn-model"}, {"model": "agent-model"})
    assert cfg.name == "turn-model"
    assert cfg.thinking_budget is None
    cfg = engine._model_config(
        {}, {"model": "agent-model"}, resolved={"model": "session-model", "effort": "high"}
    )
    assert cfg.name == "session-model"
    assert cfg.effort == "high"
    assert cfg.thinking_budget is not None
    cfg = engine._model_config({}, {"model": "agent-model"})
    assert cfg.name == "agent-model"
    cfg = engine._model_config({}, {})
    assert cfg.name == runtime.config.model.name


async def test_agent_for_prefers_the_turn_agent_then_root_then_first_row():
    engine, runtime = _engine()

    class _Agents:
        def __init__(self):
            self.rows = {"a1": {"id": "a1"}, "root": {"id": "root"}}

        async def get(self, agent_id):
            return self.rows.get(agent_id)

    class _Sessions:
        def __init__(self, root):
            self.root = root

        async def get(self, session_id):
            return {"id": session_id, "root_agent_id": self.root}

    runtime.agents = _Agents()
    runtime.sessions = _Sessions("root")
    assert await engine._agent_for("s1", "a1") == {"id": "a1"}
    assert await engine._agent_for("s1", "missing") == {"id": "root"}
    runtime.sessions = _Sessions(None)

    class _Db:
        async def fetch_one(self, sql, params):
            return {"id": "first"}

    runtime.db = _Db()
    assert await engine._agent_for("s1", None) == {"id": "first"}

    class _EmptyDb:
        async def fetch_one(self, sql, params):
            return None

    runtime.db = _EmptyDb()
    with pytest.raises(ProtocolError, match="has no agent"):
        await engine._agent_for("s1", None)


async def test_checkpoint_failures_are_swallowed():
    class _Checkpoints:
        async def create(self, **kwargs):
            raise RuntimeError("disk full")

    engine, _ = _engine(_runtime(checkpoints=_Checkpoints()))
    await engine._checkpoint("s1", {"prompt": "p", "id": "t1"})

    created = []

    class _Good:
        async def create(self, **kwargs):
            created.append(kwargs)

    engine, _ = _engine(_runtime(checkpoints=_Good()))
    await engine._checkpoint("s1", {"prompt": "p", "id": "t1"})
    assert created == [{"session_id": "s1", "prompt": "p", "turn_id": "t1", "files": []}]


async def test_append_user_item_keeps_valid_references_only():
    engine, runtime = _engine()
    turn = {
        "id": "t1",
        "source": "user",
        "prompt": "look at @a.py",
        "payload": {"references": [{"path": "a.py", "kind": "file"}, {"path": ""}, "junk"]},
    }
    await engine._append_user_item("s1", turn, "a1")
    session_id, kind, kwargs = runtime.items.appended[-1]
    assert (session_id, kind) == ("s1", "user")
    assert kwargs["content"] == "look at @a.py"
    assert kwargs["payload"] == {
        "source": "user",
        "references": [{"path": "a.py", "kind": "file"}],
    }
    await engine._append_user_item("s1", {**turn, "payload": None}, "a1")
    assert runtime.items.appended[-1][2]["payload"] == {"source": "user"}


async def test_inject_queued_delivers_one_pending_input():
    rows = [{"id": "pi_1", "content": "queued words"}]
    executed = []

    class _Db:
        async def fetch_one(self, sql, params):
            return rows.pop(0) if rows else None

        async def execute(self, sql, params):
            executed.append((sql, params))

    runtime = _runtime(db=_Db())
    engine, _ = _engine(runtime)
    await engine._inject_queued("s1", {"id": "t1"}, {"id": "a1"})  # nothing pending
    await engine._inject_queued("s1", {"id": "t1"}, {"id": "a1"})
    assert executed == [
        ("UPDATE pending_inputs SET delivered_at = datetime('now') WHERE id = ?", ("pi_1",))
    ]
    assert runtime.items.appended[-1][2]["payload"] == {"queued_command": True}
    assert runtime.dispatcher.events[-1][0] == "turn.queued_delivered"


async def test_wait_idle_swallows_a_failing_task():
    engine, _ = _engine()

    class _Task:
        def __init__(self, error):
            self.error = error
            self.done_ = False

        def done(self):
            return False

        def __await__(self):
            async def inner():
                if self.error:
                    raise self.error
                return "ok"

            return inner().__await__()

    await engine.wait_idle("s1")  # nothing running
    engine._running["s1"] = _Task(RuntimeError("turn failed"))
    await engine.wait_idle("s1")
    engine._running["s1"] = _Task(None)
    await engine.wait_idle("s1")


async def test_submit_replays_an_idempotent_turn():
    class _Db:
        async def fetch_one(self, sql, params):
            assert params[0] == _idem_id("s1", "key")
            return {"id": params[0], "status": "queued"}

    engine, runtime = _engine(_runtime(db=_Db()))
    row = await engine.submit("s1", "hello", idempotency_key="key")
    assert row["replayed"] is True
    assert row["queued"] is True
    assert runtime.turn_store.enqueued == []


async def test_submit_starts_or_queues_a_turn():
    engine, runtime = _engine()
    started = []
    engine._start = lambda session_id, turn_id: started.append((session_id, turn_id))
    row = await engine.submit("s1", "hello")
    assert row["queued"] is False
    assert started == [("s1", row["id"])]
    assert runtime.dispatcher.events[-1][0] == "turn.submitted"

    engine._running["s1"] = SimpleNamespace(done=lambda: False)
    row = await engine.submit("s1", "hello again")
    assert row["queued"] is True
    assert len(started) == 1

    row = await engine.submit("s1", "queued explicitly", queue=True)
    assert row["queued"] is True


async def test_steer_records_pending_input_and_may_start():
    class _Db:
        def __init__(self):
            self.executed = []

        async def execute(self, sql, params):
            self.executed.append(params)

    db = _Db()
    engine, runtime = _engine(_runtime(db=db))
    started = []
    engine._start = lambda session_id, turn_id: started.append((session_id, turn_id))
    row = await engine.steer("s1", "go left")
    assert row["steered"] is False and row["started"] is True
    assert started == [("s1", row["id"])]
    assert db.executed[0][2] is None  # no running turn
    assert runtime.dispatcher.events[-1][0] == "turn.steer_accepted"

    engine._running["s1"] = SimpleNamespace(done=lambda: False)
    row = await engine.steer("s1", "go right")
    assert row["steered"] is True
    assert len(started) == 1


async def test_cancel_prefers_the_live_task_then_the_turn_row():
    engine, _ = _engine()
    assert await engine.cancel("s1") is False

    cancelled = []

    class _Task:
        def done(self):
            return False

        def cancel(self):
            cancelled.append(True)

    event = SimpleNamespace(set=lambda: cancelled.append("event"))
    engine._cancel["s1"] = event
    engine._running["s1"] = _Task()
    assert await engine.cancel("s1") is True
    assert cancelled == ["event", True]

    engine._running.pop("s1")

    class _Store:
        async def running(self, session_id):
            return {"id": "turn_1"}

        async def finish(self, turn_id, **kwargs):
            self.finished = (turn_id, kwargs)

    store = _Store()
    runtime = _runtime(turn_store=store)
    engine, _ = _engine(runtime)
    assert await engine.cancel("s1", reason="stop") is True
    assert store.finished == ("turn_1", {"status": "cancelled", "error": "stop"})
    assert runtime.dispatcher.events[-1][0] == "turn.cancelled"

    store.running = None

    async def none_running(session_id):
        return None

    store.running = none_running
    assert await engine.cancel("s1") is False


async def test_take_back_and_drain_queue():
    rows = [{"id": "turn_1", "status": "queued", "source": "user", "payload": "{}"}]

    class _Db:
        async def fetch_one(self, sql, params):
            return rows.pop(0) if rows else None

    class _Store:
        def __init__(self):
            self.removed = []

        async def remove(self, turn_id):
            self.removed.append(turn_id)
            return {"id": turn_id}

        async def next_queued(self, session_id):
            return {"id": "turn_2"}

    store = _Store()
    engine, runtime = _engine(_runtime(db=_Db(), turn_store=store))
    assert (await engine.take_back("s1"))["id"] == "turn_1"
    assert store.removed == ["turn_1"]
    assert runtime.dispatcher.events[-1][0] == "turn.queue_removed"
    assert await engine.take_back("s1") is None

    started = []
    engine._start = lambda session_id, turn_id: started.append(turn_id)
    assert (await engine.drain_queue("s1"))["id"] == "turn_2"
    assert started == ["turn_2"]
    engine._running["s1"] = SimpleNamespace(done=lambda: False)
    assert await engine.drain_queue("s1") is None

    store.next_queued = _none
    engine._running.clear()
    assert await engine.drain_queue("s1") is None


async def _none(*args):
    return None
