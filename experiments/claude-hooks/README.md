# Claude Code Agent hook experiment

On 2026-12-06, a headless Claude Code session ran inside tmux in this
directory against `http://localhost:4000` using model `gpt-6-luna`. It was
asked to spawn a general-purpose `Agent` to calculate 17 + 25. The agent
returned `42`; the session exited with status 0.

`.claude/settings.json` configures `PreToolUse`, `PostToolUse`, and
`PostToolUseFailure` hooks for the `Agent` tool. `hook.py` appends the full
hook input as JSON lines to `hooks.jsonl`. The recorded pre event contains the
agent task; the post event contains its result, model, usage and duration.
`terminal.txt` is the captured tmux pane. Only pre and post fired in this run.
Hook input may contain sensitive prompts or tool results, so handle the log as
conversation data.

The provider endpoint accepted the placeholder `ANTHROPIC_AUTH_TOKEN=unused`;
this is not an API key. Claude Code warned that it did not recognize the model
name and assumed a one-million-token context window. An unrelated installed
SessionEnd hook reported cancellation after the answer; the process still
exited successfully.

To repeat from this directory, with a compatible local endpoint running:

```bash
ANTHROPIC_BASE_URL=http://localhost:4000 \
ANTHROPIC_AUTH_TOKEN=unused \
CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
claude --model gpt-6-luna --allowedTools Agent \
  -p 'Use the Agent tool to spawn exactly one general-purpose subagent. Ask it to calculate 17 plus 25 and report the answer. Wait for its result, then tell me what it said.'
```

The settings currently contain the absolute path to this checkout's `hook.py`;
update it if the directory moves. The log appends on each run.
