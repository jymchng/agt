# Session lifecycle and subagent hooks

On 2026-12-06, a headless Claude Code session ran under tmux against
`http://localhost:4000` using `gpt-6-luna`. It started a foreground
general-purpose subagent to calculate 17 + 25; both the subagent and parent
reported `42`, and the session exited with status 0.

The configured events were `SessionStart`, `SessionEnd`, `PreToolUse`,
`PostToolUse`, `PostToolUseFailure`, `SubagentStart`, `SubagentStop`, and
`Stop`. Claude Code calls its session-ending event `SessionEnd`.

The observed order was:

1. `SessionStart` (`source: startup`)
2. `PreToolUse` (`Agent`)
3. `SubagentStart`
4. `SubagentStop` (last assistant message: `42`)
5. `PostToolUse` (`Agent`, completed)
6. `Stop` (last assistant message: `42`)
7. `SessionEnd` (`reason: other`)

The hooks save their full inputs and the parent session's exported messaging
socket, plus whether a messaging token exists. The token value is not saved.
The directory also holds the available main and subagent transcripts and the
terminal capture. These may contain sensitive context and local paths. This
is one observed run, not a guarantee of hook ordering in every session; it
does not capture all internal runtime events or network traffic.
