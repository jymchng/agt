# IPC: methods, authorization, frames, clients

The daemon serves the TUI, the CLI and agents over one protocol
([ipc-protocol.md](../ipc-protocol.md)). Points on the server side run in the
daemon; `ipc.client.*` run in the process that asks.

## Looking and reloading

| Method | Answer |
| --- | --- |
| `plugins.list` | the daemon's plugins, their state and recorded errors |
| `plugins.points` | the daemon's points, tables (with the owners of each key), components and live patches |
| `plugins.reload` | unloads and loads every plugin; also `restart_required` |

`plugins.points` lists the points and tables of what the daemon has imported so
far. `agt plugins points` lists more, because it imports all of agt first; the
daemon must not, as that would load the TUI. Both list every component, built or
not. The owners are those of the process that answers. A handler on a name nobody
declared is listed with `declared: false`, which is how a typo shows.

`plugins.reload` may be called by the TUI and the CLI, not by an agent: it runs
whatever code is in the plugin directory, outside every permission check.

After a reload:

| Takes effect at once | Needs a daemon restart |
| --- | --- |
| tables: methods, authorization rules, services, backends, limits read when used | components built at start (`runtime.*`, `broker.*`, `processes.*`, `workspace.*`, `ipc.*` except `ipc.connection`), named in `restart_required` |
| points and patches | handlers of what happens once: `runtime.start`, `runtime.assembled`, `runtime.ready`, `logging.setup`, `ipc.endpoint` |
| `[plugins]` settings, read again | |

Only the daemon reloads. `agt plugins reload` calls this method; `/reload-plugins`
calls it and reloads the TUI too. A TUI or agent that is already running otherwise
keeps its plugins; the `plugins.reloaded` event tells clients that it happened.

## Tables

| Table | Entries |
| --- | --- |
| `ipc.methods` | request type -> `async def handler(api, conn, frame) -> dict`; the runtime is `api.runtime` |
| `ipc.agent_access` | method -> `True` when an agent's connection may call it |
| `ipc.authorization` | method or pattern (`broker.*`) -> `rule(api, conn, frame)`, plain or `async`, which raises to refuse |
| `ipc.client_kinds` | client kinds the handshake accepts (the keys) |
| `ipc.transports` | `[runtime] transport` name -> `agt.ipc.transport.Transport` |
| `ipc.limits` | `anonymous_grace`, `connect_timeout`, `request_timeout` (seconds) |
| `config.live_sections`, `config.deferred_sections` | config sections a reload applies at once, or to what starts afterwards |
| `config.writable_tables` | config tables `config.set` may write |
| `usage.input_roles` | conversation roles counted as model input |

**A method you add is closed to agents** until you set it to `True` in
`ipc.agent_access`; clients can call it at once. The classes of agt's own methods
are in [ipc-protocol.md](../ipc-protocol.md#who-may-call-what). Setting one of
them to `True` hands a user's decision to a model: with `permission.respond` an
agent approves its own commands.

What agents may call, and everything clients call, then goes through
`ipc.authorization`. Every rule whose key matches must pass, and one that fails
for any reason refuses. A rule never opens a method that `ipc.agent_access`
closes. Adding a rule under a key agt uses replaces agt's, and removing one
removes a security check: without `agent.*` an agent can report for another,
without `broker.*` it can read another's inbox. `wrap` adds to a rule.

```python
from agt.exceptions import AuthorizationError

def activate(api):
    async def tail(router, conn, frame):
        rows = await router.runtime.db.fetch_all(
            "SELECT event_type FROM events ORDER BY seq DESC LIMIT ?", (frame.payload.get("n", 5),)
        )
        return {"events": [row["event_type"] for row in rows]}

    def not_too_many(router, conn, frame):
        if frame.payload.get("n", 5) > 100:
            raise AuthorizationError("at most 100")

    api.registry("ipc.methods").add("events.tail", tail)
    api.registry("ipc.agent_access").add("events.tail", True)
    api.registry("ipc.authorization").add("events.tail", not_too_many)
```

`runtime.capabilities` lists the methods in the table, so clients see additions.

## Components

`runtime.api`, `runtime.ipc`, `runtime.session_overview`, `ipc.auth`,
`ipc.clients` (connected clients and their event patterns), and `ipc.connection`
(framing and buffering; built for each connection, on both sides).

## Points

| Point | Kind | Arguments or context |
| --- | --- | --- |
| `ipc.request` | around, async | any frame a client sends, `ping` and `runtime.hello` included: `(connection, frame)` -> payload |
| `ipc.authenticate` | around, async | `(connection, payload)` -> welcome |
| `ipc.disconnected` | event | `runtime`, `connection` |
| `ipc.event` | filter, async | an event frame for one client; `event`, `connection`. `PluginVeto` withholds it |
| `ipc.capabilities` | filter, async | the `runtime.capabilities` answer; `runtime`, `connection` |
| `runtime.status` | filter, async | the `runtime.status` answer; `runtime` |
| `usage.report` | filter, async | a usage report; `runtime`, `scope` (`session`, `runtime`, `usage`, `stats`), `session_id` |
| `usage.estimate_tokens` | around | `(characters)` -> tokens |
| `config.reload` | around, async | `(runtime)` -> report |
| `config.set` | around, async | `(runtime, key, value)` -> result |
| `ipc.endpoint` | filter | the `Endpoint` the daemon listens on and its clients connect to; `section` |
| `ipc.socket_directory` | around | `(requested)` -> `SocketDirectory` |
| `ipc.client.connect` | around, async | `(client, **hello)` -> welcome |
| `ipc.client.request` | around, async | `(client, request_type, payload, timeout)` -> answer |
| `ipc.client.push` | filter | a frame the daemon pushed; `client`. `PluginVeto` drops it |

`ipc.endpoint` chooses the transport and its address. For `unix`, daemon and
clients use `[runtime] socket_path`, so change that setting to move the socket.

The `ipc.request` handler runs before authentication and authorization, so one
that answers by itself answers anyone who can connect.

```python
import time

def activate(api):
    @api.around("ipc.request")
    async def slow_log(call_next, conn, frame):
        started = time.monotonic()
        try:
            return await call_next(conn, frame)
        finally:
            if (took := time.monotonic() - started) > 1:
                api.log.warning("%s took %.1fs", frame.type, took)
```
