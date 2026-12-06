# Background addition with named hook records

On 2026-12-06, a headless Claude Code session ran under tmux against
`http://localhost:4000` using `gpt-6-luna`. It started a background
general-purpose subagent to calculate 19 + 23. The subagent and parent
reported `42`, and the session exited with status 0.

Each line in `hooks.jsonl` has a top-level `hook` naming the event and an
`event` object containing the full hook input. The observed sequence was
`SessionStart`, `PreToolUse(Agent)`, `PostToolUse(Agent)`, `SubagentStart`,
`SubagentStop`, `PreToolUse(ToolSearch)`, `PostToolUse(ToolSearch)`, `Stop`,
and `SessionEnd`. The Agent response reported `async_launched` and an output
file path; it did not itself contain the final answer.

The main and subagent transcripts, background output, and terminal capture
are included. These can contain sensitive conversation context and paths. The
hook records the parent session socket and whether a messaging token exists,
but not its value. This is one observed run, not a guarantee of hook ordering;
the capture does not include every internal runtime event or network frame.
