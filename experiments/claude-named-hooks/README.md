# Addition experiment with named hook records

On 2026-12-06, Claude Code ran under tmux against `http://localhost:4000`
using `gpt-6-luna`. It started a foreground general-purpose subagent to
calculate 17 + 25. The answer was `42`; the session exited with status 0.

`hooks.jsonl` has one record per hook invocation. Its top-level `hook` field
names the hook, while `event` contains Claude Code's complete hook input.
For this run the order was `SessionStart`, `PreToolUse`, `SubagentStart`,
`SubagentStop`, `PostToolUse`, `Stop`, and `SessionEnd`.

The logger records the exported session socket and whether a messaging token
exists, but not the token value. The available main and subagent transcripts
and terminal capture are also saved. These files can contain sensitive
conversation context and local paths. The selected hooks do not capture all
internal runtime events or network traffic. The hook configuration uses an
absolute path to this checkout and must be adjusted if moved.
