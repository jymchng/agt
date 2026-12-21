# Claude Code cloud execution and remote agents

Research checked on 2026-12-06 against Anthropic's public documentation. No
Claude Code session was run or inspected during this investigation. This
document distinguishes documented behavior from a possible design for agt.

## Findings

Claude Code's ordinary `Agent` subagent, a separate cloud session, and Remote
Control are different features. A subagent has its own context and returns a
result to its parent; a cloud session is a separately scheduled session. The
public documentation does not establish that an ordinary `Agent` tool call can
choose a remote host for just that subagent.

From an eligible, authenticated Claude Code installation, the documented
`claude --cloud "task"` starts an independent cloud session; multiple calls
create multiple sessions. A follow-up can be queued with
`claude -p "message" --cloud <session-id>`. This queues the message and exits;
it is not a request/reply API. Cloud sessions use Anthropic account
authentication and are not generally available via third-party providers. A
GitHub-backed session normally clones the pushed branch, not the local dirty
checkout; the documented bundle fallback has different rules. See
[cloud sessions](https://code.claude.com/docs/en/claude-code-on-the-web).

For eligible Team and Enterprise organizations, Anthropic also documents
[self-hosted environments](https://code.claude.com/docs/en/self-hosted-environments):
its control plane queues a cloud session, a long-lived runner on the customer's
infrastructure polls and claims it, prepares a checkout, and starts a Claude
Code process. The runner's queue polling, session event stream, and normally
model inference use outbound HTTPS to Anthropic. Anthropic says it does not
connect inbound to the runner. This feature is a public beta with plan and
organization-policy restrictions; the control plane remains Anthropic-hosted.

[Remote Control](https://code.claude.com/docs/en/remote-control) is another
route: a Claude Code process runs on your machine, including a cloud VM you
operate, and connects outward to Anthropic over HTTPS. A browser or mobile
client controls that existing process through the service. It is not the same
as creating a cloud session and it requires the documented account and
configuration. The public docs describe polling and a TLS-protected streaming
connection, not an exposed UDP endpoint.

Claude can use `ListAgents` and `SendMessage` to reach other sessions. Local
sessions use per-session Unix sockets on Unix-like systems; other-machine and
cloud messages travel through Anthropic's service. A cloud session cannot use
`SendMessage` to answer a message from another machine; the documented
alternative is to inspect its cloud transcript. Thus cross-session messaging is
not a general bidirectional parent/child result channel. See
[cross-session messaging](https://code.claude.com/docs/en/cross-session-messaging).

## SDK and SSH option

The TypeScript Agent SDK documents a
[`spawnClaudeCodeProcess` hook](https://code.claude.com/docs/en/agent-sdk/typescript)
specifically for VMs, containers, and remote environments. It receives command,
arguments, working directory, environment, and an abort signal. It must return a
`SpawnedProcess` with readable stdout, writable stdin, exit/error events, and
kill semantics. The SDK otherwise starts the CLI locally and communicates over
stdio ([hosting architecture](https://code.claude.com/docs/en/agent-sdk/hosting)).

An SSH implementation is therefore a plausible custom integration: run a
controlled remote launcher on a VM and carry the SDK's stdin/stdout stream over
an authenticated SSH channel. Disable pseudo-terminal allocation, keep stderr
separate from protocol stdout, preserve byte framing and backpressure, and map
exit, cancellation, and cleanup to the remote process. Do not interpolate
untrusted arguments into a shell command; use a fixed remote launcher with
structured arguments. Provision the remote working directory and credentials
explicitly. This is a design inference from the SDK interface, not a tested
example or evidence that built-in Claude subagents automatically run on SSH.
If the SSH link drops, stdio alone provides no durable delivery or automatic
resume: a remote supervisor, stable session IDs, event replay, and explicit
reconnect semantics would be needed for that behavior.

This SDK hook relocates an SDK-managed Claude Code **session**. Making a
foreground agent dispatch individual tasks to such sessions still requires an
orchestrator or custom tool that starts them and returns results. Neither the
SDK hook nor the SSH sketch proves that the built-in `Agent` tool routes each
child to a different machine.

## PreToolUse hooks and existing implementations

The documented [`PreToolUse` hook](https://code.claude.com/docs/en/hooks)
can match `Agent`, inspect the task and agent type, deny or allow the call,
modify its input, and add context. It does not expose a documented field for
replacing the `Agent` tool implementation or returning a successful remote
subagent result. `updatedInput` changes arguments for the same tool. A hook
could deny the local call and direct Claude to invoke a separate remote-worker
MCP tool; that is a model-mediated reroute, not transparent replacement of
the original call. A hook could also launch a remote job itself and return a
denial reason or context, but the result is then not a normal successful
`Agent` tool result and timeout, deduplication, cancellation, and permissions
must be designed explicitly. These are design possibilities, not tested
Claude Code behaviors.

Use a real custom MCP tool for remote delegation when a reliable structured
result is required. A hook can enforce policy around calls; the tool and its
orchestrator own the remote task lifecycle. `PostToolUse` can modify a tool
result only after a tool executes, so it does not by itself prevent the
original local subagent from running. Background agents and subagent handback
have different result timing, as the hooks reference describes.

GitHub examples examined on 2026-12-06:

- [Sterll/claude-terminal SSH launcher](https://github.com/Sterll/claude-terminal/blob/main/src/main/utils/sshClaudeSpawn.js)
  implements `spawnClaudeCodeProcess` by starting `ssh -T` and passing its
  stdin/stdout to the SDK; it separately handles stderr and SSH exit status.
  Its [tests](https://github.com/Sterll/claude-terminal/blob/main/tests/utils/sshClaudeSpawn.test.js)
  cover the launcher. This is a remote SDK session, not evidence that native
  `Agent` calls are individually redirected to different machines.
- [runloopai/remote-agents-sdk](https://github.com/runloopai/remote-agents-sdk)
  provides a cloud devbox plus Axon bidirectional message bus for remote
  Claude sessions. Its README lists streaming, tool events, cancellation, and
  auto-approval, and states that interactive permission requests are pending.
  This is a vendor-specific remote session integration, not an SSH hook.
- [Freestyle's sandbox guide](https://www.freestyle.sh/docs/guides/run-claude-code-in-a-sandbox)
  documents a VM bridge through `spawnClaudeCodeProcess`; it is a useful
  implementation reference, though not the same as a built-in `Agent` router.

These are source and documentation inspections, not independent end-to-end
tests or endorsements. No example was verified that transparently redirects
each native `Agent` call through `PreToolUse` and preserves all native
subagent lifecycle semantics.

## Implications for agt and Wasmer

For agt, use a transport-neutral parent/worker protocol over an authenticated,
reliable stream: SSH stdio for a first VM prototype, or an outbound TLS
connection from a long-lived remote runner to a durable coordinator. Carry
task IDs, session/agent IDs, ordered events, results, errors, cancellation,
and idempotency keys; maintain explicit authorization and separate workspace
and artifact handling. UDP alone does not provide the ordered, reliable byte
stream expected by the SDK, and exposing a UDP port is unnecessary for either
the documented Anthropic runner or the SSH approach.

Wasmer Edge remains an unverified target for the worker itself. The actual agt
daemon test and its subprocess limitations are documented in
[wasmer-experiment.md](wasmer-experiment.md). The successful single-process TCP
test is not proof of durable workers, cross-instance routing, or session
recovery. A conventional VM is the more direct first test of the SSH design.
