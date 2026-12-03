# Agent SDK Guide

Agent processes are independent OS programs. They speak agt's
language-neutral wire protocol (see `ipc-protocol.md`); the Python SDK is a
thin convenience layer over it. An agent does **not** need agt's internals
and never touches the runtime database.

## Minimal agent

```python
import asyncio
from agt.agents.sdk import AgentClient

async def main():
    client = AgentClient()
    client.on_message("user_message", handle)
    client.on_message("prompt", handle)
    await client.start()        # connect + register + receive context
    await client.progress("ready")
    await client.run_forever()  # until SIGTERM/SIGINT

async def handle(client: AgentClient, payload: dict):
    await client.progress(f"working on: {payload['content'][:50]}")
    await client.complete("done")

asyncio.run(main())
```

Spawn it yourself for testing, or point the runtime at it:

```toml
[agents]
default_agent_command = ["/usr/bin/python3", "-m", "my_org.my_agent"]
```

`AgentClient()` reads from the environment when spawned by the runtime:
`AGT_SOCKET_PATH`, `AGT_AGENT_ID`, `AGT_SESSION_ID`,
`AGT_PROCESS_INSTANCE_ID`, `AGT_PARENT_AGENT_ID`, `AGT_WORKSPACE_PATH`,
`AGT_WORKTREE_PATH`, `AGT_MODEL`, `AGT_MODEL_BASE_URL`, `AGT_MODEL_API_KEY`,
`AGT_MODEL_TIMEOUT`, `AGT_MODEL_TEMPERATURE`. Every parameter can also be
passed explicitly.

The model variables come from the `[model]` section of `config.toml`, which is
the single place an endpoint is configured:

```toml
[model]
base_url = "http://localhost:4000"   # any OpenAI-compatible endpoint
name = "gpt-6-luna"
# api_key = "..."                    # omit when the endpoint needs none
timeout = 120
temperature = 0.0
```

## What `start()` gives you

`await client.start()` connects, sends `runtime.hello` (client_kind
`agent`), validates the registration against the supervisor (the runtime
checks the kernel peer pid — impersonating another agent is impossible),
receives the execution `context` and subscribes to the durable inbox queue
`agent:<agent_id>`. The context is an `AgentContext` dict with
`session_id`, `agent_id`, `parent_id`, `worktree_path`, `prompt`,
`inbox_queue` — attribute access works.

## Inbox and handlers

Messages arrive as `broker.deliver` pushes; the SDK acks each delivery
after your handler runs (at-least-once; ack on handler success, redelivery
on crash). Register handlers per payload `kind`:

| kind | meaning |
| --- | --- |
| `prompt` | initial session prompt |
| `user_message` | message from a user/other client |
| `agent_message` | message from another agent |
| `task_assignment` | a task was assigned |
| `child_result` | a child agent reported completion |
| `child_failed` | a child agent failed |
| `control` | runtime control (`interrupt`, `resume`) |

## Capabilities

```python
await client.progress("step 1", progress=25.0)   # agent.progress event
result = await client.run_tool("read_file", {"path": "README.md"})
await client.send_to_agent(other_agent_id, "over to you")
await client.send_to_parent("child reporting back")
child = await client.spawn_child("researcher", role="worker")
await client.complete_task(task_id, result="implemented")
await client.complete("final result text")
await client.fail("exploded: details")
```

Tool calls go through the runtime's permission manager (`allow` executes,
`deny` raises, `ask` waits for a human on the Approvals page). Built-in
tools: `exec` (argv list only — shell strings are rejected), `read_file`,
`list_files`, `write_file`, `delete_file`. Paths are validated against the
agent's worktree/workspace root; `..` escapes are refused.

## Lifecycle rules

- The process **is** the instance: on restart it gets a new
  `process_instance_id` while keeping its logical `agent_id`. Restart
  policies (`never`, `on_failure`, `always`, `on_disconnect`) live in the
  runtime; a completed agent is never restarted.
- Exit code 0 after `complete()` is a clean exit; the supervisor treats it
  as normal completion.
- `run_forever()` installs SIGTERM/SIGINT handlers; the runtime's graceful
  shutdown gives you time to checkpoint before SIGKILL.

## Reference agent

`python -m agt.examples.echo_agent` is a deterministic agent used as the
default command: it echoes prompts through progress events, lists the
workspace (read-only), completes on the message `"complete"` (or `"done"`),
spawns children on `"spawn:<name>"` and completes tasks assigned to it.
Set `AGT_ECHO_AUTOCOMPLETE=1` to complete after the first message.

## Wire protocol without Python

Any language can implement an agent: connect to the socket, send the hello
frame with `client_kind: "agent"`, consume `broker.deliver` pushes for the
inbox, ack them, and issue `agent.progress` / `agent.complete` requests.
The protocol is versioned NDJSON — see `ipc-protocol.md` for the full
envelope and error codes.
