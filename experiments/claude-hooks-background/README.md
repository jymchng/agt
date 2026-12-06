# Background subagent hook experiment

On 2026-12-06, a headless Claude Code session ran in tmux against
`http://localhost:4000` with `gpt-6-luna`. It was asked to start a
general-purpose background `Agent` to calculate 19 + 23 and wait for the
result. The terminal reported `42` and the session exited with status 0.

The recorded `PreToolUse` event contains `run_in_background: true`. The
`PostToolUse` event records `status: async_launched`, `isAsync: true`, the
agent ID, model, and a local `outputFile` path. It does not contain the final
answer. The output file subsequently recorded `42`; `agent-output.jsonl` is a
minimal excerpt of its user and assistant text, not the complete transcript.
`hooks.jsonl` holds the full hook inputs and `terminal.txt` is the captured
tmux pane. No socket or UDP address appeared in the hook response.

The provider accepted the placeholder `ANTHROPIC_AUTH_TOKEN=unused`; it is not
an API key. Claude Code warned that it did not recognize the model name and
assumed a one-million-token context window. Hook input can contain sensitive
prompt and tool data.

Repeat from this directory with a compatible local endpoint running:

```bash
ANTHROPIC_BASE_URL=http://localhost:4000 \
ANTHROPIC_AUTH_TOKEN=unused \
CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
claude --model gpt-6-luna --allowedTools Agent \
  -p 'Use the Agent tool to spawn exactly one general-purpose subagent in the background (run_in_background true). Ask it to calculate 19 plus 23 and report only the answer. Wait for its completion and tell me its answer.'
```

`.claude/settings.json` contains the absolute path to this checkout's hook;
update it if the directory moves. `hooks.jsonl` appends on subsequent runs.
