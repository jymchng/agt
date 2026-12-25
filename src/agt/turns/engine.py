"""The turn engine: the daemon's model-facing agent loop.

One :meth:`TurnEngine.run` drives one turn:

1. build the model context from the session's visible items (system prompt +
   instructions + memory + history),
2. call the provider, streaming text/thinking/tool events to clients as typed
   items,
3. for each tool call, consult the session's permission mode and grants, ask a
   human when needed, snapshot files, execute, and append the result,
4. loop again while the model requests tools, up to a round limit,
5. record usage, write the turn summary, and fire the goal evaluator.

Everything the engine writes is an item or a turn row; every event it raises is
durable, so reattach and multi-client replay see the same thing (ARCH-02..08).
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from agt.events.models import (
    TOOL_COMPLETED,
    TOOL_FAILED,
    TOOL_OUTPUT,
    TOOL_STARTED,
)
from agt.exceptions import PermissionDeniedError, ProtocolError
from agt.hooks import payload_for, permission_mode_for_hooks, run_event
from agt.plugins import PluginVeto, build, points
from agt.providers.base import (
    ContentBlock,
    ModelConfig,
    Provider,
    ProviderError,
    Request,
    StreamEvent,
    Usage,
)
from agt.providers.models import effective_config, rates_for
from agt.sessions.model_service import EFFORT_AUTO, effort_thinking_budget
from agt.sessions.plans import write_plan_file
from agt.turns.tools import (
    ARGS,
    ToolContext,
    ToolResult,
    get_tool,
    is_read_only_command,
    run_tool,
    start_background_shell,
    tool_specs,
)
from agt.utils import iso_now

logger = logging.getLogger(__name__)

Emitter = Callable[..., Awaitable[None]]

#: Hard ceiling on model→tool rounds in one turn, so a looping model cannot run
#: forever. Claude Code behaves the same way (it stops and reports).
MAX_TOOL_ROUNDS = 64
#: How many times one failing model call is retried when the error is retryable.
MAX_PROVIDER_RETRIES = 3
#: Approximate characters per token for the streaming output estimate (D19).
CHARS_PER_TOKEN = 4


class _SessionLock(asyncio.Lock):
    """A session's turn lock, remembering which turn holds it.

    The attribute exists only while a turn holds the lock: ``current_turn``
    reads it and the turn's ``finally`` deletes it, so it is annotated without
    a class-level default (``hasattr`` must stay false when it is unset).
    """

    _turn_id: str


class TurnEngine:
    """Runs turns against one provider, one session at a time."""

    def __init__(
        self,
        runtime: Any,
        provider_factory: Callable[[ModelConfig | None], Provider],
    ) -> None:
        self.runtime = runtime
        self.provider_factory = provider_factory
        #: ``session_id → asyncio.Task`` for the turn currently running.
        self._running: dict[str, asyncio.Task] = {}
        #: Turn ids that already have a task. ``_run_turn`` marks a turn
        #: running only after its first awaits, so a concurrent ``drain_queue``
        #: could otherwise start the same queued row a second time.
        self._started: set[str] = set()
        self._cancel: dict[str, asyncio.Event] = {}
        self._locks: dict[str, _SessionLock] = {}

    # ── public API ──────────────────────────────────────────────────────────
    def is_running(self, session_id: str) -> bool:
        task = self._running.get(session_id)
        return task is not None and not task.done()

    def current_turn(self, session_id: str) -> str | None:
        lock = self._locks.get(session_id)
        return getattr(lock, "_turn_id", None) if lock is not None else None

    async def submit(
        self,
        session_id: str,
        prompt: str,
        *,
        source: str = "user",
        agent_id: str | None = None,
        queue: bool = False,
        model: str | None = None,
        effort: str | None = None,
        payload: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> dict:
        """Accept a prompt: run it now, or queue it if the session is busy.

        Returns the turn row plus ``{"queued": bool}`` so the caller can tell the
        user what happened. ``queue=False`` still queues when a turn is running
        unless the caller asked for steering.
        """
        if idempotency_key:
            existing = await self.runtime.db.fetch_one(
                "SELECT * FROM turns WHERE id = ?", (_idem_id(session_id, idempotency_key),)
            )
            if existing is not None:
                return {**existing, "queued": existing["status"] == "queued", "replayed": True}

        turn_id = _idem_id(session_id, idempotency_key) if idempotency_key else None
        busy = self.is_running(session_id)
        row = await self.runtime.turn_store.enqueue(
            session_id=session_id,
            prompt=prompt,
            source=source,
            agent_id=agent_id,
            model=model,
            effort=effort,
            turn_id=turn_id,
            payload=payload,
        )
        await self.runtime.dispatcher.emit(
            "turn.submitted",
            session_id=session_id,
            turn_id=row["id"],
            source=source,
            prompt=prompt,
            queued=busy or queue,
        )
        if busy or queue:
            return {**row, "queued": True}
        self._start(session_id, row["id"])
        return {**row, "queued": False}

    async def steer(self, session_id: str, prompt: str, *, idempotency_key: str | None = None) -> dict:
        """Inject *prompt* into the running turn at the next tool-round boundary."""
        source = "steer"
        row = await self.runtime.turn_store.enqueue(
            session_id=session_id,
            prompt=prompt,
            source=source,
            payload={"steer": True},
        )
        await self.runtime.db.execute(
            "INSERT INTO pending_inputs (id, session_id, turn_id, kind, content, payload, created_at)"
            " VALUES (?, ?, ?, 'text', ?, '{}', datetime('now'))",
            (f"pi_{uuid.uuid4().hex[:12]}", session_id, self.current_turn(session_id), prompt),
        )
        await self.runtime.dispatcher.emit(
            "turn.steer_accepted", session_id=session_id, turn_id=row["id"], prompt=prompt
        )
        if not self.is_running(session_id):
            self._start(session_id, row["id"])
            return {**row, "steered": False, "started": True}
        return {**row, "steered": True}

    async def cancel(self, session_id: str, *, reason: str = "interrupted by user") -> bool:
        event = self._cancel.get(session_id)
        task = self._running.get(session_id)
        if event is not None:
            event.set()
        if task is not None and not task.done():
            task.cancel()
            return True
        running = await self.runtime.turn_store.running(session_id)
        if running is not None:
            await self.runtime.turn_store.finish(
                running["id"], status="cancelled", error=reason
            )
            await self.runtime.dispatcher.emit(
                "turn.cancelled", session_id=session_id, turn_id=running["id"], reason=reason
            )
            return True
        return False

    async def drain_queue(self, session_id: str) -> dict | None:
        """Start the next queued turn for *session_id*, if any and if idle."""
        if self.is_running(session_id):
            return None
        row = await self.runtime.turn_store.next_queued(session_id)
        if row is None:
            return None
        self._start(session_id, row["id"])
        return row

    async def take_back(self, session_id: str, turn_id: str | None = None) -> dict | None:
        """Remove the newest queued *user* turn and return it (COMP-28).

        Only prompts the user submitted are the user's to take back. The queue
        also carries steered input and notices the daemon enqueued for itself;
        popping one of those into the composer would show the user text they
        never wrote. ``turn_id`` takes a specific row (the selection of
        COMP-36), still only if it is the user's.
        """
        if turn_id:
            row = await self.runtime.db.fetch_one(
                "SELECT * FROM turns WHERE id = ? AND session_id = ? AND status = 'queued'"
                " AND source = 'user'",
                (turn_id, session_id),
            )
        else:
            row = await self.runtime.db.fetch_one(
                "SELECT * FROM turns WHERE session_id = ? AND status = 'queued'"
                " AND source = 'user' ORDER BY queued_at DESC, rowid DESC LIMIT 1",
                (session_id,),
            )
        if row is None:
            return None
        removed = await self.runtime.turn_store.remove(row["id"])
        if removed is not None:
            await self.runtime.dispatcher.emit(
                "turn.queue_removed", session_id=session_id, turn_id=row["id"]
            )
        return removed

    async def send_now(self, session_id: str) -> list[dict]:
        """Deliver every queued user prompt into the running turn now (COMP-28).

        Claude Code's ``ctrl+x ctrl+s``: the prompts leave the queue and become
        pending input for the turn that is already running, so they are read at
        its next tool-round boundary instead of waiting for it to finish. Only
        ``source='user'`` rows move; a monitor notice or a steered message stays
        where the daemon put it. With no running turn there is nothing to send
        them into, and the queue is left untouched.
        """
        if not self.is_running(session_id):
            return []
        rows = await self.runtime.turn_store.queued(session_id, source="user")
        running = await self.runtime.turn_store.running(session_id)
        delivered: list[dict] = []
        for row in rows:
            removed = await self.runtime.turn_store.remove(row["id"])
            if removed is None:
                continue
            await self.runtime.db.execute(
                "INSERT INTO pending_inputs (id, session_id, turn_id, kind, content, payload,"
                " created_at) VALUES (?, ?, ?, 'text', ?, '{}', datetime('now'))",
                (
                    f"pi_{uuid.uuid4().hex[:12]}",
                    session_id,
                    (running or {}).get("id"),
                    row["prompt"],
                ),
            )
            await self.runtime.dispatcher.emit(
                "turn.queue_sent",
                session_id=session_id,
                turn_id=row["id"],
                prompt=row["prompt"],
            )
            delivered.append(removed)
        return delivered

    async def wait_idle(self, session_id: str) -> None:
        task = self._running.get(session_id)
        if task is not None:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    # ── scheduling ──────────────────────────────────────────────────────────
    def _start(self, session_id: str, turn_id: str) -> None:
        if turn_id in self._started:
            return
        self._started.add(turn_id)
        task = asyncio.create_task(self._run_turn(session_id, turn_id), name=f"turn-{turn_id}")
        self._running[session_id] = task
        task.add_done_callback(
            lambda finished, sid=session_id, tid=turn_id: self._turn_finished(sid, tid, finished)
        )

    def _turn_finished(self, session_id: str, turn_id: str, task: asyncio.Task) -> None:
        """Release the session and start whatever the finishing turn queued.

        ``_after_turn`` runs from the turn's own ``finally`` block, where the
        turn still counts as running. A goal continuation submitted there is
        therefore only *queued*; without this drain it would sit in the queue
        until some unrelated activity happened to start it. The callback runs
        after the turn coroutine has returned, so the session is idle here.
        """
        self._started.discard(turn_id)
        # A done callback runs a moment later; another turn may already have
        # taken the session. Only the task that is still recorded is released.
        if self._running.get(session_id) is task:
            self._running.pop(session_id, None)
        try:
            asyncio.get_running_loop().create_task(self._drain_after_turn(session_id))
        except RuntimeError:  # pragma: no cover - loop already closing
            pass

    async def _drain_after_turn(self, session_id: str) -> None:
        try:
            await self.drain_queue(session_id)
        except Exception:  # pragma: no cover - a drain must never kill the loop
            logger.debug("queue drain after turn failed", exc_info=True)

    # ── one turn ────────────────────────────────────────────────────────────
    async def _run_turn(self, session_id: str, turn_id: str) -> None:
        cancel = asyncio.Event()
        self._cancel[session_id] = cancel
        lock = self._locks.setdefault(session_id, _SessionLock())
        lock._turn_id = turn_id
        turn = await self.runtime.turn_store.get(turn_id)
        if turn is None:
            return
        await self.runtime.turn_store.mark_running(turn_id)
        await self.runtime.dispatcher.emit(
            "turn.started", session_id=session_id, turn_id=turn_id, source=turn["source"]
        )
        usage = Usage()
        #: The model and effort the last request in this turn actually used, so
        #: usage and the closing line name it even after a mid-turn switch.
        state: dict = {}
        started = asyncio.get_running_loop().time()
        try:
            agent = await self._agent_for(session_id, turn.get("agent_id"))
            mode = await self.runtime.modes.get(session_id)
            # Every turn's prompt must land in the item log, not just a human's:
            # ``_messages`` builds the model context from items alone, so a turn
            # whose prompt was never recorded sends the model an empty
            # conversation. A subagent turn did exactly that — it answered
            # "What would you like me to work on?" instead of the prompt it was
            # given. The UserPromptSubmit hook stays user-only: Claude Code
            # fires it for a human's submission, not for a delegated one.
            await self._append_user_item(session_id, turn, agent["id"])
            if turn["source"] == "user":
                await self._fire_hooks(
                    session_id,
                    "UserPromptSubmit",
                    prompt=turn.get("prompt") or "",
                    prompt_id=turn["id"],
                    mode=mode,
                )
            await self._checkpoint(session_id, turn)
            stop_reason = await self._loop(session_id, turn, agent, usage, cancel, state)
            model_used = state.get("model") or turn.get("model") or agent.get("model")
            await self._record_usage(session_id, turn, agent, usage, model=model_used)
            await self._finish_summary(
                session_id, turn, agent, usage, stop_reason, started, state=state
            )
            await self._fire_hooks(
                session_id,
                "Stop",
                prompt_id=turn["id"],
                mode=mode,
                stop_hook_active=False,
                last_assistant_message=str(state.get("answer") or ""),
            )
            cost = self._cost(model_used, usage)
            await self.runtime.turn_store.finish(
                turn_id,
                status="completed",
                stop_reason=stop_reason,
                usage={**_usage_fields(usage), "cost_micro_usd": cost},
            )
            await self.runtime.dispatcher.emit(
                "turn.completed",
                session_id=session_id,
                turn_id=turn_id,
                stop_reason=stop_reason,
                **_usage_fields(usage),
            )
        except asyncio.CancelledError:
            await self._handle_cancel(session_id, turn_id, turn, agent=None)
            raise
        except PermissionDeniedError as exc:
            await self.runtime.turn_store.finish(turn_id, status="failed", error=str(exc))
            await self.runtime.dispatcher.emit(
                "turn.failed", session_id=session_id, turn_id=turn_id, error=str(exc)
            )
        except Exception as exc:
            logger.exception("turn %s failed", turn_id)
            await self.runtime.turn_store.finish(turn_id, status="failed", error=str(exc))
            await self.runtime.dispatcher.emit(
                "turn.failed", session_id=session_id, turn_id=turn_id, error=str(exc)
            )
        finally:
            self._cancel.pop(session_id, None)
            if hasattr(lock, "_turn_id"):
                delattr(lock, "_turn_id")
            # Fire the goal evaluator and drain the queue for this session.
            await self._after_turn(session_id, turn_id)

    async def _handle_cancel(self, session_id: str, turn_id: str, turn: dict, *, agent) -> None:
        await self.runtime.turn_store.finish(turn_id, status="cancelled", error="interrupted")
        await self.runtime.dispatcher.emit(
            "turn.cancelled", session_id=session_id, turn_id=turn_id, reason="interrupted"
        )
        await self.runtime.items.append(
            session_id,
            "notice",
            content="Interrupted · What should the agent do instead?",
            payload={"interrupted": True},
            turn_id=turn_id,
        )

    async def _after_turn(self, session_id: str, turn_id: str | None = None) -> None:
        # An interrupted turn is the user saying stop: evaluating the goal
        # afterwards and queueing another continuation would immediately
        # override that. The goal stays active and is judged after the user's
        # next turn instead.
        cancelled = False
        if turn_id is not None:
            row = await self.runtime.turn_store.get(turn_id)
            cancelled = row is not None and row.get("status") == "cancelled"
        if not cancelled:
            try:
                result = await self.runtime.goals.evaluate(session_id, engine=self)
                if result.get("attempted"):
                    # The goal turn is queued; the scheduler drains it once this
                    # turn has actually returned (`_turn_finished`), so an older
                    # queued turn is never started ahead of it from here.
                    return
            except Exception:
                logger.debug("goal evaluation skipped", exc_info=True)
        try:
            await self.drain_queue(session_id)
        except Exception:
            logger.debug("queue drain skipped", exc_info=True)

    # ── model loop ──────────────────────────────────────────────────────────
    async def _loop(
        self,
        session_id: str,
        turn: dict,
        agent: dict,
        usage: Usage,
        cancel: asyncio.Event,
        state: dict | None = None,
    ) -> str:
        """Drive the model→tool rounds of one turn.

        The model configuration is resolved **before every request** (CMD-06), so
        a ``/model`` switch lands on the next request of a turn already running:
        a request that is streaming keeps the model it started with, and the
        round after it asks the new one. *state* carries the model and effort
        actually used out to the usage and summary records, so they name what
        answered rather than what was configured when the turn began.
        """
        tools = self._tools_for(session_id, agent)
        stop_reason = "end_turn"
        for _round_index in range(MAX_TOOL_ROUNDS):
            if cancel.is_set():
                raise asyncio.CancelledError
            config = await self._resolve_model_config(session_id, turn, agent)
            if state is not None:
                state["model"] = config.name
                state["effort"] = config.effort
                state["config"] = config
            provider = self.provider_factory(config)
            request = await self._build_request(session_id, turn, agent, tools, config)
            await self.runtime.dispatcher.emit(
                "turn.activity",
                session_id=session_id,
                turn_id=turn["id"],
                label="waiting for model",
                model=config.name,
            )
            events = await self._stream(provider, request)
            text_parts: list[str] = []
            thinking_parts: list[str] = []
            # When the first thinking delta arrived: the span from there to the
            # item's write is how long the model reasoned, which is what the
            # ``Thought for Ns`` row reports (REND-12).
            thinking_started: float | None = None
            tool_calls: list[StreamEvent] = []
            round_usage = Usage()
            round_stop = "end_turn"
            for event in events:
                if event.kind == "text":
                    text_parts.append(event.text)
                    await self._stream_delta(session_id, turn, agent, "text", event.text)
                elif event.kind == "thinking":
                    thinking_parts.append(event.text)
                    thinking_started = thinking_started or time.monotonic()
                    await self.runtime.dispatcher.emit(
                        "turn.delta",
                        session_id=session_id,
                        turn_id=turn["id"],
                        kind="thinking",
                        text=event.text,
                    )
                elif event.kind == "tool_use":
                    tool_calls.append(event)
                elif event.kind == "usage" and event.usage is not None:
                    round_usage.add(event.usage)
                elif event.kind == "done":
                    round_stop = event.stop_reason or round_stop
            usage.add(round_usage)
            text = "".join(text_parts)
            if thinking_parts:
                await self.runtime.items.append(
                    session_id,
                    "thinking",
                    content="".join(thinking_parts),
                    agent_id=agent["id"],
                    turn_id=turn["id"],
                    payload={
                        # The reasoning span, so a transcript rebuilt from the
                        # log can say ``Thought for Ns`` (REND-12) rather than
                        # counting a row and guessing.
                        "duration_ms": int(
                            max(0.0, time.monotonic() - (thinking_started or time.monotonic()))
                            * 1000
                        )
                    },
                )
            if text.strip():
                await self.runtime.items.append(
                    session_id,
                    "assistant",
                    content=text,
                    role="assistant",
                    agent_id=agent["id"],
                    turn_id=turn["id"],
                    payload={"model": config.name, "usage": _usage_fields(round_usage)},
                )
            if not tool_calls:
                stop_reason = round_stop
                break
            stop_reason = "tool_use"
            await self._run_tool_calls(session_id, turn, agent, tool_calls)
            # Mid-turn delivery of queued prompts: inject after the tool batch.
            await self._inject_queued(session_id, turn, agent)
        else:
            stop_reason = "max_rounds"
            await self.runtime.items.append(
                session_id,
                "notice",
                content=f"Stopped after {MAX_TOOL_ROUNDS} tool rounds.",
                turn_id=turn["id"],
            )
        return stop_reason

    async def _stream(self, provider: Provider, request: Request) -> list[StreamEvent]:
        last_error: ProviderError | None = None
        for attempt in range(MAX_PROVIDER_RETRIES):
            collected: list[StreamEvent] = []
            try:
                async for event in provider.stream(request):
                    collected.append(event)
                return collected
            except ProviderError as exc:
                last_error = exc
                if not exc.retryable or attempt == MAX_PROVIDER_RETRIES - 1:
                    raise
                delay = 0.5 * (2**attempt)
                await asyncio.sleep(delay)
        raise last_error or ProviderError("provider produced no events")

    async def _stream_delta(
        self, session_id: str, turn: dict, agent: dict, kind: str, text: str
    ) -> None:
        await self.runtime.dispatcher.emit(
            "turn.delta", session_id=session_id, turn_id=turn["id"], kind=kind, text=text
        )

    # ── tool execution ──────────────────────────────────────────────────────
    async def _run_tool_calls(
        self, session_id: str, turn: dict, agent: dict, tool_calls: list[StreamEvent]
    ) -> None:
        mode = await self.runtime.modes.get(session_id)
        for call in tool_calls:
            await self.runtime.items.append(
                session_id,
                "tool_use",
                content=call.name,
                agent_id=agent["id"],
                turn_id=turn["id"],
                payload={"tool": call.name, "input": call.input, "tool_use_id": call.id},
            )
        for call in tool_calls:
            result = await self._execute_tool(session_id, turn, agent, call, mode)
            await self.runtime.items.append(
                session_id,
                "tool_result",
                content=result.content,
                agent_id=agent["id"],
                turn_id=turn["id"],
                payload={
                    "tool": call.name,
                    "tool_use_id": call.id,
                    "is_error": result.is_error,
                    # The tool's own span, so a transcript rebuilt from the log
                    # can report it instead of drawing the row as if it were
                    # still running (REND-18).
                    "duration_ms": result.duration_ms,
                    "data": _trim_data(result.data),
                },
            )

    async def _execute_tool(
        self, session_id: str, turn: dict, agent: dict, call: StreamEvent, mode: str
    ) -> ToolResult:
        """Run one tool call; the result carries how long the tool itself ran."""
        execution_id = f"tool_{uuid.uuid4().hex[:12]}"
        tool = get_tool(call.name)
        # Before the hooks and the permission gate, so what a human approves is
        # what runs.
        args = call.input
        veto: PluginVeto | None = None
        try:
            args = await points.apply_async(
                ARGS, args, tool=tool, session_id=session_id, agent=agent, turn=turn
            )
        except PluginVeto as exc:
            veto = exc
        await self.runtime.dispatcher.emit(
            TOOL_STARTED,
            session_id=session_id,
            agent_id=agent["id"],
            execution_id=execution_id,
            # The same call has two names: ``execution_id`` for this one run,
            # ``tool_use_id`` for the item the log records. A client that draws
            # the row from the event and rebuilds it from the items needs one
            # of them in *both* places, or it shows the call twice (REND-18).
            tool_use_id=call.id,
            tool=call.name,
            args=args,
        )
        duration_ms = 0
        started_at = 0.0
        try:
            if veto is not None:
                raise veto
            # A PreToolUse hook runs *before* the permission gate, which is the
            # measured order: a hook that exits 2 denies the call outright and no
            # permission prompt is ever shown for it (the capture reads
            # ``● Blocked: commands containing forbidden-word are blocked.`` with
            # no dialog). The hook's reason goes to the model as the result.
            blocked = await self._fire_hooks(
                session_id,
                "PreToolUse",
                tool_name=call.name,
                tool_input=args,
                tool_use_id=call.id,
                prompt_id=turn["id"],
                mode=mode,
            )
            if blocked:
                await self.runtime.dispatcher.emit(
                    TOOL_FAILED,
                    session_id=session_id,
                    agent_id=agent["id"],
                    execution_id=execution_id,
                    tool_use_id=call.id,
                    tool=call.name,
                    error=blocked,
                    blocked=True,
                    duration_ms=0,
                )
                return ToolResult(content=f"Blocked: {blocked}", is_error=True)
            await self._authorize(session_id, agent, tool, args, mode)
            await self._snapshot_files(session_id, turn, tool, args)
            ctx = build(
                "tool.context",
                ToolContext,
                sandbox_root=await self.runtime._resolve_session_workspace(session_id),
                session_id=session_id,
                agent_id=agent["id"],
                runtime=self.runtime,
                permissions=self.runtime.permissions,
                resolve=self.runtime._validate_tool_path,
                emit_output=self._output_emitter(session_id, agent, execution_id, call.name),
                start_monitor=getattr(self.runtime, "start_monitor", None),
                # BG-01: a ``run_in_background`` shell is a supervised process
                # owned by this session. The handler needs the supervisor, which
                # only the runtime has, so the engine hands it the starter.
                start_background=lambda **kwargs: start_background_shell(
                    self.runtime, **kwargs
                ),
                approve_plan=lambda plan: self._approve_plan(session_id, turn, agent, plan),
            )
            # The clock starts at the handler, not at the start event: the
            # row's duration is the tool's own work, and the time a human spent
            # on an approval prompt is not the tool running (``38.2s`` for an
            # ``sleep 8``).
            started_at = time.monotonic()
            result = await run_tool(tool, args, ctx)
            duration_ms = int((time.monotonic() - started_at) * 1000)
            await self.runtime.dispatcher.emit(
                TOOL_COMPLETED,
                session_id=session_id,
                agent_id=agent["id"],
                execution_id=execution_id,
                tool_use_id=call.id,
                tool=call.name,
                # The wall-clock span of the call, so the settled row can report
                # it. It was hardcoded 0, so every tool row claimed "0 ms".
                duration_ms=duration_ms,
                output_lines=_head_lines(result.content),
                # A file tool's before/after content, so the transcript can draw
                # the numbered preview Claude Code shows under ``● Write(…)``:
                # ``⎿  Wrote 2 lines to demo.py`` then ``  1 def hello():``. Only
                # a file tool sets it — a shell command's output is unbounded,
                # and this rides the event rather than being read back.
                **(result.data.get("preview") or {}),
                thoughts=0,
            )
            result.duration_ms = duration_ms
            # PostToolUse sees the tool's own output, so a hook can format a
            # file it just wrote or add a note to what the model is about to
            # read. A non-zero exit here is reported and ignored (it must not
            # undo a call that already ran), so the outcome is not returned.
            await self._fire_hooks(
                session_id,
                "PostToolUse",
                tool_name=call.name,
                tool_input=args,
                tool_result=result.content,
                tool_use_id=call.id,
                duration_ms=duration_ms,
                prompt_id=turn["id"],
                mode=mode,
            )
            return result
        except (PermissionDeniedError, PluginVeto) as exc:
            # ``⎿ Not run · rejected`` is Claude Code's result line for a call
            # the user refused (capture 19); the tool result carries it to the
            # model, and the transcript row draws the failure.
            await self.runtime.dispatcher.emit(
                TOOL_FAILED,
                session_id=session_id,
                agent_id=agent["id"],
                execution_id=execution_id,
                tool_use_id=call.id,
                tool=call.name,
                error=str(exc),
                rejected=True,
                # It never ran, but the refusal is still a span the row shows;
                # the time the human took to say no is not the tool's.
                duration_ms=0,
            )
            return ToolResult(content=f"{exc}", is_error=True)
        except Exception as exc:
            await self.runtime.dispatcher.emit(
                TOOL_FAILED,
                session_id=session_id,
                agent_id=agent["id"],
                execution_id=execution_id,
                tool_use_id=call.id,
                tool=call.name,
                error=str(exc),
                # How far it got before it failed is information.
                duration_ms=duration_ms,
            )
            return ToolResult(content=f"Error: {exc}", is_error=True, duration_ms=duration_ms)

    async def _fire_hooks(
        self,
        session_id: str,
        event: str,
        *,
        tool_name: str = "",
        tool_input: dict | None = None,
        tool_result: str | dict = "",
        prompt: str = "",
        prompt_id: str = "",
        tool_use_id: str = "",
        duration_ms: int | None = None,
        mode: str = "",
        stop_hook_active: bool = False,
        last_assistant_message: str = "",
    ) -> str:
        """Run this workspace's hooks for *event*; the blocking reason, or ``""``.

        A ``PreToolUse`` hook that exits ``2`` blocks, and its message is what
        the caller returns as the tool's result. For every other event the
        outcome is recorded as a notice and the turn carries on: a ``Stop`` hook
        that fails must not turn a finished answer into an error.

        A hook that succeeds and writes to stdout contributes *added context*,
        which is appended to the turn's conversation as a system note rather than
        injected into the answer — the model reads it, the transcript shows it as
        a notice, and nothing is attributed to the assistant that it did not say.

        The payload is built to Claude Code v2.1.337's measured shape
        (:func:`agt.hooks.payload_for`), so a hook written against Claude Code's
        documentation reads the fields it expects: the mode is translated
        (:func:`agt.hooks.permission_mode_for_hooks`), the turn's id becomes
        ``prompt_id``, and ``PostToolUse`` gets the call's own ``tool_use_id``
        and ``duration_ms``.
        """
        hooks_for = getattr(self.runtime, "hooks_for", None)
        if hooks_for is None:
            return ""
        workspace = await self.runtime._resolve_session_workspace(session_id)
        registry = hooks_for(workspace)
        if registry.load_error:
            await self.runtime.items.append(
                session_id,
                "notice",
                content=registry.load_error,
                payload={"severity": "warning", "hooks": True},
            )
        subject = tool_name if event in {"PreToolUse", "PostToolUse"} else ""
        data = payload_for(
            event,
            session_id=session_id,
            cwd=str(workspace or ""),
            tool_name=tool_name,
            tool_input=tool_input,
            tool_result=tool_result,
            prompt=prompt,
            permission_mode=permission_mode_for_hooks(mode),
            prompt_id=prompt_id,
            tool_use_id=tool_use_id,
            duration_ms=duration_ms,
            effort=str(self.runtime.config.model.effort or "") or "",
            model=str(self.runtime.config.model.name or ""),
            source="startup",
            stop_hook_active=stop_hook_active if event == "Stop" else None,
            last_assistant_message=last_assistant_message,
        )
        outcomes = await run_event(
            registry, event, data, workspace=workspace, subject=subject
        )
        if not outcomes:
            return ""
        for outcome in outcomes:
            if outcome.blocked:
                reason = outcome.message or f"blocked by a {event} hook"
                await self.runtime.items.append(
                    session_id,
                    "notice",
                    content=f"Blocked: {reason}",
                    payload={"severity": "warning", "hook_event": event},
                )
                return reason
            if outcome.failed or outcome.timed_out:
                await self.runtime.items.append(
                    session_id,
                    "notice",
                    content=outcome.describe(),
                    payload={"severity": "warning", "hook_event": event},
                )
            elif outcome.context:
                await self.runtime.items.append(
                    session_id,
                    "notice",
                    content=outcome.context[:2000],
                    payload={"severity": "info", "hook_event": event, "added_context": True},
                )
        return ""

    async def _authorize(self, session_id: str, agent: dict, tool, args: dict, mode: str) -> None:
        """Enforce the permission mode, then grants, then ask a human."""
        if not tool.mutating and tool.category is None:
            return
        if self.runtime.modes.is_plan(mode):
            # Plan mode is read-only. Bash is allowed only for commands on the
            # read-only allow-list (Claude Code behaves the same way); a write
            # names ExitPlanMode so the model knows the way out.
            if tool.category in {"file_write", "file_delete", "shell"}:
                if tool.category == "shell" and is_read_only_command(
                    str(args.get("command") or "")
                ):
                    return
                raise PermissionDeniedError(
                    "plan mode is read-only; call ExitPlanMode to get the plan "
                    "approved before changing anything"
                )
            if tool.mutating:
                raise PermissionDeniedError(
                    "plan mode is read-only; call ExitPlanMode to get the plan "
                    "approved before changing anything"
                )
            return
        if self.runtime.modes.bypasses(mode) and not _is_protected(args):
            return
        if self.runtime.modes.allows_edits(mode) and tool.category == "file_write":
            return
        if tool.category is None:
            return
        subject = _subject_for(tool.name, args)
        grant = await self.runtime.grants.matches(
            session_id=session_id, kind=tool.category, subject=subject
        )
        if grant is not None and grant["decision"] == "allow":
            return
        if self.runtime.modes.denies_asks(mode):
            raise PermissionDeniedError(
                f"{tool.name} needs approval but the session is in dontAsk mode"
            )
        decision = await self.runtime.permissions.request(
            agent_id=agent["id"],
            session_id=session_id,
            category=tool.category,
            operation=tool.name,
            args=args,
            reason=f"{tool.name} requested by {agent['name']}",
        )
        if decision.get("status") not in {"approved", "auto_approved"}:
            # A rejection may carry the comment the user typed (PERM-04): the
            # tool did not run, and the model is told what to do differently.
            note = decision.get("note")
            raise PermissionDeniedError(
                f"Not run · rejected{': ' + str(note) if note else ''}"
            )

    async def _approve_plan(self, session_id: str, turn: dict, agent: dict, plan: str) -> bool:
        """Record the plan, ask the human, and apply the answer.

        Approving leaves plan mode (``acceptEdits``, Claude Code's choice after
        a plan is accepted); rejecting keeps plan mode so the model revises.

        The plan goes to its file before the human is asked (design D21), so the
        approval dialog's last row can name a path that exists (PLAN-04) and the
        planning header above the composer can too (PLAN-02).

        The decision belongs to the *client*: ``session.plan.decide`` records its
        choice in ``plan_state.decision`` and applies the mode and the name
        itself, so this method applies its own bookkeeping only when no client
        has (otherwise the dialog's "manually approve edits" would be overwritten
        by the ``acceptEdits`` default a moment later).
        """
        path = None
        try:
            path = str(write_plan_file(self.runtime.config, session_id, plan))
        except OSError:
            logger.warning("could not write the plan file for %s", session_id, exc_info=True)
        await self.runtime.items.append(
            session_id,
            "plan",
            content=plan,
            agent_id=agent["id"],
            turn_id=turn["id"],
            payload={"awaiting_approval": True, "path": path},
        )
        # Clear the decision marker *before* asking, so a decision left over
        # from an earlier plan cannot be mistaken for this one's answer.
        await self.runtime.db.execute(
            "UPDATE sessions SET plan_state = ?, updated_at = ? WHERE id = ?",
            (
                json.dumps(
                    {"content": plan, "approved": False, "decision": "", "updated_at": iso_now()}
                ),
                iso_now(),
                session_id,
            ),
        )
        approved = False
        try:
            decision = await self.runtime.permissions.request(
                agent_id=agent["id"],
                session_id=session_id,
                category="plan",
                operation="ExitPlanMode",
                args={"plan": plan, "path": path},
                reason="The agent finished planning and asks to start work",
                # The dialog opens from this event, so the request id it
                # answers must already be in the daemon's table: announcing
                # the plan before the request existed left the answer pointing
                # at nothing (the turn then waited out its timeout, and the
                # screen said "Plan rejected" while the mode said "manual").
                on_requested=lambda request_id: self.runtime.dispatcher.emit(
                    "session.plan_proposed",
                    session_id=session_id,
                    agent_id=agent["id"],
                    turn_id=turn["id"],
                    plan=plan,
                    request_id=request_id,
                ),
            )
            approved = decision.get("status") in {"approved", "auto_approved"}
        except Exception:
            logger.debug("plan approval failed", exc_info=True)
            approved = False

        row = await self.runtime.db.fetch_one(
            "SELECT plan_state FROM sessions WHERE id = ?", (session_id,)
        )
        current = json.loads(row["plan_state"]) if row and row["plan_state"] else {}
        if not isinstance(current, dict):
            current = {}
        # A client answered through ``session.plan.decide``: it owns the
        # decision, the mode and the name, and has already emitted the event.
        client_decided = bool(current.get("decision")) and current.get("content") == plan
        if client_decided:
            approved = bool(current.get("approved", approved))
            stored = json.dumps({**current, "content": plan, "updated_at": iso_now()})
        else:
            stored = json.dumps(
                {
                    "content": plan,
                    "approved": approved,
                    "decision": "approve" if approved else "reject",
                    "updated_at": iso_now(),
                }
            )
        await self.runtime.db.execute(
            "UPDATE sessions SET plan_state = ?, updated_at = ? WHERE id = ?",
            (stored, iso_now(), session_id),
        )
        if approved and not client_decided:
            await self.runtime.modes.set(session_id, "acceptEdits", by="plan-approval")
        # Record the decision on the plan's own item rather than appending a
        # second ``plan`` item whose *content* is a status word: the item log is
        # what the transcript draws, and a "Plan rejected" plan read back as a
        # plan is exactly the kind of claim the screen must not make.
        decided_payload = {
            "path": path,
            "approved": approved,
            "decision": str(current.get("decision") or ("approve" if approved else "reject")),
            "awaiting_approval": False,
        }
        await self.runtime.items.set_payload(
            session_id, "plan", decided_payload, turn_id=turn["id"]
        )
        await self.runtime.dispatcher.emit(
            "session.plan_updated",
            session_id=session_id,
            approved=approved,
            decision=decided_payload["decision"],
            path=path,
        )
        if not client_decided:
            await self.runtime.dispatcher.emit(
                "session.plan_decided", session_id=session_id, approved=approved
            )
        return approved

    async def _snapshot_files(self, session_id: str, turn: dict, tool, args: dict) -> None:
        if not tool.edits_files:
            return
        path = args.get("file_path") or args.get("path")
        if not path:
            return
        root = await self.runtime._resolve_session_workspace(session_id)
        if not root:
            return
        from pathlib import Path

        await self.runtime.checkpoints.create(
            session_id=session_id,
            prompt=turn["prompt"],
            item_id=turn["id"],
            turn_id=turn["id"],
            files=[str(Path(root) / path) if not str(path).startswith("/") else str(path)],
        )

    def _output_emitter(self, session_id: str, agent: dict, execution_id: str, tool: str):
        async def emit(line: str) -> None:
            await self.runtime.dispatcher.emit(
                TOOL_OUTPUT,
                session_id=session_id,
                agent_id=agent["id"],
                execution_id=execution_id,
                tool=tool,
                output=line,
            )

        return emit

    # ── context building ────────────────────────────────────────────────────
    async def _build_request(
        self, session_id: str, turn: dict, agent: dict, tools: list, config: ModelConfig | None = None
    ) -> Request:
        workspace = await self.runtime._resolve_session_workspace(session_id)
        system = await self.runtime.instructions.system_prompt(
            session_id=session_id,
            agent=agent,
            session=turn,
            # Resolved once here rather than twice: the same directory decides
            # the instructions, the agent definition's body and the skill index,
            # and an agent must not be told about skills from another project.
            workspace=workspace,
            runtime=self.runtime,
            # The skills index is the only way the model learns a skill exists,
            # so it is passed rather than left for a later "load on demand": the
            # registry decides which skills may be listed (a skill marked
            # `disable-model-invocation` is not one of them).
            skills=await self._skills_index(workspace),
        )
        messages = await self._messages(session_id, agent["id"])
        config = config or self._model_config(turn, agent)
        return Request(
            system=system,
            messages=messages,
            tools=[spec.to_provider() for spec in tools],
            max_tokens=config.max_tokens,
            temperature=config.temperature,
            thinking_budget=config.thinking_budget,
        )

    async def _skills_index(self, workspace: str | None) -> list[dict]:
        """The skills the model may be told about, in this workspace (EXT-04).

        A manifest that cannot be read is already a diagnostic on ``skills.list``
        and must not take a turn down with it, so an unexpected failure yields an
        empty index rather than an exception the loop would have to recover from.
        """
        registry = getattr(self.runtime, "skills", None)
        if registry is None:  # pragma: no cover - wired in lifecycle.start
            return []
        try:
            return registry.index(workspace)
        except Exception:  # a broken manifest must not fail a turn
            logger.warning("could not build the skill index", exc_info=True)
            return []

    def _with_references(self, item: dict, workspace_root: str | None) -> str:
        """The user's words, followed by the current contents of what they mentioned.

        ``@src/agt/tui/mentions.py`` in the prompt is only a *hint* to the
        model; the reference block is the file. It is rendered here rather than
        stored so the model sees the file as it is when the turn runs, and it is
        bounded (``MAX_TOTAL_BYTES``) so a mention of a huge log cannot crowd
        out the conversation (COMP-17).
        """
        content = item["content"]
        references = (item.get("payload") or {}).get("references") or []
        if not references or not workspace_root:
            return content
        from agt.workspaces.references import FileReference, render_references

        root = Path(workspace_root)
        block = render_references(
            [
                FileReference(
                    path=str(reference.get("path") or ""),
                    kind=str(reference.get("kind") or "file"),
                    absolute=str(root / str(reference.get("path") or "")),
                )
                for reference in references
                if isinstance(reference, dict) and reference.get("path")
            ]
        )
        if not block:
            return content
        return f"{content}\n\n{block}"

    async def _messages(self, session_id: str, agent_id: str) -> list[dict[str, Any]]:
        items = await self.runtime.items.list(session_id, include_hidden=False)
        # The workspace root is what a stored ``@`` reference is relative to;
        # resolving it once per request keeps ``_messages`` one pass.
        workspace_root = None
        resolver = getattr(self.runtime, "_resolve_session_workspace", None)
        if resolver is not None:
            try:
                workspace_root = await resolver(session_id)
            except Exception:  # pragma: no cover - a session without a workspace
                workspace_root = None
        messages: list[dict[str, Any]] = []
        pending_tool_results: list[ContentBlock] = []

        def flush_tool_results() -> None:
            nonlocal pending_tool_results
            if pending_tool_results:
                messages.append({"role": "user", "content": list(pending_tool_results)})
                pending_tool_results = []

        for item in items:
            if item.get("compacted_at"):
                continue
            kind = item["kind"]
            if kind == "user" or kind == "inbound_message":
                flush_tool_results()
                messages.append(
                    {"role": "user", "content": self._with_references(item, workspace_root)}
                )
            elif kind == "assistant":
                flush_tool_results()
                messages.append({"role": "assistant", "content": item["content"]})
            elif kind == "tool_use":
                payload = item["payload"]
                messages.append(
                    {
                        "role": "assistant",
                        "content": [
                            ContentBlock(
                                type="tool_use",
                                id=payload.get("tool_use_id", item["id"]),
                                name=payload.get("tool", item["content"]),
                                input=payload.get("input", {}),
                            )
                        ],
                    }
                )
            elif kind == "tool_result":
                payload = item["payload"]
                pending_tool_results.append(
                    ContentBlock(
                        type="tool_result",
                        id=payload.get("tool_use_id", ""),
                        content=item["content"],
                        is_error=bool(payload.get("is_error")),
                    )
                )
        flush_tool_results()
        # Merge consecutive same-role text messages, which some APIs reject.
        return _merge_roles(messages)

    def _tools_for(self, session_id: str, agent: dict) -> list:
        names = agent.get("tools") or None
        if isinstance(names, str):
            import json

            try:
                names = json.loads(names)
            except ValueError:
                names = None
        return tool_specs(names)

    async def model_config_for(self, session_id: str) -> ModelConfig:
        """The configuration a model request in *session_id* would use right now.

        Public because the goal evaluator makes its own short model call
        outside a turn: it must use the same model, effort and provider as the
        session it is judging, not a copy of that resolution.
        """
        agent = await self._agent_for(session_id, None)
        return await self._resolve_model_config(session_id, {}, agent)

    async def _resolve_model_config(self, session_id: str, turn: dict, agent: dict) -> ModelConfig:
        """The configuration for **one** model request (CMD-06).

        Called before every request of every round, so a ``/model`` switch made
        while a turn is streaming applies to the next request rather than to the
        next turn. Precedence: the turn's own model, the session's choice, the
        user default, the agent row, ``[model] name``.
        """
        service = getattr(self.runtime, "models", None)
        if service is None:  # pragma: no cover - wired in lifecycle.start
            return effective_config(self._model_config(turn, agent))
        current = await service.resolve(session_id)
        return effective_config(self._model_config(turn, agent, resolved=current))

    def _model_config(
        self, turn: dict, agent: dict, *, resolved: dict | None = None
    ) -> ModelConfig:
        cfg = self.runtime.config.model

        def _num(value):
            return float(value) if value is not None else None

        name = str(turn.get("model") or (resolved or {}).get("model") or agent.get("model") or cfg.name)
        effort = str((resolved or {}).get("effort") or "")
        return ModelConfig(
            name=name,
            base_url=cfg.base_url,
            api_key=cfg.api_key,
            timeout=cfg.timeout,
            temperature=cfg.temperature,
            max_tokens=cfg.max_tokens,
            context_window=cfg.context_window,
            protocol=cfg.protocol,
            thinking_budget=(
                effort_thinking_budget(effort, configured=cfg.thinking_budget)
                if effort
                else (cfg.thinking_budget or None)
            ),
            effort=effort,
            input_price=_num(cfg.input_price),
            output_price=_num(cfg.output_price),
            cache_read_price=_num(cfg.cache_read_price),
            cache_write_price=_num(cfg.cache_write_price),
        )

    # ── persistence helpers ─────────────────────────────────────────────────
    async def _agent_for(self, session_id: str, agent_id: str | None) -> dict:
        if agent_id:
            row = await self.runtime.agents.get(agent_id)
            if row is not None:
                return row
        session = await self.runtime.sessions.get(session_id)
        root = session.get("root_agent_id")
        if root:
            row = await self.runtime.agents.get(root)
            if row is not None:
                return row
        row = await self.runtime.db.fetch_one(
            "SELECT * FROM agents WHERE session_id = ? ORDER BY created_at LIMIT 1", (session_id,)
        )
        if row is None:
            raise ProtocolError(f"session {session_id!r} has no agent to run a turn")
        return row

    async def _append_user_item(self, session_id: str, turn: dict, agent_id: str) -> None:
        """Record the prompt, with the structured ``@`` references kept on it.

        The user item's *content* is the words the user typed, because that is
        what the transcript shows and what a rewind restores. The references the
        composer attached ride in the payload (COMP-17): they are a fact about
        the turn, so they survive a restart and a fork, and the model context is
        built from them at request time.
        """
        payload: dict[str, Any] = {"source": turn["source"]}
        references = [
            reference
            for reference in ((turn.get("payload") or {}).get("references") or [])
            if isinstance(reference, dict) and reference.get("path")
        ]
        if references:
            payload["references"] = [
                {"path": str(reference["path"]), "kind": str(reference.get("kind") or "file")}
                for reference in references
            ]
        await self.runtime.items.append(
            session_id,
            "user",
            content=turn["prompt"],
            role="user",
            agent_id=agent_id,
            turn_id=turn["id"],
            payload=payload,
        )

    async def _checkpoint(self, session_id: str, turn: dict) -> None:
        try:
            await self.runtime.checkpoints.create(
                session_id=session_id,
                prompt=turn["prompt"],
                turn_id=turn["id"],
                files=[],
            )
        except Exception:
            logger.debug("checkpoint creation skipped", exc_info=True)

    async def _inject_queued(self, session_id: str, turn: dict, agent: dict) -> None:
        row = await self.runtime.db.fetch_one(
            "SELECT * FROM pending_inputs WHERE session_id = ? AND delivered_at IS NULL"
            " ORDER BY created_at LIMIT 1",
            (session_id,),
        )
        if row is None:
            return
        await self.runtime.db.execute(
            "UPDATE pending_inputs SET delivered_at = datetime('now') WHERE id = ?", (row["id"],)
        )
        await self.runtime.items.append(
            session_id,
            "user",
            content=row["content"],
            role="user",
            agent_id=agent["id"],
            payload={"queued_command": True},
        )
        await self.runtime.dispatcher.emit(
            "turn.queued_delivered", session_id=session_id, turn_id=turn["id"], text=row["content"]
        )

    async def _record_usage(
        self, session_id: str, turn: dict, agent: dict, usage: Usage, *, model: str | None = None
    ) -> None:
        model = model or turn.get("model") or agent.get("model") or self.runtime.config.model.name
        cost = self._cost(model, usage)
        await self.runtime.db.execute(
            "INSERT INTO usage_records (id, session_id, agent_id, turn_id, model, input_tokens,"
            " output_tokens, cache_read_tokens, cache_write_tokens, cost_micro_usd, priced, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))",
            (
                f"use_{uuid.uuid4().hex[:12]}",
                session_id,
                agent["id"],
                turn["id"],
                model,
                usage.input_tokens,
                usage.output_tokens,
                usage.cache_read_tokens,
                usage.cache_write_tokens,
                cost,
                int(cost is not None),
            ),
        )
        await self.runtime.dispatcher.emit(
            "usage.recorded",
            session_id=session_id,
            agent_id=agent["id"],
            turn_id=turn["id"],
            model=model,
            priced=cost is not None,
            cost_micro_usd=cost,
            **_usage_fields(usage),
        )

    def _cost(self, model: str | None, usage: Usage) -> int | None:
        cfg = rates_for(model, self.runtime.config.model)
        if cfg.input_price is None or cfg.output_price is None:
            return None
        total = (
            usage.input_tokens * cfg.input_price
            + usage.output_tokens * cfg.output_price
            + usage.cache_read_tokens * (cfg.cache_read_price or 0.0)
            + usage.cache_write_tokens * (cfg.cache_write_price or 0.0)
        )
        return int(total)  # USD per million tokens * tokens == micro-USD

    async def _finish_summary(
        self,
        session_id: str,
        turn: dict,
        agent: dict,
        usage: Usage,
        stop_reason: str,
        started: float,
        *,
        state: dict | None = None,
    ) -> None:
        elapsed = asyncio.get_running_loop().time() - started
        background = await self.runtime.db.fetch_one(
            "SELECT COUNT(*) AS n FROM monitors WHERE session_id = ? AND state = 'running'",
            (session_id,),
        )
        monitors = int(background["n"]) if background else 0
        # BG-01: a shell the model put in the background is still running when
        # the turn closes, and Claude Code says so on the closing line
        # (``· 1 shell still running``). The count is the supervisor's, never a
        # guess: it is the number of live ``background_shell`` processes this
        # session owns.
        shells = len(self.runtime.supervisor.background_shells(session_id)) if (
            getattr(self.runtime, "supervisor", None) is not None
        ) else 0
        payload = {
            "duration_ms": int(elapsed * 1000),
            "stop_reason": stop_reason,
            **_usage_fields(usage),
            "still_running": shells + monitors,
            # The two kinds separately: the closing line names them
            # (``1 shell still running``, ``1 monitor still running``).
            "shells_still_running": shells,
            "monitors_still_running": monitors,
        }
        # The closing line names the model that answered; an effort is only
        # reported when it is not the endpoint default (REND-23).
        if state and state.get("model"):
            payload["model"] = state["model"]
        if state and state.get("effort") and state["effort"] != EFFORT_AUTO:
            payload["effort"] = state["effort"]
        await self.runtime.items.append(
            session_id,
            "turn_summary",
            content="",
            agent_id=agent["id"],
            turn_id=turn["id"],
            payload=payload,
        )


# ── helpers ──────────────────────────────────────────────────────────────────


def _idem_id(session_id: str, key: str) -> str:
    digest = uuid.uuid5(uuid.NAMESPACE_URL, f"agt:{session_id}:{key}")
    return f"turn_{digest.hex[:20]}"


def _usage_fields(usage: Usage) -> dict[str, int]:
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "cache_read_tokens": usage.cache_read_tokens,
        "cache_write_tokens": usage.cache_write_tokens,
    }


def _head_lines(text: str, count: int = 3) -> list[str]:
    return text.splitlines()[:count]


def _trim_data(data: dict[str, Any]) -> dict[str, Any]:
    """Keep tool payloads small enough for the item log (diffs truncated)."""
    out: dict[str, Any] = {}
    for key, value in data.items():
        if isinstance(value, str) and len(value) > 8000:
            out[key] = value[:8000] + "…"
        else:
            out[key] = value
    return out


def _subject_for(tool_name: str, args: dict) -> str:
    if tool_name == "Bash":
        return str(args.get("command", "")).strip()
    return str(args.get("file_path") or args.get("path") or args.get("pattern") or "").strip()


_PROTECTED = ("/etc/", "/usr/", "/bin/", "/sbin/", "/boot/", "/dev/", "/sys/")


def _is_protected(args: dict) -> bool:
    command = str(args.get("command") or "")
    path = str(args.get("file_path") or args.get("path") or "")
    for probe in (command, path):
        if any(marker in probe for marker in _PROTECTED):
            return True
        if "rm -rf /" in probe or "rm -rf ~" in probe:
            return True
    return False


def _merge_roles(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    merged: list[dict[str, Any]] = []
    for message in messages:
        if (
            merged
            and merged[-1]["role"] == message["role"]
            and isinstance(merged[-1]["content"], str)
            and isinstance(message["content"], str)
        ):
            merged[-1] = {"role": message["role"], "content": merged[-1]["content"] + "\n\n" + message["content"]}
        else:
            merged.append(message)
    return merged
