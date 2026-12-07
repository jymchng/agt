# Running a real agt session under WASIX

This is the acceptance probe for "agt sessions work on Wasmer". It is not a
mock: it starts the same `agt.runtime.lifecycle.Runtime` the daemon starts, over
the real TCP IPC transport, creates a session through the real `session.create`
route, submits real turns through `turn.submit`, and reports what the real
database says afterwards.

Observed on 2026-12-06 (Wasmer CLI 7.5.0, `python/python` 3.13.15):

```
config              transport=tcp model=gpt-6.2-sol
runtime_started     endpoint=tcp:127.0.0.1:18913
ipc_hello           protocol_version=1
session_created     session_01M96F… root_agent_id=agent_01M96F…
turn_submitted      turn_01M96F… status=queued
turn_finished       status=completed input_tokens=3268 output_tokens=9
answer              WASIX-OK
second_turn_finished status=completed
item_kinds          [user, assistant, turn_summary, user, tool_use, tool_result, assistant, turn_summary]
tool                tool_use Read
tool                tool_result 1<TAB>wasix-file-ok
runtime_stopped
```

A stage that fails prints the exception it failed with; no stage is marked
green because the one before it was.

## Reproducing it

1. **Install the dependencies into an importable directory.** PyPI serves no
   `wasip1`/cp313 `pydantic-core` wheel, so use Wasmer's own index:

   ```sh
   pip install --platform wasix_wasm32 --python-version 3.13 \
     --implementation cp --abi cp313 --only-binary :all: \
     --index-url https://python-registry.wasix.org/simple \
     --target "$PWD/.wasix/site" pydantic textual aiosqlite rich
   ```

2. **Put a ChatGPT credential where the runtime can read it**, mode `0600`.
   `tools/import_codex_login.py` converts a `~/.codex/auth.json`; `agt login`
   writes one from scratch.

3. **Run it**, mounting the repository at `/app`:

   ```sh
   wasmer run --volume "$PWD:/app" --net python/python -- \
     /app/experiments/wasix-runtime/probe_runtime.py
   ```

   The script sets `AGT_CHATGPT_SESSION` and `XDG_DATA_HOME` to its own scratch
   paths (`.wasix/run`, `.wasix/data`) with `os.environ.setdefault`, so a host
   value is never silently overridden and a WASIX run needs no `-e`: `wasmer run
   -e KEY=VALUE` failed to start the package at all (`Unable to get metadata`),
   while an in-process child inherits the parent's environment normally.

4. Read the JSON on stdout: the last line is `REPORT {...}` with every stage.
   `turn_finished status="completed"` with non-zero tokens plus a
   `tool_result` line is a pass; nothing else is.

## What it exercises that a shell probe cannot

- the **no-home path**: WASIX sets no `HOME` and `Path.home()` raises, so the
  instructions/skills/agent-definition loaders all had to survive it;
- the **thread process backend**: no `start_new_session`, no asyncio pipe
  transports;
- **optional `git`**: the image has no git binary, so `session.create` proceeds
  without a worktree instead of failing;
- the **in-daemon turn engine and provider layer**, against the live endpoint;
- the **tool loop**, which only runs once the session's sandbox root resolves —
  which is why the `Read` result is the line that proves the workspace
  registered.

## Not covered

This is the local WASIX runtime, not a deployed Edge app: it says nothing about
Edge ingress, ephemeral instances, the S3 volume, persistence across restarts or
Git operations. See `docs/wasmer-deployment.md` for the deployment path and its
remaining gaps, and `docs/wasmer-experiment.md` for the findings in prose.

The probe writes only to `.wasix/` (scratch, git-ignored) and needs network
access for the provider.

## The host-side gate: `probe_chatgpt_host.py`

`sessions work on Wasmer` needs auth to work; this probe is the auth gate that
does not involve WASIX at all, so a failure here is never blamed on the
platform. It uses `agt.auth.credentials.load_session`,
`agt.providers.chatgpt.ChatGPTProvider`, `agt.providers.codex_models.discover`
and the real `Read` handler from `agt.turns.tools`.

```sh
uv run python experiments/wasix-runtime/probe_chatgpt_host.py
```

Measured 2026-12-06 (plan `plus`, credential at
`~/.local/share/agt/chatgpt.json`):

```
config        base_url=https://chatgpt.com/backend-api/codex protocol=chatgpt
account       <user>@example.com plan=plus
catalogue     readable=true count=8 effective=gpt-6-luna
turn_done     stop_reason=end_turn input_tokens=31 output_tokens=9
answer        LIVE-HOST-OK
tool_calls    ["Read"] {"file_path": "experiments/wasix-runtime/tool-target.txt"}
tool_result   is_error=false content="1\tprobe-file-content"
verdict       ok=true
```

Exit status is 0 only when a turn returned text **and** a tool call ran; the
last line is `REPORT {...}` with every stage.

### What writing this probe caught

Two defects, both real and both fixed:

1. **The probe inherited the user's `~/.config/agt/config.toml`**, which pointed
   at a local gateway (`protocol = "anthropic"`, `base_url =
   http://localhost:4000`). It would have "passed" against a mock endpoint while
   proving nothing about the ChatGPT path. It now builds its `ModelConfig`
   explicitly (overridable with `PROBE_BASE_URL`/`PROBE_MODEL`) and reports the
   config file's values next to its own, so the difference is visible.
2. **`data_dir()` had silently moved the user's data.** Giving the shared
   helper the last path component (`share`) instead of the home-relative
   default (`.local/share`) resolved the data directory to `~/share/agt`, so the
   credential `agt login` had written was invisible and `agt auth` reported
   "not signed in" while the file sat in the right place all along. Fixed, and
   pinned by
   `tests/unit/test_no_home_directory.py::test_data_dir_keeps_the_xdg_default_layout_with_a_home`
   and `::test_the_credential_is_looked_for_where_login_wrote_it`.
3. **The credential source must be an awaited callable.** Passing the value
   raises `'CodexCredential' object can't be awaited`; the provider takes a
   `CredentialSource` so it can refresh before a request.

The first two are exactly the class of bug a probe written to *assert* finds and
a probe written to *demonstrate* hides.

## The composition gate: the real TUI

Auth and sessions also have to work through the interface a user actually
types into, not just through the probe. With `uv run agt --config
<chatgpt config>` in a tmux pane on 2026-12-06, `tmux capture-pane -p` read back:

```
◆ session · chatgpt:gpt-6.2-sol

❯ hi
● Hi! What can I help you with?
✻ Baked for 2s · done 9:24 PM · 13 tokens

❯ Read /tmp/agtlive/gate.txt and reply with only its contents
● read 1 file.
● I can’t read /tmp/agtlive/gate.txt because it’s outside the workspace.
✻ Noodled for 3s · done 9:24 PM · 24 tokens

❯ Read .live-gate.txt and reply with only its contents
● read 1 file.
● workspace-inside-ok
✻ Cogitated for 2s · done 9:25 PM · 8 tokens
```

That one screen covers the three failures that look identical to a user: the
prompt was submitted as a turn (not queued to the inbox), the transcript came
from `items` (the echoed `❯` row and the assistant row are both there), and the
closing line has its duration because the `turn_summary` item had landed. The
tool rows show the sandbox refusing a path outside the workspace and reading one
inside it — the same rule, both directions.

Only `agt` was driven in tmux; the daemon was killed by PID afterwards and no
session was left attached.
