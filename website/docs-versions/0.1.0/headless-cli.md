# Headless CLI sessions

Run the checkout with `uv run agt`. A headless prompt starts the daemon if
needed, creates a session, submits a turn, waits for it, and prints the answer:

```bash
uv run agt -p "Explain this project"
```

Use `--workspace` to set the workspace for a new session. Without it, the
current directory is used. Use `--output-format json` to receive the session
ID, result, status, and usage as a JSON object; `stream-json` emits JSON lines
as the turn progresses. `--timeout` sets the wait limit in seconds.

Resume an existing session by ID, unambiguous ID prefix, or name, or use `-c`
for the most recent session in the current workspace:

```bash
uv run agt sessions list
uv run agt -r SESSION_ID -p "Continue the task"
uv run agt -c -p "Summarize what we did"
```

Prompts can also come from standard input, for example:

```bash
uv run agt -p < prompt.txt
```

This sends the file's contents as text; it is not a structured
file attachment. For structured workspace references and the daemon protocol,
see [ipc-protocol.md](/docs/0.1.0/ipc-protocol.md).

## Example: build a FastAPI app in a temporary workspace

This example was exercised against the daemon on 2026-12-06:

```bash
workspace=$(mktemp -d /tmp/agt-fastapi-example.XXXXXX)
uv run agt --workspace "$workspace" --permission-mode acceptEdits \
  --output-format json --timeout 120 \
  -p 'Create a minimal working FastAPI hello world example in this workspace, with dependency instructions and a GET / endpoint returning JSON. Write the necessary files.'
```

The session created `main.py`, `requirements.txt`, and `README.md`. The app's
`GET /` returned `{"message": "Hello, World!"}` with HTTP 200 when checked
using FastAPI's test client. To run it as a server, follow the generated
README's dependency installation and `uvicorn main:app --reload` instructions.

In this run, the agent first requested permission to run `pwd && ls -la`.
`acceptEdits` allowed file edits but did not automatically approve that shell
command; the headless request waited until it was approved through the daemon's
`permission.respond` IPC method. A headless integration must handle pending
permission requests, or the turn can wait until its timeout. Approval should
be based on the actual requested operation. See the
[IPC protocol](/docs/0.1.0/ipc-protocol.md) for permission and turn methods.
