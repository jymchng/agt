"""Coverage for the built-in tool handlers (``turns.tools``)."""

from __future__ import annotations

import asyncio
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from agt.exceptions import NotFoundError, PathSafetyError, ProtocolError
from agt.processes.models import ProcessStatus
from agt.turns import tools as tools_mod
from agt.turns.tools import (
    BACKGROUND_ROW,
    BUILTIN_TOOLS,
    PREVIEW_MAX_CHARS,
    ToolContext,
    _apply_edit,
    _ask_user_question,
    _bash,
    _bash_background,
    _drain_stream,
    _edit,
    _exit_plan_mode,
    _glob,
    _grep,
    _kill_tree,
    _list_agents,
    _monitor,
    _read,
    _send_message,
    _task,
    _todo_write,
    _truthy,
    _write,
    get_tool,
    is_read_only_command,
    run_shell,
    start_background_shell,
    tool_specs,
)


def _ctx(root: Path | None, **overrides) -> ToolContext:
    values = {
        "sandbox_root": str(root) if root is not None else None,
        "session_id": "s1",
        "agent_id": "a1",
    }
    values.update(overrides)
    return ToolContext(**values)


# ── ToolContext.path ───────────────────────────────────────────────────────
def test_path_requires_a_sandbox(tmp_path):
    with pytest.raises(PathSafetyError, match="sandboxed workspace"):
        _ctx(None).path("x")


def test_path_resolves_inside_the_root(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.txt").write_text("x")
    assert _ctx(root).path("a.txt") == (root / "a.txt").resolve()
    assert _ctx(root).path(str(root / "a.txt")) == (root / "a.txt").resolve()


def test_path_refuses_an_escape(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    with pytest.raises(PathSafetyError, match="escapes the workspace"):
        _ctx(root).path("../outside.txt")


def test_path_uses_an_injected_resolver(tmp_path):
    calls = []

    def resolve(root, value):
        calls.append((root, value))
        return Path(root) / value

    ctx = _ctx(tmp_path, resolve=resolve)
    assert ctx.path("x") == tmp_path / "x"
    assert calls == [(str(tmp_path), "x")]


# ── _drain_stream ─────────────────────────────────────────────────────────
async def _reader(*chunks: bytes) -> asyncio.StreamReader:
    reader = asyncio.StreamReader()
    for chunk in chunks:
        reader.feed_data(chunk)
    reader.feed_eof()
    return reader


async def test_drain_stream_collects_and_strips_newlines():
    chunks = []
    emitted = []
    stream = await _reader(b"one\n", b"two\n", b"no-newline")
    await _drain_stream(stream, chunks=chunks, emit=emitted.append)
    assert chunks == ["one", "two", "no-newline"]
    assert emitted == ["one", "two", "no-newline"]


async def test_drain_stream_swallows_a_failing_emit():
    chunks = []

    async def bad(line):
        raise RuntimeError("client gone")

    stream = await _reader(b"one\n", b"two\n")
    await _drain_stream(stream, chunks=chunks, emit=bad)
    assert chunks == ["one", "two"]


async def test_drain_stream_lets_cancellation_through():
    chunks = []

    async def cancelled(line):
        raise asyncio.CancelledError

    stream = await _reader(b"one\n")
    with pytest.raises(asyncio.CancelledError):
        await _drain_stream(stream, chunks=chunks, emit=cancelled)
    assert chunks == ["one"]


# ── _kill_tree ───────────────────────────────────────────────────────────
class _Process:
    def __init__(self):
        self.pid = 4242
        self.killed = False

    def kill(self):
        self.killed = True
        raise ProcessLookupError("already gone")


def test_kill_tree_uses_the_process_group_when_available(monkeypatch):
    killed = []
    monkeypatch.setattr(
        "agt.processes.backend.get_backend", lambda: SimpleNamespace(has_process_groups=True)
    )
    monkeypatch.setattr(os, "getpgid", lambda pid: pid + 1, raising=False)
    monkeypatch.setattr(os, "killpg", lambda pid, sig: killed.append((pid, sig)), raising=False)
    process = _Process()
    _kill_tree(process)
    assert killed == [(4243, 9)]
    assert process.killed is False


def test_kill_tree_falls_back_to_kill_on_a_group_failure(monkeypatch):
    def no_group(pid, sig):
        raise PermissionError("not mine")

    monkeypatch.setattr(
        "agt.processes.backend.get_backend", lambda: SimpleNamespace(has_process_groups=True)
    )
    monkeypatch.setattr(os, "getpgid", lambda pid: pid, raising=False)
    monkeypatch.setattr(os, "killpg", no_group, raising=False)
    process = _Process()
    _kill_tree(process)  # kill raises ProcessLookupError, which is swallowed
    assert process.killed is True


def test_kill_tree_without_process_groups(monkeypatch):
    monkeypatch.setattr(
        "agt.processes.backend.get_backend", lambda: SimpleNamespace(has_process_groups=False)
    )
    calls = []
    monkeypatch.setattr(os, "killpg", lambda pid, sig: calls.append(pid), raising=False)
    process = _Process()
    _kill_tree(process)
    assert calls == []
    assert process.killed is True


# ── _truthy ──────────────────────────────────────────────────────────────
@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, True),
        (False, False),
        ("true", True),
        (" TRUE ", True),
        ("1", True),
        ("yes", True),
        ("on", True),
        ("no", False),
        ("", False),
        (1, True),
        (0, False),
        (2.5, True),
        (None, False),
        (["x"], False),
    ],
)
def test_truthy(value, expected):
    assert _truthy(value) is expected


# ── _bash / run_shell ────────────────────────────────────────────────────
async def test_bash_requires_a_command(tmp_path):
    with pytest.raises(ProtocolError, match="non-empty command"):
        await _bash({"command": "  "}, _ctx(tmp_path))


async def test_bash_runs_the_command(tmp_path):
    result = await _bash({"command": "printf 'hi\\n'"}, _ctx(tmp_path))
    assert result.content == "hi"
    assert result.data["exit_code"] == 0


async def test_bash_background_branch(tmp_path):
    calls = []

    async def start_background(**kwargs):
        calls.append(kwargs)
        return {"process_id": "proc_1", "os_pid": 99}

    result = await _bash(
        {"command": "sleep 30", "run_in_background": True, "description": "nap"},
        _ctx(tmp_path, start_background=start_background),
    )
    assert result.content.splitlines()[0] == BACKGROUND_ROW
    assert "proc_1" in result.content
    assert result.background == {"process_id": "proc_1", "os_pid": 99}
    assert calls == [
        {
            "session_id": "s1",
            "agent_id": "a1",
            "command": "sleep 30",
            "description": "nap",
            "cwd": str(tmp_path),
        }
    ]


async def test_bash_background_without_a_supervisor(tmp_path):
    with pytest.raises(ProtocolError, match="process supervisor"):
        await _bash_background("sleep 1", {}, _ctx(tmp_path))


async def test_run_shell_rejects_an_empty_command():
    with pytest.raises(ProtocolError, match="must not be empty"):
        await run_shell("   ")


async def test_run_shell_reports_output_and_exit_code():
    ok = await run_shell("printf 'a\\nb\\n'")
    assert ok.content == "a\nb"
    assert ok.data["exit_code"] == 0
    assert ok.data["stdout_lines"] == 2

    silent = await run_shell("true")
    assert silent.content == "(no output)"

    failed = await run_shell("printf 'oops\\n'; exit 3")
    assert failed.is_error is True
    assert "Error: Exit code 3" in failed.content
    assert failed.data["exit_code"] == 3


async def test_run_shell_times_out_and_kills_the_command():
    result = await run_shell("sleep 5", timeout=0.1)
    assert result.is_error is True
    assert result.content == "Error: command timed out after 0.1s"


async def test_run_shell_kills_the_command_when_cancelled(monkeypatch):
    killed = []
    finished = asyncio.Event()

    class _Fake:
        pid = 1234
        stdout = asyncio.StreamReader()
        stderr = asyncio.StreamReader()
        returncode = None

        async def wait(self):
            await finished.wait()
            return -9

    def fake_kill(process):
        killed.append(process.pid)
        finished.set()

    async def fake_spawn(argv, *, cwd=None, new_session=False):
        return _Fake()

    monkeypatch.setattr(tools_mod, "spawn", fake_spawn)
    monkeypatch.setattr(tools_mod, "_kill_tree", fake_kill)
    task = asyncio.create_task(run_shell("does not matter"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert killed == [1234]


# ── file tools ──────────────────────────────────────────────────────────
async def test_read_returns_numbered_lines_and_the_tail(tmp_path):
    path = tmp_path / "demo.txt"
    path.write_text("a\nb\nc\n")
    result = await _read({"file_path": "demo.txt", "offset": 1, "limit": 1}, _ctx(tmp_path))
    assert result.content == "2\tb\n… +1 lines"
    assert result.data == {"path": str(path), "lines": 1, "total_lines": 3}


async def test_read_missing_file(tmp_path):
    with pytest.raises(NotFoundError, match="not found"):
        await _read({"file_path": "nope.txt"}, _ctx(tmp_path))


async def test_write_creates_and_updates_with_a_preview(tmp_path):
    ctx = _ctx(tmp_path)
    created = await _write({"file_path": "sub/demo.py", "content": "def hello():\n    return 1"}, ctx)
    assert created.content == "Wrote 2 lines to demo.py"
    assert created.data["created"] is True
    assert created.data["preview"] == {"after": "def hello():\n    return 1"}
    assert (tmp_path / "sub/demo.py").read_text() == "def hello():\n    return 1"
    updated = await _write({"file_path": "sub/demo.py", "content": "x\n"}, ctx)
    assert updated.content == "Updated 1 lines to demo.py"
    assert updated.data["created"] is False


async def test_write_omits_the_preview_for_large_content(tmp_path):
    content = "x" * (PREVIEW_MAX_CHARS + 1)
    result = await _write({"file_path": "big.txt", "content": content}, _ctx(tmp_path))
    assert "preview" not in result.data


def test_apply_edit_rules():
    with pytest.raises(ProtocolError, match="non-empty old_string"):
        _apply_edit("abc", "", "x", replace_all=False)
    with pytest.raises(ProtocolError, match="not found"):
        _apply_edit("abc", "z", "x", replace_all=False)
    with pytest.raises(ProtocolError, match="appears 2 times"):
        _apply_edit("ab ab", "ab", "x", replace_all=False)
    assert _apply_edit("ab ab", "ab", "x", replace_all=True) == ("x x", 2)
    assert _apply_edit("ab cd", "ab", "x", replace_all=False) == ("x cd", 1)


async def test_edit_replaces_text(tmp_path):
    (tmp_path / "demo.txt").write_text("one two one")
    result = await _edit(
        {"file_path": "demo.txt", "old_string": "one", "new_string": "1", "replace_all": True},
        _ctx(tmp_path),
    )
    assert result.content == "Updated demo.txt"
    assert result.data["replacements"] == 2
    assert result.data["before"] == "one two one"
    assert result.data["after"] == "1 two 1"
    assert (tmp_path / "demo.txt").read_text() == "1 two 1"


async def test_edit_missing_file(tmp_path):
    with pytest.raises(NotFoundError, match="not found"):
        await _edit({"file_path": "nope.txt", "old_string": "a", "new_string": "b"}, _ctx(tmp_path))


async def test_glob_matches_paths_and_names(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("")
    (tmp_path / "src" / "b.txt").write_text("")
    (tmp_path / "top.py").write_text("")
    by_path = await _glob({"pattern": "src/*.py"}, _ctx(tmp_path))
    assert by_path.content == "src/a.py"
    assert by_path.data == {"count": 1}
    by_name = await _glob({"pattern": "*.py"}, _ctx(tmp_path))
    assert set(by_name.content.splitlines()) == {"src/a.py", "top.py"}
    assert (await _glob({"pattern": "*.rs"}, _ctx(tmp_path))).content == "(no matches)"


async def test_grep_finds_lines_and_respects_the_limit(tmp_path):
    (tmp_path / "a.txt").write_text("alpha\nbeta\ngamma\n")
    (tmp_path / "b.txt").write_text("alpha again\n")
    (tmp_path / ".hidden").mkdir()
    (tmp_path / ".hidden" / "secret.txt").write_text("alpha hidden\n")
    result = await _grep({"pattern": "alpha"}, _ctx(tmp_path))
    assert result.content.splitlines() == ["a.txt:1:alpha", "b.txt:1:alpha again"]
    assert result.data == {"count": 2}
    limited = await _grep({"pattern": "a", "head_limit": 1}, _ctx(tmp_path))
    assert limited.data == {"count": 1}
    assert (await _grep({"pattern": "nothing-here"}, _ctx(tmp_path))).content == "(no matches)"


async def test_grep_rejects_an_empty_pattern(tmp_path):
    with pytest.raises(ProtocolError, match="requires a pattern"):
        await _grep({}, _ctx(tmp_path))


async def test_grep_treats_an_invalid_regex_as_a_literal(tmp_path):
    (tmp_path / "a.txt").write_text("cost is $5 (approx)\n")
    result = await _grep({"pattern": "$5 ("}, _ctx(tmp_path))
    assert result.data["count"] == 1


# ── runtime-backed tools ────────────────────────────────────────────────
async def test_todo_write_without_a_runtime():
    result = await _todo_write({"todos": [{"subject": "a", "status": "pending"}]}, _ctx(None))
    assert result.content == "todo list updated"
    assert result.data["todos"] == [{"subject": "a", "status": "pending"}]


async def test_todo_write_replaces_the_runtime_list():
    calls = []

    class _Todos:
        async def replace(self, session_id, items, *, owner_agent_id):
            calls.append((session_id, items, owner_agent_id))

    items = [
        {"subject": "a", "status": "completed"},
        {"subject": "b", "status": "pending"},
    ]
    result = await _todo_write({"todos": items}, _ctx(None, runtime=SimpleNamespace(todos=_Todos())))
    assert result.content == "2 tasks (1 done)"
    assert calls == [("s1", items, "a1")]


async def test_ask_user_question_guards_and_rendering():
    with pytest.raises(ProtocolError, match="at least one question"):
        await _ask_user_question({"questions": []}, _ctx(None))
    questions = [{"question": "Which one?", "options": [{"label": "a"}]}]
    with pytest.raises(ProtocolError, match="needs a runtime"):
        await _ask_user_question({"questions": questions}, _ctx(None))

    asked = []

    class _Questions:
        async def ask(self, **kwargs):
            asked.append(kwargs)
            return {"answers": [{"question": "Which one?", "answer": "a"}]}

    result = await _ask_user_question(
        {"questions": questions}, _ctx(None, runtime=SimpleNamespace(questions=_Questions()))
    )
    assert result.content == "Which one?: a"
    assert asked[0]["session_id"] == "s1"
    assert asked[0]["agent_id"] == "a1"
    assert asked[0]["questions"] == questions

    class _Silent:
        async def ask(self, **kwargs):
            return {"answers": []}

    empty = await _ask_user_question(
        {"questions": questions}, _ctx(None, runtime=SimpleNamespace(questions=_Silent()))
    )
    assert empty.content == "(no answer)"


async def test_monitor_requires_a_start_monitor_hook(tmp_path):
    with pytest.raises(ProtocolError, match="process supervisor"):
        await _monitor({"description": "d"}, _ctx(tmp_path))


async def test_monitor_passes_every_argument_through(tmp_path):
    calls = []

    async def start_monitor(**kwargs):
        calls.append(kwargs)
        return {"id": "mon_1"}

    result = await _monitor(
        {"command": "make", "description": "build", "timeout": 5, "pattern": "ERR", "pattern_is_regex": True},
        _ctx(tmp_path, start_monitor=start_monitor),
    )
    assert result.content == "Monitor started · task mon_1"
    assert result.data == {"id": "mon_1"}
    assert calls == [
        {
            "session_id": "s1",
            "agent_id": "a1",
            "description": "build",
            "command": "make",
            "process_id": None,
            "deadline": 5,
            "source": "process",
            "pattern": "ERR",
            "pattern_is_regex": True,
        }
    ]


async def test_task_delegates_and_returns_the_result():
    calls = []

    class _Delegation:
        async def run(self, **kwargs):
            calls.append(kwargs)
            return {"status": "completed", "result": "the answer"}

    result = await _task(
        {"subagent_type": "explore", "description": "look", "prompt": "find it", "backend": "wasmer"},
        _ctx(None, runtime=SimpleNamespace(delegation=_Delegation())),
    )
    assert result.content == "the answer"
    assert calls == [
        {
            "parent_agent_id": "a1",
            "session_id": "s1",
            "subagent_type": "explore",
            "description": "look",
            "prompt": "find it",
            "background": False,
            "backend": "wasmer",
        }
    ]


async def test_task_without_a_runtime():
    with pytest.raises(ProtocolError, match="needs a runtime"):
        await _task({}, _ctx(None))


async def test_task_falls_back_to_the_status():
    class _Delegation:
        async def run(self, **kwargs):
            return {"status": "running"}

    result = await _task({}, _ctx(None, runtime=SimpleNamespace(delegation=_Delegation())))
    assert result.content == "running"


async def _fake_messenger(monkeypatch, *, send_result=None, agents=None):
    import agt.agents.messaging as messaging

    sent = []

    class FakeMessenger:
        def __init__(self, runtime):
            self.runtime = runtime

        async def send(self, **kwargs):
            sent.append(kwargs)
            return send_result or {}

        async def list_agents(self, session_id, *, me):
            sent.append(("list", session_id, me))
            return agents or []

    monkeypatch.setattr(messaging, "Messenger", FakeMessenger)
    return sent


async def test_send_message_guards(monkeypatch):
    await _fake_messenger(monkeypatch)
    with pytest.raises(ProtocolError, match="needs a runtime"):
        await _send_message({"to": "x", "message": "y"}, _ctx(None))
    runtime = SimpleNamespace()
    with pytest.raises(ProtocolError, match="`to` handle"):
        await _send_message({"message": "y"}, _ctx(None, runtime=runtime))
    with pytest.raises(ProtocolError, match="`message`"):
        await _send_message({"to": "x"}, _ctx(None, runtime=runtime))


async def test_send_message_delivers(monkeypatch):
    sent = await _fake_messenger(monkeypatch, send_result={"delivered": True, "to": "reviewer"})
    result = await _send_message(
        {"to": "reviewer", "message": "please look", "summary": "s", "in_reply_to": "m1", "notify_when_idle": True},
        _ctx(None, runtime=SimpleNamespace()),
    )
    assert result.content == "Message delivered to reviewer"
    assert sent == [
        {
            "sender_agent_id": "a1",
            "session_id": "s1",
            "target": "reviewer",
            "content": "please look",
            "summary": "s",
            "in_reply_to": "m1",
            "notify_when_idle": True,
        }
    ]


async def test_send_message_reports_an_undelivered_target(monkeypatch):
    await _fake_messenger(monkeypatch, send_result={"delivered": False, "error": "no such agent"})
    result = await _send_message({"to": "ghost", "message": "hi"}, _ctx(None, runtime=SimpleNamespace()))
    assert result.is_error is True
    assert result.content == "no such agent"


async def test_list_agents_renders_handles(monkeypatch):
    await _fake_messenger(
        monkeypatch,
        agents=[
            {"handle": "lead", "status": "running", "self": True},
            {"handle": "reviewer", "status": "idle", "self": False},
        ],
    )
    result = await _list_agents({}, _ctx(None, runtime=SimpleNamespace()))
    assert result.content == "lead — running (you)\nreviewer — idle"
    assert len(result.data["agents"]) == 2

    await _fake_messenger(monkeypatch, agents=[])
    assert (await _list_agents({}, _ctx(None, runtime=SimpleNamespace()))).content == "no agents"


async def test_list_agents_needs_a_runtime():
    with pytest.raises(ProtocolError, match="needs a runtime"):
        await _list_agents({}, _ctx(None))


async def test_exit_plan_mode_records_or_asks():
    with pytest.raises(ProtocolError, match="plan text"):
        await _exit_plan_mode({}, _ctx(None))
    fallback = await _exit_plan_mode({"plan": "  do it  "}, _ctx(None))
    assert fallback.data == {"plan": "do it", "approved": False}
    assert fallback.content == "plan recorded"

    async def approve(plan):
        return True

    approved = await _exit_plan_mode(
        {"plan": "do it"}, _ctx(None, runtime=SimpleNamespace(), approve_plan=approve)
    )
    assert approved.data["approved"] is True
    assert "approved the plan" in approved.content

    async def reject(plan):
        return False

    rejected = await _exit_plan_mode(
        {"plan": "do it"}, _ctx(None, runtime=SimpleNamespace(), approve_plan=reject)
    )
    assert rejected.data["approved"] is False
    assert "rejected the plan" in rejected.content


# ── background shells ──────────────────────────────────────────────────
async def test_start_background_shell_without_a_supervisor():
    with pytest.raises(ProtocolError, match="process supervisor"):
        await start_background_shell(SimpleNamespace(supervisor=None), session_id="s", agent_id="a", command="true")


async def test_start_background_shell_spawns_and_announces():
    events = []
    updates = []
    instance = SimpleNamespace(
        instance_id="proc_1", os_pid=77, status=ProcessStatus.STARTING
    )

    class _Supervisor:
        async def spawn(self, spec):
            self.spec = spec
            return instance

    class _Repo:
        async def update_fields(self, instance_id, **fields):
            updates.append((instance_id, fields))

    async def emit(event_type, **payload):
        events.append((event_type, payload))

    runtime = SimpleNamespace(
        supervisor=_Supervisor(), processes_repo=_Repo(), dispatcher=SimpleNamespace(emit=emit)
    )
    result = await start_background_shell(
        runtime, session_id="s1", agent_id="a1", command="sleep 9", description="nap", cwd="/tmp"
    )
    assert result == {"process_id": "proc_1", "os_pid": 77, "status": "running"}
    assert instance.status is ProcessStatus.RUNNING
    spec = runtime.supervisor.spec
    assert spec.argv == ["/bin/sh", "-c", "sleep 9"]
    assert spec.kind == "background_shell"
    assert spec.restart_policy == "never"
    assert spec.cwd == "/tmp"
    assert updates == [("proc_1", {"status": "running"})]
    assert events == [
        (
            "shell.background_started",
            {
                "session_id": "s1",
                "agent_id": "a1",
                "process_id": "proc_1",
                "os_pid": 77,
                "command": "nap",
            },
        )
    ]


async def test_start_background_shell_without_repo_or_dispatcher():
    instance = SimpleNamespace(instance_id="proc_2", os_pid=None, status=ProcessStatus.STARTING)

    class _Supervisor:
        async def spawn(self, spec):
            return instance

    result = await start_background_shell(
        SimpleNamespace(supervisor=_Supervisor()), session_id="s", agent_id="a", command="true"
    )
    assert result["process_id"] == "proc_2"
    assert instance.status is ProcessStatus.RUNNING


async def test_start_background_shell_does_not_relabel_an_exited_process():
    instance = SimpleNamespace(instance_id="proc_3", os_pid=None, status=ProcessStatus.EXITED)

    class _Supervisor:
        async def spawn(self, spec):
            return instance

    await start_background_shell(
        SimpleNamespace(supervisor=_Supervisor()), session_id="s", agent_id="a", command="true"
    )
    assert instance.status is ProcessStatus.EXITED


# ── registry and plan-mode allow-list ───────────────────────────────────
def test_get_tool_and_tool_specs():
    assert get_tool("Bash").handler is _bash
    with pytest.raises(ProtocolError, match="unknown tool"):
        get_tool("Nope")
    assert [spec.name for spec in tool_specs(["Read", "Grep"])] == ["Read", "Grep"]
    assert [spec.name for spec in tool_specs(["Read", "Nope"])] == ["Read"]
    assert len(tool_specs()) == len(BUILTIN_TOOLS)
    assert BUILTIN_TOOLS["Read"].to_provider().name == "Read"


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ("ls -la", True),
        ("git status", True),
        ("git diff --stat", True),
        ("grep foo file.txt", True),
        ("", False),
        ("rm -rf /tmp/x", False),
        ("ls > out.txt", False),
        ("ls && rm x", False),
        ("cat file | tee copy", False),
        ("git push", False),
        ("ls; rm x", False),
        ("unknown-command", False),
    ],
)
def test_is_read_only_command(command, expected):
    assert is_read_only_command(command) is expected
