# Remote-session experiment: what the capture actually shows

On 2026-12-06, two interactive Claude Code sessions ran in this directory
against `http://localhost:4000` with model `gpt-6-luna`. `hooks.jsonl` is their
capture: 52 records across `PreToolUse` (27), `PostToolUse` (18),
`PostToolUseFailure` (5) and `SubagentStart` (2).

> An earlier version of this file said "no session has been started by this
> setup". That was wrong — the capture in this directory is from real runs. It
> is corrected here rather than deleted, because the correction is the point:
> a prepared directory and a measured one look identical until you read the log.

## What was observed

| Fact | Evidence in `hooks.jsonl` |
| --- | --- |
| Two sessions, not one | session ids `74525857…` (16:54–16:56 UTC) and `4694fad3…` (16:57–16:58 UTC) |
| Two different enclosing sockets | `messaging_socket` `/run/user/0/cc-socks/469078.sock` and `…/454970.sock` |
| A token existed in both | `messaging_token_present: true` in every record; the value is never written |
| One subagent, `Explore` | `SubagentStart` with `agent_id: a12609b5ca7f56067`, `agent_type: Explore` |
| Same subagent id in both sessions | the second session's `SubagentStart` repeats that id, so the id names the agent, not the process |
| No remote host was involved | every `Bash` input and every path in the log is local to this checkout |

### How to tell parent from subagent

This is the one thing the capture is genuinely useful for. A parent event has
**no** `agent_id`. A subagent event carries `agent_id` **and** `agent_type`.
From 16:55:35 on, the two streams interleave — the parent's `Read`s and the
subagent's `Skill`/`Bash`/`ToolSearch` calls are distinguishable only by that
field, not by ordering:

```
16:55:16 PreToolUse  Agent                        (parent asks for a subagent)
16:55:27 SubagentStart  a12609b5ca7f Explore      (11s after the request)
16:55:27 PostToolUse Agent                        (parent's call returns)
16:55:35 PreToolUse  Skill        a12609b5ca7f    (subagent, interleaved)
16:55:36 PreToolUse  Read                         (parent)
```

The `Agent` call was **foreground** here: `PostToolUse` lands in the same second
as `SubagentStart`, and the parent keeps working while the subagent runs. A
background call orders differently — see
[`claude-lifecycle-hooks`](../claude-lifecycle-hooks/README.md).

### What the capture does not show

- **No `SubagentStop` and no `Stop` records.** The sessions were not configured
  with those hooks, or ended before firing; either way the capture says nothing
  about how they terminated. Do not infer a clean exit from it.
- **No prompt text.** `UserPromptSubmit` is not hooked, so the instruction the
  user typed is not in the log; only what the model then did is.
- **No network trace.** The socket paths identify the *enclosing session's*
  exported messaging address. They do not show that a subagent has its own
  socket, and they do not show that anything ran remotely.
- **5 `PostToolUseFailure` records** are visible as failures of `Read`; the
  capture does not contain the tool output that explains them.

The `Agent` input asked for a read-only local investigation
(`"Read-only investigation in /root/python_projects/agt/experiments/claude-remote-manual"`),
so this run is evidence about **subagent attribution**, not about remote
execution. A claim that a session ran remotely has to be checked against the
host, the transport and the file operations — none of which are in this file.

## Reproducing it

```bash
cd experiments/claude-remote-manual
ANTHROPIC_BASE_URL=http://localhost:4000 \
ANTHROPIC_AUTH_TOKEN=unused \
CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
claude --model gpt-6-luna
```

`unused` is a placeholder for the local endpoint, not an API key. `.claude/settings.json`
hooks `PreToolUse`, `PostToolUse`, `PostToolUseFailure`, `SubagentStart`,
`SubagentStop` and `Stop` to `hook.py`, which appends each event with its
timestamp, the messaging socket path and whether a token was present. Watch it
with `tail -f hooks.jsonl`.

**Handle the log as conversation data.** Hook inputs carry prompts, source
code, tool results and local paths, and this file is appended across runs rather
than overwritten. Redact before sharing; the committed copy was checked for
key-shaped strings and e-mail addresses and contains none.
