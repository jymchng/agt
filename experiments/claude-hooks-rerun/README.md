# Foreground and background hook reruns

Both sessions ran under tmux on 2026-12-06 against `http://localhost:4000`,
with `gpt-6-luna`, and exited with status 0. The hooks record all tool calls
and the SessionStart, SessionEnd, SubagentStart, and SubagentStop events, not
just calls to `Agent`. They record the session's exported messaging socket and
whether a token was present, but deliberately do not record the token value.

Each directory contains `hooks.jsonl`, the complete available main and
subagent transcripts, and a terminal capture. The background directory also
contains the output file named by the `Agent` launch response. These transcripts
may contain prompts, context, paths, and other sensitive conversation data.
The recorded paths are from the experiment and need not remain live.

Foreground event order: `SessionStart`, `PreToolUse(Agent)`,
`SubagentStart`, `SubagentStop`, `PostToolUse(Agent)`, `SessionEnd`.
The `Agent` response reported `completed` and contained the answer `42`.

Background event order: `SessionStart`, `PreToolUse(Agent)`,
`PostToolUse(Agent)`, `SubagentStart`, `PreToolUse(ToolSearch)`,
`PostToolUse(ToolSearch)`, `SubagentStop`, `PreToolUse(SendMessage)`,
`SubagentStart`, `PostToolUse(SendMessage)`, `SubagentStop`, `SessionEnd`.
The initial `Agent` response reported `async_launched` and an output path.
The parent used `SendMessage` to resume the same agent ID; the captured
transcripts show the resulting work. The subagent answered `42`.

The messaging socket recorded by the hooks is the parent session's exported
inbox path. It does not establish a separate socket for the subagent. These
artifacts capture the selected hooks, transcripts, and terminal output; they
do not include all internal runtime events, network traffic, or token values.

The per-run `.claude/settings.json` files use the absolute path to the shared
`hook.py` in this checkout. Hook records append on subsequent runs.
