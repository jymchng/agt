# Subagent and stop lifecycle hooks

On 2026-12-06, two Claude Code sessions ran under tmux against
`http://localhost:4000` using `gpt-6-luna`. Each spawned one general-purpose
subagent, requested a simple arithmetic answer, and exited with status 0.
Only `SubagentStart`, `SubagentStop`, and `Stop` hooks were configured in
each experiment's project settings. `hook.py` saves each complete hook input,
the exported session messaging socket, and whether a messaging token exists;
the token value is not saved.

Foreground event order: `SubagentStart`, `SubagentStop`, `Stop`.
`SubagentStop` reported `last_assistant_message: "42"` and the subagent
transcript path; the final `Stop` also reported `42`.

Background event order: `SubagentStart`, `Stop`, `SubagentStop`, `Stop`.
The first `Stop` reported a running background subagent and the parent's text
that it would report the answer. `SubagentStop` then reported `42`; the final
`Stop` reported `42` with no background tasks. The `background_tasks` snapshot
in the `SubagentStop` input still listed the agent as running; it was empty in
the later `Stop` input. One run establishes the observed ordering, not a
guarantee for all sessions.

Each directory contains raw hook records, main and subagent transcripts, and
the captured terminal. The `messaging_socket` is the exported session socket;
the captured events do not establish a separate socket for each subagent. The
artifacts can contain sensitive conversation context and paths. These selected
hooks do not capture every runtime event or network frame. Settings use an
absolute path to the hook in this checkout and must be adjusted if moved.
