# Runtime: subsystems, services, events, broker, processes

Everything here runs in the daemon. Handlers of points marked *async* may be
`async`; `around` handlers must return what the operation returns (await it).

## What a reload changes

Tables and points are read when used, and services follow their table, so they
take effect at once. A **component** is read when the daemon builds the part:
a new factory for `runtime.*` or `broker.*` needs a daemon restart.

## Components

Every object the runtime constructs is `runtime.<attribute>`, where the
attribute is the one it has on `Runtime` (`src/agt/runtime/lifecycle.py`):

- storage: `db`, `migrator`, `events_repo`, `agents_repo`, `sessions_repo`,
  `tasks_repo`, `processes_repo`, `permissions_repo`, `workspaces_repo`,
  `broker_repo`, `conversations`, `turn_store`, `items`
- events: `bus`, `events_store`, `dispatcher`
- agents and work: `broker`, `supervisor`, `agents`, `hierarchy`, `orchestrator`,
  `sessions`, `tasks`, `scheduler`, `workspaces`, `delegation`, `turn_engine`
- policy and services: `permissions`, `tools`, `modes`, `autocompact`, `models`,
  `grants`, `todos`, `questions`, `trust`, `checkpoints`, `instructions`,
  `skills`, `monitors`, `goals`, `schedules`, `services`
- IPC: `api`, `ipc`

`runtime` itself is a component too. The broker is made of `broker.queues`,
`broker.producer`, `broker.consumers`, `broker.router`, `broker.acks` and
`broker.dead_letter`; the supervisor asks `processes.restart_calculator`.

```python
def activate(api):
    def fair(Base):
        class Consumers(Base):
            def next_consumer(self, queue_name):   # the least busy one
                return min(self._by_queue.get(queue_name, []), key=lambda c: c.deliveries, default=None)
        return Consumers
    api.wrap_component("broker.consumers", fair)
```

## Tables

| Table | Entries |
| --- | --- |
| `runtime.services` | name -> `async def service(runtime)`, a background task |
| `runtime.limits` | `scheduler_interval`, `tool_timeout`, `service_grace` (seconds) |
| `processes.backends` | name -> object with `name`, `has_process_groups`, `async spawn(argv, *, cwd, env, new_session)` |
| `processes.kinds` | process kind -> whether it registers over IPC and heartbeats |
| `processes.limits` | `output_lines`, `liveness_interval`, `stuck_grace` |
| `sandbox.guest_env` | environment variable -> whether it crosses into a sandbox |

### Services

```python
import asyncio

def activate(api):
    async def heartbeat(runtime):
        while True:
            await runtime.emit("heartbeat.tick", sessions=len(await runtime.sessions.list()))
            await asyncio.sleep(60)
    api.registry("runtime.services").add("heartbeat", heartbeat)
```

A service starts when the runtime is ready (or when the plugin loads, if that is
later) and is cancelled when the plugin unloads or the daemon stops, while the
database and broker still work: clean up in `finally`. One that raises is
recorded against its plugin and stays down; to restart it, loop inside it or run
around `runtime.service`.

## Points

### Lifecycle

| Point | Kind | Arguments or context |
| --- | --- | --- |
| `daemon.run` | around, async | `(config_path, *, monitor_enabled)` -> exit code |
| `daemon.pid_file` | filter | `Path`; `socket_path` |
| `logging.setup` | around | `(level, log_file)` |
| `runtime.start` | around, async | `(runtime)` |
| `runtime.assembled` | event, async | `runtime`; every part exists, none has started |
| `runtime.ready` | event, async | `runtime` |
| `runtime.stopping` | event, async | `runtime`; everything still works |
| `runtime.shutdown` | around, async | `(runtime, grace)`; if the handler raises, the daemon still shuts down |
| `runtime.service` | around, async | `(service, runtime, name)` |
| `ipc.endpoint` | filter | the `Endpoint` the daemon listens on and its clients connect to; `section` |
| `runtime.schedule_tick` | around, async | `()` |
| `runtime.validate_tool_path` | around | `(sandbox_root, candidate)` -> `Path`, or raises |

```python
import logging.handlers

def activate(api):
    @api.around("logging.setup")
    def syslog(call_next, level, log_file):
        call_next(level, log_file)
        logging.getLogger("agt").addHandler(logging.handlers.SysLogHandler("/dev/log"))
```

### Events

| Point | Kind | Arguments or context |
| --- | --- | --- |
| `event.emit` | filter, async | the `EventEnvelope`, before it is stored. Raise `PluginVeto` to drop it |
| `event.dispatch` | around, async | `(event)` -> the stored event |
| `event.dispatched` | event, async | `event` |

`await runtime.emit("my-plugin.thing", session_id=..., any=...)` emits a type of
your own; it is stored, and clients subscribed to `my-plugin.*` get it. An
observer that emits must ignore its own events.

```python
def activate(api):
    @api.filter("event.emit")
    def redact(event, **_):
        if event.event_type == "tool.execution.output":
            event.payload = {**event.payload, "output": "[hidden]"}
            return event
```

### Broker

| Point | Kind | Arguments or context |
| --- | --- | --- |
| `broker.publish` | around, async | the keywords of `Broker.publish` |
| `broker.select_consumer` | around | `(queue_name)` -> `Consumer` or `None` to leave messages waiting |
| `broker.deliver` | around, async | `(message, consumer, connection, queue)` -> `bool`; `False` requeues, counting a retry |
| `broker.settle` | around, async | `("ack" \| "nack" \| "reject", delivery_id, **options)` |
| `broker.exhausted` | filter | `bool`: dead-letter instead of retrying; `message` |
| `broker.dlq_name` | filter | `str`; `queue` |
| `broker.queue.create` | around, async | `(name, *, durable, capacity, visibility_timeout, max_retries)` |
| `broker.fanout` | around | `(topic, message_id, payload, sender)` -> number of receivers |

A `broker.deliver` handler that returns `True` without calling on has taken the
message itself. A durable message stays in the database until it is deleted
(`runtime.broker.repo.delete_message`), and comes back when the daemon restarts.

```python
def activate(api):
    @api.around("broker.publish")
    async def tag(call_next, **message):
        message["payload"] = {**message["payload"], "host": "build-7"}
        return await call_next(**message)
```

### Processes

| Point | Kind | Arguments or context |
| --- | --- | --- |
| `process.exec` | around, async | every child, shell commands included: `(argv, *, cwd, env, new_session, backend)` |
| `process.spawn` | around, async | a supervised process: `(spec, *, parent_instance_id)` -> `ProcessInstance` |
| `process.spec` | filter, async | `ProcessSpec`; `parent_instance_id` (set for a restart) |
| `process.environment` | filter, async | the full environment; `spec`, `instance` |
| `process.child_environment` | filter | what every child's environment gains |
| `process.output` | filter | one captured line; `instance`, `stream`. `PluginVeto` discards it |
| `process.restart` | filter | seconds until the restart, `NONE` for never; `instance`, `kind`, `attempt` |
| `process.terminate` | around, async | `(instance_id, *, grace, explicit)` |
| `process.backend` | filter | name of the default backend |
| `sandbox.prepare` | around | `(spec, *, checkout)` -> `bool` |
| `sandbox.command`, `sandbox.mounts`, `sandbox.host_environment` | filter | the launch of a sandboxed child |

```python
def activate(api):
    @api.around("process.exec")
    async def confined(call_next, argv, **options):
        return await call_next(["firejail", "--quiet", "--", *argv], **options)
```

### Task scheduler

| Point | Kind | Arguments or context |
| --- | --- | --- |
| `scheduler.tasks` | filter, async | the ready tasks, in assignment order |
| `scheduler.pick` | around | `(idle_agents, task)` -> agent, or `None` to leave it waiting |
