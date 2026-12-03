"""Reference agent built on the agt SDK.

Behaviour (deterministic, no external LLM required):

* ``prompt`` / ``user_message`` — echoes the content back through progress
  events, attempts a read-only tool call when a workspace is attached, and
  stays idle for further messages.
* ``complete`` / ``done`` message content — reports completion and exits.
* ``spawn:<name>`` — spawns a subagent through the runtime.
* ``task_assignment`` — reports progress and completes the task.

Set ``AGT_ECHO_AUTOCOMPLETE=1`` to complete after the first message.
"""

from __future__ import annotations

import asyncio
import logging
import os

from agt.agents.sdk import AgentClient

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("echo_agent")


async def handle_message(client: AgentClient, payload: dict) -> None:
    content = str(payload.get("content", "")).strip()
    kind = payload.get("kind", "user_message")

    if kind == "control":
        await client.progress("control received; continuing")
        return

    if kind == "child_result":
        await client.progress(f"child reported: {content[:200]}")
        return

    if kind == "task_assignment":
        await client.progress(f"working on task: {content[:120]}")
        await asyncio.sleep(0.05)
        await client.progress("task work simulated")
        task_id = payload.get("task_id")
        if task_id:
            await client.complete_task(task_id, result=f"echo: {content}")
        return

    if content.lower() in {"complete", "done"}:
        await client.progress("completion requested")
        await client.complete("echo agent finished cleanly")
        return

    if content.lower().startswith("spawn:"):
        child_name = content.split(":", 1)[1].strip() or "child"
        await client.progress(f"spawning subagent {child_name!r}")
        await client.spawn_child(child_name, role="worker")
        await client.progress(f"subagent {child_name!r} spawned")
        return

    await client.progress(f"analyzing: {content[:160]}")
    await asyncio.sleep(0.05)

    worktree = client.context.worktree_path or client.context.get("workspace_path")
    if worktree:
        try:
            listing = await client.run_tool("list_files", {"path": "."})
            names = [entry["name"] for entry in listing.get("entries", [])][:10]
            await client.progress(f"workspace contains: {', '.join(names) or '(empty)'}")
        except Exception as exc:
            await client.progress(f"tool call skipped: {exc}")

    await client.progress(f"echo: {content[:200]}")

    if os.environ.get("AGT_ECHO_AUTOCOMPLETE") == "1":
        await client.complete("echo agent finished (autocomplete)")


async def main() -> None:
    client = AgentClient(name="echo")
    client.on_message("prompt", lambda payload: handle_message(client, payload))
    client.on_message("user_message", lambda payload: handle_message(client, payload))
    client.on_message("agent_message", lambda payload: handle_message(client, payload))
    client.on_message("child_result", lambda payload: handle_message(client, payload))
    client.on_message("task_assignment", lambda payload: handle_message(client, payload))
    client.on_message("control", lambda payload: handle_message(client, payload))
    try:
        await client.start()
        await client.progress("echo agent ready")
        await client.run_forever()
    except Exception as exc:
        logger.exception("echo agent crashed: %s", exc)
        try:
            await client.fail(str(exc))
        except Exception:
            pass
    finally:
        await client.stop()


if __name__ == "__main__":
    asyncio.run(main())
