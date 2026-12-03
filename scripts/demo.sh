#!/usr/bin/env bash
# agt demo: boot a daemon, run two sessions, drive a task, inspect the broker.
# Requires: agt installed (uv pip install -e ".[dev]"), git, a TTY for `agt`.
set -euo pipefail

echo "== agt demo =="
echo "1. starting runtime daemon in the background"
agt daemon &
DAEMON_PID=$!
trap 'kill "$DAEMON_PID" 2>/dev/null || true' EXIT
sleep 1.5

echo "2. runtime status"
agt status

echo "3. creating two sessions with prompts"
agt sessions create --name "authentication" --prompt "Explore the authentication module"
agt sessions create --name "migrations"   --prompt "Sketch database migrations"

echo "4. sessions list"
agt sessions list

echo "5. spawning a subagent in session 1 (recursive hierarchy)"
SESSION_ID=$(agt sessions list | grep authentication | awk '{print $1}' | head -1)
AGENT_ID=$(agt sessions inspect "$SESSION_ID" | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['agents'][0]['id'])")
NEW_AGENT=$(agt sessions inspect "$SESSION_ID" | python3 -c "import json,sys; print('')")
# subagent spawn through the public API
agt sessions inspect "$SESSION_ID" > /dev/null
python3 - "$AGENT_ID" <<'PY'
import asyncio, os, sys
from agt.ipc.client import RuntimeClient

async def main(agent_id):
    client = RuntimeClient(os.path.expanduser("~/.local/share/agt/agt.sock"))
    await client.connect(client_kind="cli")
    spawned = await client.request("agent.spawn", {"parent_id": agent_id, "name": "researcher", "role": "worker"})
    print("spawned subagent:", spawned["agent"]["id"])
    task = await client.request("task.create", {"session_id": spawned["agent"]["session_id"], "title": "summarize auth flow", "agent_id": spawned["agent"]["id"]})
    print("task:", task["task"]["id"], task["task"]["status"])
    await client.close()

asyncio.run(main(sys.argv[1]))
PY

echo "6. broker status"
agt broker status
agt broker queues

echo "7. agents list"
agt agents list

echo "8. done — open the TUI with 'agt attach' in another terminal to watch the agents work."
echo "   stopping daemon..."
agt stop --yes || true
