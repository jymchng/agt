# Claude Code v2.1.337 hook payloads, measured

Captured 2026-12-07 from a live `claude` 2.1.337 session driven in tmux against
an Anthropic-compatible proxy (`ANTHROPIC_BASE_URL=http://localhost:4000`,
`--model gpt-6-luna`), in a scratch directory outside this repo.

The hook was a `command` hook on every event, invoked as
`claude --settings /tmp/cc-hooks/settings.json` (a project
`.claude/settings.json` was not used: the harness protects that path):

```json
{"hooks": {
  "PreToolUse":       [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 /tmp/cc-hooks/dump.py"}]}],
  "PostToolUse":      [{"matcher": "*", "hooks": [{"type": "command", "command": "python3 /tmp/cc-hooks/dump.py"}]}],
  "UserPromptSubmit": [{"hooks": [{"type": "command", "command": "python3 /tmp/cc-hooks/dump.py"}]}],
  "Stop":             [{"hooks": [{"type": "command", "command": "python3 /tmp/cc-hooks/dump.py"}]}],
  "SessionStart":     [{"hooks": [{"type": "command", "command": "python3 /tmp/cc-hooks/dump.py"}]}]
}}
```

`dump.py` read stdin and wrote it to `out/<hook_event_name>-<ns>.json`. The
verbatim files are beside this note in `hook-payloads/`.

## What the payloads say

The common block on every event, in this order:

```json
{"session_id": "...", "transcript_path": "...jsonl", "cwd": "/tmp/cc-capture", "hook_event_name": "..."}
```

Then per event:

| Event | Additional keys |
|---|---|
| `SessionStart` | `source` (`"startup"`), `model` |
| `UserPromptSubmit` | `prompt_id`, `permission_mode` (`"auto"`), `prompt` |
| `PreToolUse` | `prompt_id`, `permission_mode`, `effort: {level}`, `tool_name`, `tool_input`, `tool_use_id` |
| `PostToolUse` | as `PreToolUse`, plus `tool_response` and `duration_ms` |
| `Stop` | `prompt_id`, `permission_mode`, `effort: {level}`, `stop_hook_active`, `last_assistant_message`, `background_tasks: []`, `session_crons: []` |

Notes that a description would lose:

* `tool_use_id` is an **opaque id** (`call_704e2722ce974a6ca70cd5d07bb35751`),
  not the tool name; it is what pairs a `PostToolUse` with its `PreToolUse`.
* `tool_response` is an **object**, and its shape follows the tool:
  `Read` gives `{"type": "text", "file": {filePath, content, numLines,
  startLine, totalLines}}`. A hook that assumed a string would crash.
* `permission_mode` is the **session** mode, spelled CC's way (`auto`, and the
  documented `default`/`acceptEdits`/`plan`/`bypassPermissions`/`dontAsk`), not
  the permission prompt's answer.
* `effort` is nested (`{"level": "high"}`), not a bare string.
* `duration_ms` exists only on `PostToolUse`, and it was `135` for a `Read` —
  the tool's own time.
* `Stop` carries `last_assistant_message` (the markdown answer text) and two
  always-present lists, `background_tasks` and `session_crons`.
* A `prompt_id` is present from `UserPromptSubmit` onward, so a hook can group
  a whole turn. It is **stable within the turn** and different across turns.

## What agt changed because of this

`agt.hooks.payload_for` emitted `hook_event_name`/`session_id`/`cwd`/
`transcript_path`/`tool_name`/`tool_input`/`tool_response`/`prompt`, and its
`_fire_hooks` passed only the first set. It now also emits `prompt_id`,
`permission_mode` (translated by `permission_mode_for_hooks`), `tool_use_id`,
`duration_ms`, `effort`, `model`, `source`, `stop_hook_active` and
`last_assistant_message`, and wraps a string result as
`{"type": "text", "content": ...}` so the key's type never changes.
`tests/unit/test_hook_payload_shape.py` pins each of these against the captured
key sets.
