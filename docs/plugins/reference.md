# Every seam, by name

<!-- Generated. Do not edit: change the code, then run
agt --no-plugins plugins points --markdown > docs/plugins/reference.md
-->

What a plugin can change by name: tables (`api.registry`), points (`api.on`,
`api.filter`, `api.around`) and components (`api.wrap_component`,
`api.replace_component`). [plugins.md](../plugins.md) explains the three, and the
pages it lists have the examples. Anything without a name here can still be
changed with `api.patch`.

This page is written from the code. `agt plugins points` prints the same for the
agt you have, with what your plugins changed and the tables that are too long for
this page.

- [`agt.agents`](#agtagents)
- [`agt.auth`](#agtauth)
- [`agt.broker`](#agtbroker)
- [`agt.cli`](#agtcli)
- [`agt.completions`](#agtcompletions)
- [`agt.config`](#agtconfig)
- [`agt.events`](#agtevents)
- [`agt.goals`](#agtgoals)
- [`agt.headless`](#agtheadless)
- [`agt.hooks`](#agthooks)
- [`agt.instructions`](#agtinstructions)
- [`agt.ipc`](#agtipc)
- [`agt.monitors`](#agtmonitors)
- [`agt.permissions`](#agtpermissions)
- [`agt.persistence`](#agtpersistence)
- [`agt.plugins`](#agtplugins)
- [`agt.processes`](#agtprocesses)
- [`agt.providers`](#agtproviders)
- [`agt.runtime`](#agtruntime)
- [`agt.schedules`](#agtschedules)
- [`agt.seams`](#agtseams)
- [`agt.sessions`](#agtsessions)
- [`agt.skills`](#agtskills)
- [`agt.tasks`](#agttasks)
- [`agt.tui`](#agttui)
- [`agt.tui.components`](#agttuicomponents)
- [`agt.tui.pages`](#agttuipages)
- [`agt.turns`](#agtturns)
- [`agt.utils`](#agtutils)
- [`agt.workspaces`](#agtworkspaces)

## `agt.agents`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `agent.active_statuses` | Statuses in which an agent counts as alive (the values are unused). | `blocked`, `created`, `idle`, `running`, `starting`, `waiting` | `agt.agents.models` |
| `agent.status_events` | Agent status -> the event emitted on entering it (agent.updated for the others). | `completed`, `failed`, `interrupted`, `starting`, `terminated` | `agt.agents.manager` |
| `agent.transitions` | Agent status -> the statuses it may move to. A new key is a new status. | `blocked`, `completed`, `created`, `failed`, `idle`, `interrupted`, `running`, `starting`, `terminated`, `waiting` | `agt.agents.models` |
| `agents.definitions` | Name -> Definition (or its Markdown text): subagents a plugin provides. | none of agt's own | `agt.agents.definitions` |
| `agents.fields` | Frontmatter fields a definition may use without a diagnostic; every field is kept in Definition.raw. The value is "list" or "boolean" for a field that is read as one, here and in skills. | `autoCompactWindow`, `background`, `color`, `description`, `disallowedTools`, `effort`, `hooks`, `initialPrompt`, `isolation`, `maxTurns`, `mcpServers`, `memory`, `model`, `name`, `omitClaudeMd`, `permissionMode`, `skills`, `tools` | `agt.agents.definitions` |
| `agents.sources` | Name -> function(workspace) returning Definitions, asked whenever definitions are read. | none of agt's own | `agt.agents.definitions` |
| `agents.tool_aliases` | A name a definition may use for a tool -> the tool's name in agt. | `Agent` | `agt.agents.tool_limits` |
| `agents.tools_denied_with` | Tool -> tools that do the same by another way, and go with it when a definition takes it away. | `Bash` | `agt.agents.tool_limits` |
| `agents.types` | Subagent types the Task tool takes without a definition, in any case; the child has its parent's tools. | `Explore`, `Plan`, `general-purpose` | `agt.agents.delegation` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `agent.check_capacity` | around | Allow one more agent: (orchestrator, parent_id), or raise LimitExceededError. | `agt.agents.orchestrator` |
| `agent.check_depth` | around | Allow a child of an agent: (hierarchy, parent_id) -> its depth, or raise LimitExceededError. | `agt.agents.hierarchy` |
| `agent.completed` | around | An agent reported its result: (orchestrator, agent_id, result) -> row. | `agt.agents.orchestrator` |
| `agent.context` | filter | What a registering agent is told about itself (context: agent). | `agt.agents.orchestrator` |
| `agent.create` | around | Create the agent row: (manager, session_id=, name=, role=, parent_id=, model=, ...) -> row. | `agt.agents.manager` |
| `agent.delegate` | around | Run a prompt in a child session: (service, parent_agent_id=, session_id=, prompt=, subagent_type=, ...) -> result. | `agt.agents.delegation` |
| `agent.directory` | around | What ListAgents shows a model: (messenger, session_id, me=) -> rows. | `agt.agents.messaging` |
| `agent.failed` | around | An agent reported failure: (orchestrator, agent_id, reason) -> row. | `agt.agents.orchestrator` |
| `agent.interrupt` | around | (orchestrator, agent_id) -> row. | `agt.agents.orchestrator` |
| `agent.message` | around | SendMessage from one agent to another: (messenger, sender_agent_id=, session_id=, target=, content=, ...). | `agt.agents.messaging` |
| `agent.process` | filter | The ProcessSpec an agent is about to be started with (context: agent). Its env holds the API key: never log it. | `agt.agents.orchestrator` |
| `agent.progress` | around | An agent reported progress: (manager, agent_id, message, progress=). | `agt.agents.manager` |
| `agent.recover` | around | Restart the agents a stopped daemon left behind: (orchestrator) -> ids. | `agt.agents.orchestrator` |
| `agent.render_tree` | around | Draw the agent tree as text: (hierarchy, agents) -> str. | `agt.agents.hierarchy` |
| `agent.report` | around | The text a finished subagent hands back: (service, session_id, turn_id) -> str. | `agt.agents.delegation` |
| `agent.resolve_handle` | around | Turn what a sender typed into one agent: (handle, agents) -> agent row. | `agt.agents.messaging` |
| `agent.resume` | around | (orchestrator, agent_id) -> row. | `agt.agents.orchestrator` |
| `agent.sdk.complete` | around | An agent process reports its result: (client, result). | `agt.agents.sdk.client` |
| `agent.sdk.message` | around | An agent process handles one inbox message: (client, kind, payload, handler). | `agt.agents.sdk.client` |
| `agent.sdk.start` | around | An agent process registers: (client) -> AgentContext. | `agt.agents.sdk.client` |
| `agent.sdk.tool` | around | An agent process calls a runtime tool: (client, tool, args, timeout) -> result. | `agt.agents.sdk.client` |
| `agent.send` | around | Put a message in an agent inbox: (orchestrator, target_id, content, sender_agent_id=, kind=). | `agt.agents.orchestrator` |
| `agent.spawn` | around | Start a child agent: (orchestrator, parent_id, name, role=, model=, definition=) -> agent row. | `agt.agents.orchestrator` |
| `agent.spawn_root` | around | Start the main agent of a session: (orchestrator, session_row, model=, run_as=) -> agent row. | `agt.agents.orchestrator` |
| `agent.terminate` | around | (orchestrator, agent_id) -> row. | `agt.agents.orchestrator` |
| `agent.tool_allowed` | filter | May this agent use this tool (context: agent, tool)? tool is the model's name for it. | `agt.agents.tool_limits` |
| `agent.transition` | around | Change an agent status: (manager, agent_id, new_status, reason=, validate_current=) -> row. | `agt.agents.manager` |
| `agents.directories` | filter | Where definition files are read: ((directory, source), ...), first wins (context: workspace). | `agt.agents.definitions` |
| `agents.loaded` | filter | The DefinitionSet for a workspace, files and plugins together (context: workspace). | `agt.agents.definitions` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `agent.sdk.client` | `RuntimeClient` | `agt.agents.sdk.client` |

## `agt.auth`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `auth.chatgpt` | The ChatGPT sign-in's endpoints, client id, scope, and how early (seconds) a token is refreshed. | `client_id`, `device_token_url`, `redirect_uri`, `refresh_skew`, `scope`, `token_url`, `user_code_url`, `verify_url`, `verify_url_alternate` | `agt.auth.device` |
| `auth.logins` | Name -> LoginFlow: the accounts `agt login <name>` can sign in to. | `chatgpt` | `agt.auth.flows` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `auth.http.send` | around | One sign-in request: (url, body, content_type, timeout=, headers=) -> (status, parsed body). Both sides carry credentials: never log them. | `agt.auth.http` |
| `auth.login` | around | The whole ChatGPT sign-in: (**collaborators, out=) -> ChatGPTSession. Runs in a thread in the TUI. | `agt.auth.login` |
| `auth.logout` | around | The ChatGPT sign-out: (out=) -> whether a session was removed. | `agt.auth.login` |
| `auth.refresh` | around | Renew a sign-in: (session, send=, url=, timeout=, now=) -> RefreshOutcome. Runs in a thread. | `agt.auth.refresh` |
| `auth.session.clear` | around | Forget the sign-in: (path) -> whether there was one. | `agt.auth.credentials` |
| `auth.session.load` | around | Read the stored sign-in: (path) -> ChatGPTSession or None. Keep it anywhere. | `agt.auth.credentials` |
| `auth.session.store` | around | Save the sign-in: (session, path) -> where it went. The session holds tokens. | `agt.auth.credentials` |

## `agt.broker`

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `broker.deliver` | around | A message is handed to a consumer: (message, consumer, connection, queue) -> bool; False requeues it. | `agt.broker.broker` |
| `broker.dlq_name` | filter | The dead-letter queue of a queue (context: queue). | `agt.broker.queues` |
| `broker.exhausted` | filter | Is a message out of retries, so it is dead-lettered (context: message). | `agt.broker.broker` |
| `broker.fanout` | around | A topic message goes to its subscribers: (topic, message_id, payload, sender). | `agt.broker.broker` |
| `broker.publish` | around | A message is published: the keywords of Broker.publish. | `agt.broker.broker` |
| `broker.queue.create` | around | A queue is created: (name, **options) -> Queue. | `agt.broker.queues` |
| `broker.select_consumer` | around | Which consumer gets the next message: (queue_name) -> Consumer \| None. | `agt.broker.broker` |
| `broker.settle` | around | A delivery is settled: ('ack' \| 'nack' \| 'reject', delivery_id, **options). | `agt.broker.broker` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `broker.acks` | `AckManager` | `agt.broker.broker` |
| `broker.consumers` | `ConsumerRegistry` | `agt.broker.broker` |
| `broker.dead_letter` | `DeadLetterHandler` | `agt.broker.broker` |
| `broker.producer` | `Producer` | `agt.broker.broker` |
| `broker.queues` | `QueueManager` | `agt.broker.broker` |
| `broker.router` | `Router` | `agt.broker.broker` |

## `agt.cli`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `cli.commands` | Subcommand path -> Command. Help and shell completion follow it. | many | `agt.cli` |
| `cli.exit_codes` | Outcome -> exit code. Also looked up: an error code (WORKSPACE_TRUST_REQUIRED) and how a headless turn ended (failed, cancelled); without an entry those are 'error'. | `error`, `interrupted`, `success`, `usage` | `agt.cli` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `cli.command` | around | One command, the default one and -p included: call_next(args) -> exit code. | `agt.cli` |
| `cli.json` | around | Print a JSON answer: (data). | `agt.cli` |
| `cli.launch_tui` | around | Run the TUI: (socket_path, config, motion=, ...) -> exit code. | `agt.cli` |
| `cli.parser` | filter | The finished argparse parser: add options, change defaults. | `agt.cli` |
| `cli.run` | around | One whole `agt` invocation: call_next(argv) -> exit code. | `agt.cli` |
| `cli.spawn_daemon` | around | Start a daemon in the background: (config_path) -> Popen or None. | `agt.cli` |
| `cli.table` | around | Print a table: (rows, columns, name=, records=). name is the command; records are the full rows behind it. | `agt.cli` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `cli.client` | `RuntimeClient` | `agt.cli` |

## `agt.completions`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `cli.shells` | Shell -> function(parser, program) -> completion script. | `bash`, `fish`, `zsh` | `agt.completions` |

## `agt.config`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `config.sections` | Typed settings: config.toml table -> pydantic model. Read yours with ``config.section(name)``. | `agents`, `broker`, `model`, `notifications`, `permissions`, `plugins`, `runtime`, `ui`, `workspaces` | `agt.config.models` |
| `model.url_schemes` | Schemes [model] base_url may use (the values are unused). A provider with its own address form adds one. | `fake`, `http`, `https` | `agt.config.models` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `config.default_toml` | filter | The sample config.toml that ``agt config`` prints. | `agt.config.defaults` |
| `config.loaded` | filter | The validated configuration (context: path). | `agt.config.loader` |
| `config.path` | filter | Where agt keeps something (context: name: config_file \| data_dir \| runtime_dir). | `agt.config.paths` |
| `config.raw` | filter | The parsed config.toml before validation, {} without a file (context: path). | `agt.config.loader` |
| `config.write` | around | One setting is written to the file: (table, name, value, path) -> Path. | `agt.config.writer` |

## `agt.events`

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `event.dispatch` | around | An event is stored and fanned out: (event) -> event. | `agt.events.dispatcher` |
| `event.dispatched` | event | An event was stored and fanned out (context: event). | `agt.events.dispatcher` |
| `event.emit` | filter | An event before it is stored: change it, or raise PluginVeto to drop it. | `agt.events.dispatcher` |

## `agt.goals`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `goal.state_events` | Goal state -> the event emitted on entering it. A new key is a new state. | `active`, `blocked`, `met`, `paused` | `agt.goals.service` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `goal.clear` | around | (service, session_id) -> whether there was one. | `agt.goals.service` |
| `goal.evaluate` | around | Judge the goal after a turn and queue the next one: (service, session_id, engine=) -> outcome. | `agt.goals.service` |
| `goal.judge` | around | The verdict itself: (service, session_id, goal, engine) -> {met, reason, next}. A test run can replace the model. | `agt.goals.service` |
| `goal.set` | around | (service, session_id, condition, replace=) -> row. | `agt.goals.service` |
| `goal.transcript` | filter | The transcript text the goal evaluator judges from (context: session_id, items). | `agt.goals.service` |
| `goal.transition` | around | (service, session_id, state, verdict=, reason=) -> row. | `agt.goals.service` |

## `agt.headless`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `headless.formats` | --output-format -> Writer class (or factory(stream, session_id)). | `json`, `stream-json`, `text` | `agt.headless` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `headless.result` | filter | The result object before it is written (context: session_id, items). | `agt.headless` |
| `headless.run` | around | One headless run: (client, prompt, session_id=, output_format=, ...) -> result dict. | `agt.headless` |

## `agt.hooks`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `hooks` | Hooks that plugins add: any name -> Hook. They run after the configured ones. | none of agt's own | `agt.hooks` |
| `hooks.events` | Hook event -> when it fires. | `Notification`, `PostCompact`, `PostToolUse`, `PreCompact`, `PreToolUse`, `SessionEnd`, `SessionStart`, `Stop`, `SubagentStop`, `UserPromptSubmit` | `agt.hooks` |
| `hooks.limits` | Sizes and the default timeout of hooks. | `context_chars`, `error_chars`, `timeout` | `agt.hooks` |
| `hooks.mode_names` | Permission mode -> the word a hook payload calls it. Any other is default. | `acceptEdits`, `auto`, `bypassPermissions`, `dontAsk`, `plan` | `agt.hooks` |
| `hooks.types` | How a hook of each type runs: type -> async (hook, data, *, workspace) -> HookOutcome. | `command`, `python` | `agt.hooks` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `hooks.load` | around | (workspace, section) -> HookRegistry: the hooks in effect. | `agt.hooks` |
| `hooks.match` | around | (hook, subject) -> bool: does a hook run for this tool? | `agt.hooks` |
| `hooks.payload` | filter | What a hook receives (context: event). | `agt.hooks` |
| `hooks.run` | around | (registry, event, data, *, workspace, subject) -> outcomes: run every hook of an event. | `agt.hooks` |

## `agt.instructions`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `instructions.sources` | Name -> function(workspace) returning InstructionFiles, or one text. Read for every prompt, after the files. | none of agt's own | `agt.instructions` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `instructions.files` | filter | The InstructionFiles a prompt will include, in order (context: workspace). | `agt.instructions` |
| `instructions.memory` | filter | The MemoryFiles a prompt will include (context: workspace, agent). | `agt.instructions` |
| `instructions.names` | filter | The file names looked for, a dict of tuples: project, local, rules, user, memory (context: workspace). | `agt.instructions` |
| `instructions.sections` | filter | The system prompt as an ordered dict of name -> text: base, agent, instructions, memory, skills (context: session_id, agent, workspace, runtime). Add, reorder, change or drop sections. | `agt.instructions` |
| `instructions.write_memory` | around | Save a note: (loader, workspace, text, kind=) -> MemoryFile. | `agt.instructions` |

## `agt.ipc`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `ipc.client_kinds` | Client kinds the hello handshake accepts (the keys). | `agent`, `cli`, `tui` | `agt.ipc.authentication` |
| `ipc.limits` | Seconds: anonymous_grace (a client that never says hello), connect_timeout, request_timeout (client default). | none of agt's own | `agt.ipc.server` |
| `ipc.transports` | IPC transports, by the name ``[runtime] transport`` uses: kind -> agt.ipc.transport.Transport. | `tcp`, `unix` | `agt.ipc.transport` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `ipc.authenticate` | around | A client says hello: (connection, payload) -> welcome; raise to refuse. | `agt.ipc.authentication` |
| `ipc.client.connect` | around | A client connects and says hello: (client, **hello) -> welcome. | `agt.ipc.client` |
| `ipc.client.push` | filter | A frame the daemon pushed; PluginVeto drops it (context: client). | `agt.ipc.client` |
| `ipc.client.request` | around | A client asks the daemon: (client, request_type, payload, timeout) -> dict. | `agt.ipc.client` |
| `ipc.endpoint` | filter | Where the daemon listens and its clients connect (context: section, ``[runtime]``). | `agt.ipc.transport` |
| `ipc.request` | around | Any frame a client sends, ping and hello included: (connection, frame) -> payload; raise to refuse. | `agt.ipc.server` |
| `ipc.socket_directory` | around | The socket's directory is vetted: (requested) -> SocketDirectory. | `agt.ipc.sockets` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `ipc.connection` | `Connection` | `agt.ipc.client`, `agt.ipc.server` |

## `agt.monitors`

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `monitor.deliver` | around | Wake the session with new lines: (manager, monitor_id, lines). Skip it to spend no turn. | `agt.monitors.manager` |
| `monitor.spawn` | around | Start the watched command: (manager, process_id, command, session_id, agent_id) -> process id. | `agt.monitors.manager` |
| `monitor.start` | around | (manager, session_id=, agent_id=, description=, command=, process_id=, ...) -> row. | `agt.monitors.manager` |
| `monitor.stop` | around | (manager, monitor_id, reason=) -> row. | `agt.monitors.manager` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `monitor.filter` | `LineFilter` | `agt.monitors.filter` |

## `agt.permissions`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `permissions.categories` | Permission category -> allow, deny or ask. A plugin's entry is above the user's config file. | `agent_spawn`, `external`, `file_delete`, `file_write`, `git`, `network`, `shell`, `workspace_modify` | `agt.permissions.models` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `permission.decide` | around | (request) -> 'allow', 'deny' or 'ask'; request has agent_id, session_id, category, operation, args, reason. | `agt.permissions.manager` |
| `permission.request` | around | (manager, **request) -> decision record: judge, and ask the user if needed. | `agt.permissions.manager` |
| `permission.respond` | around | (manager, request_id, approve, *, note, by) -> row: the user's answer. | `agt.permissions.manager` |

## `agt.persistence`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `db.migrations` | Plugin-owned schema: plugin name -> [(version, SQL script or list of statements), …], in order. | none of agt's own | `agt.persistence.plugin_data` |
| `db.pragmas` | SQLite pragmas set on a new connection, in order: name -> value. | `busy_timeout`, `foreign_keys`, `journal_mode`, `synchronous` | `agt.persistence.database` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `db.connected` | event | A connection was opened, before any query: load extensions, add functions (context: database, connection). | `agt.persistence.database` |
| `db.migrate` | around | The database is opened, checked and migrated: (database) -> versions applied. | `agt.persistence.migrations.manager` |
| `db.read` | around | Rows are read: (sql, params, one: bool) -> list of dicts. | `agt.persistence.database` |
| `db.write` | around | Statements are written in one transaction: ([(sql, params), …]). | `agt.persistence.database` |

## `agt.plugins`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `components` | Factories agt constructs its own parts with. | the components of all areas | `agt.plugins.components` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `component.built` | filter | A component was just constructed (context: name). Return a stand-in to swap it. | `agt.plugins.components` |
| `plugins.changed` | event | The set of active plugins changed (load, unload, reload). | `agt.plugins.host` |

## `agt.processes`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `processes.backends` | Ways to start a child process: name -> ProcessBackend. | `asyncio`, `thread`, `wasmer` | `agt.processes.backend` |
| `processes.kinds` | Process kinds: name -> whether it registers over IPC and then heartbeats. | `agent`, `background_shell`, `monitor` | `agt.processes.models` |
| `processes.limits` | Seconds between liveness checks (at most) and to stop a silent process, to read what is left of an exited one's output; output_lines kept per process. | `liveness_interval`, `output_drain`, `stuck_grace` | `agt.processes.supervisor` |
| `sandbox.guest_env` | Environment variables that cross into a sandbox (the keys; a false value withholds one). | `AGT_AGENT_ID`, `AGT_CONFIG`, `AGT_HOME`, `AGT_IPC_ADDRESS`, `AGT_IPC_TOKEN_PATH`, `AGT_IPC_TRANSPORT`, `AGT_MODEL`, `AGT_MODEL_API_KEY`, `AGT_MODEL_BASE_URL`, `AGT_NO_PLUGINS`, `AGT_PROCESS_INSTANCE_ID`, `AGT_SOCKET_PATH`, `HOME`, `PYTHONDONTWRITEBYTECODE`, `PYTHONPATH`, `PYTHONUNBUFFERED`, `XDG_CONFIG_HOME`, `XDG_DATA_HOME` | `agt.processes.sandbox` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `process.backend` | filter | The name of the daemon's default process backend. | `agt.processes.backend` |
| `process.child_environment` | filter | What every child's environment gains. | `agt.processes.backend` |
| `process.environment` | filter | The full environment of a supervised process (context: spec, instance). | `agt.processes.supervisor` |
| `process.exec` | around | Any child process is started, a shell command's included: (argv, *, cwd, env, new_session, backend). | `agt.processes.backend` |
| `process.output` | filter | One captured output line; PluginVeto discards it (context: instance, stream). | `agt.processes.supervisor` |
| `process.restart` | filter | Seconds until an exited process restarts; NONE for never (context: instance, kind, attempt). | `agt.processes.supervisor` |
| `process.spawn` | around | A supervised process is spawned: (spec, *, parent_instance_id) -> ProcessInstance. | `agt.processes.supervisor` |
| `process.spec` | filter | The ProcessSpec about to be spawned (context: parent_instance_id). | `agt.processes.supervisor` |
| `process.terminate` | around | A process is stopped: (instance_id, *, grace, explicit). | `agt.processes.supervisor` |
| `sandbox.command` | filter | The command line that runs a child in a sandbox (context: argv, env). | `agt.processes.sandbox` |
| `sandbox.host_environment` | filter | The environment of the sandbox launcher itself. | `agt.processes.sandbox` |
| `sandbox.mounts` | filter | The (host, guest) volumes of a sandboxed child (context: env). | `agt.processes.sandbox` |
| `sandbox.prepare` | around | A process spec is rewritten to run in a sandbox: (spec, *, checkout) -> bool. | `agt.processes.sandbox` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `processes.restart_calculator` | `RestartCalculator` | `agt.processes.supervisor` |

## `agt.providers`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `models` | Model name -> facts: any ModelConfig field (context_window, input_price, protocol, base_url, ...) plus provider (a label). | none of agt's own | `agt.providers.models` |
| `models.chatgpt` | ChatGPT model names offered when the plan's own catalogue cannot be read (the values are unused). | `gpt-5.6-luna`, `gpt-6-luna`, `gpt-6-sol`, `gpt-6.1-sol`, `gpt-6.2-sol` | `agt.providers.codex_models` |
| `provider.openai.finish_reasons` | A chat-completions finish_reason -> agt's stop reason. | `content_filter`, `function_call`, `length`, `stop`, `tool_calls` | `agt.providers.openai` |
| `providers` | [model] protocol -> factory(ModelConfig) returning a Provider. | `anthropic`, `chatgpt`, `fake`, `openai` | `agt.providers.registry` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `http.open` | around | Open any outbound connection, sign-in included: (urllib Request, timeout) -> response. Proxies and TLS go here. May run in a thread. | `agt.providers.http` |
| `model.config` | filter | The ModelConfig one model request will use, after the models table was applied. | `agt.providers.models` |
| `model.prices` | filter | The prices (a dict, USD per million tokens) one model's usage is costed at (context: model). | `agt.providers.models` |
| `models.default` | filter | The model a ChatGPT request will name (context: configured, available). | `agt.providers.codex_models` |
| `models.discovered` | filter | The names a ChatGPT plan offers, or None when they could not be read (context: base_url). | `agt.providers.codex_models` |
| `provider.api_key` | filter | The API key for one model request (context: config). Awaited, so it may come from a keyring or a token service. | `agt.providers.base` |
| `provider.build` | around | Build the provider for one model request: (config) -> Provider. | `agt.providers.registry` |
| `provider.error` | filter | A ProviderError about to be raised (context: status, body). Its retryable flag decides whether the turn retries. | `agt.providers.http` |
| `provider.http.request` | filter | The HttpRequest about to go to a model endpoint: url, headers, payload, timeout. | `agt.providers.http` |
| `provider.http.send` | around | One plain request to a model endpoint: (HttpRequest) -> parsed JSON. May run in a thread. | `agt.providers.http` |
| `provider.http.stream` | around | One streamed model request: (HttpRequest) -> async iterator of response lines. Retry, replay or rewrite here. | `agt.providers.http` |
| `provider.stream` | around | One model call on any provider: (request, provider=, config=) -> async iterator of StreamEvent. | `agt.providers.registry` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `auth.credential_source` | `StoredCredentialSource` | `agt.providers.registry` |

## `agt.runtime`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `config.deferred_sections` | Config sections a reload applies to what is started afterwards (the keys). | `agents`, `broker`, `workspaces` | `agt.runtime.reload` |
| `config.live_sections` | Config sections a reload applies at once (the keys). | `model`, `notifications`, `ui` | `agt.runtime.reload` |
| `config.writable_tables` | Config tables ``config.set`` may write (the keys). | `model`, `notifications`, `ui` | `agt.runtime.reload` |
| `ipc.agent_access` | IPC method -> may an agent's connection call it? Only True lets it; a method that is not here is refused. | many | `agt.runtime.authorization` |
| `ipc.authorization` | Who may call an IPC method: method or pattern -> rule(api, conn, frame), which raises to refuse. | `*`, `agent.complete`, `agent.fail`, `agent.get`, `agent.heartbeat`, `agent.list`, `agent.message`, `agent.progress`, `agent.spawn`, `broker.ack`, `broker.create_queue`, `broker.nack`, `broker.publish`, `broker.reject`, `broker.subscribe_queue`, `broker.unsubscribe_queue`, `broker.unsubscribe_topic`, `events.history`, `instructions.external.decide`, `plugins.reload`, `session.peers`, `session.plan.decide`, `task.complete`, `task.fail`, `task.get`, `task.list`, `task.progress`, `tool.execute` | `agt.runtime.authorization` |
| `ipc.methods` | IPC methods: request type -> ``async def handler(api, conn, frame) -> dict`` (``api.runtime``). | many | `agt.runtime.api` |
| `runtime.limits` | Seconds the runtime waits: task scheduler sweep, tool default timeout, service cancellation. | `scheduler_interval`, `service_grace`, `tool_timeout` | `agt.runtime.lifecycle` |
| `runtime.services` | Background services of the daemon: name -> ``async def service(runtime)``. | none of agt's own | `agt.runtime.services` |
| `runtime.tools` | The tools an agent process runs through the daemon: name -> RuntimeTool. | `delete_file`, `exec`, `list_files`, `network_fetch`, `read_file`, `write_file` | `agt.runtime.tools` |
| `runtime.tools.limits` | Sizes and timeouts of the agent-process tools, read on every call. | `list_entries`, `output_chars`, `stderr_chars`, `stdout_chars`, `timeout_max` | `agt.runtime.tools` |
| `usage.input_roles` | Conversation roles counted as model input (the keys). | `agent`, `user` | `agt.runtime.usage` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `config.reload` | around | The configuration file is read again: (runtime) -> report. | `agt.runtime.reload` |
| `config.set` | around | One setting is written and applied: (runtime, key, value) -> dict. | `agt.runtime.reload` |
| `daemon.pid_file` | filter | Where the pid is written (context: socket_path). | `agt.runtime.daemon` |
| `daemon.run` | around | The daemon runs, start to exit code: (config_path, *, monitor_enabled). | `agt.runtime.daemon` |
| `ipc.capabilities` | filter | What the daemon says it supports (context: runtime, connection). | `agt.runtime.api` |
| `ipc.disconnected` | event | A client went away (context: runtime, connection). | `agt.runtime.api` |
| `ipc.event` | filter | An event frame for one client; PluginVeto keeps it from that client (context: event, connection). | `agt.runtime.lifecycle` |
| `runtime.assembled` | event | Every subsystem exists, none has started (context: runtime). | `agt.runtime.lifecycle` |
| `runtime.ready` | event | The runtime serves clients (context: runtime). | `agt.runtime.lifecycle` |
| `runtime.schedule_tick` | around | One minute's scheduled prompts are fired: (). | `agt.runtime.lifecycle` |
| `runtime.service` | around | One service runs, start to end: (service, runtime, name). | `agt.runtime.services` |
| `runtime.shutdown` | around | The daemon stops every subsystem: (runtime, grace). | `agt.runtime.lifecycle` |
| `runtime.start` | around | The daemon assembles and starts every subsystem: (runtime). | `agt.runtime.lifecycle` |
| `runtime.status` | filter | The answer to ``runtime.status`` (context: runtime). | `agt.runtime.lifecycle` |
| `runtime.stopping` | event | Shutdown begins; everything still works (context: runtime). | `agt.runtime.lifecycle` |
| `runtime.tool.args` | filter | The arguments of an agent process's tool call, before the permission gate (context: tool, agent). | `agt.runtime.tools` |
| `runtime.tool.execute` | around | (tool, args, sandbox_root) -> dict: run one authorised call. | `agt.runtime.tools` |
| `runtime.tool.result` | filter | The result dict of an agent process's call (context: tool, args). | `agt.runtime.tools` |
| `runtime.validate_tool_path` | around | Is a tool's path inside its sandbox: (sandbox_root, candidate). | `agt.runtime.lifecycle` |
| `usage.estimate_tokens` | around | Tokens for some text: (characters) -> int. | `agt.runtime.usage` |
| `usage.report` | filter | A usage report before it is sent (context: runtime, scope: session \| runtime \| usage \| stats, session_id). | `agt.runtime.usage`, `agt.turns.usage` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `ipc.auth` | `AuthManager` | `agt.runtime.api` |
| `ipc.clients` | `ClientRegistry` | `agt.runtime.api` |
| `runtime` | `Runtime` | `agt.runtime.daemon` |
| `runtime.agents` | `AgentManager` | `agt.runtime.lifecycle` |
| `runtime.agents_repo` | `AgentRepository` | `agt.runtime.lifecycle` |
| `runtime.api` | `ApiRouter` | `agt.runtime.lifecycle` |
| `runtime.autocompact` | `AutocompactService` | `agt.runtime.lifecycle` |
| `runtime.broker` | `Broker` | `agt.runtime.lifecycle` |
| `runtime.broker_repo` | `BrokerRepository` | `agt.runtime.lifecycle` |
| `runtime.bus` | `EventBus` | `agt.runtime.lifecycle` |
| `runtime.checkpoints` | `CheckpointService` | `agt.runtime.lifecycle` |
| `runtime.conversations` | `ConversationRepository` | `agt.runtime.lifecycle` |
| `runtime.db` | `Database` | `agt.runtime.lifecycle` |
| `runtime.delegation` | `DelegationService` | `agt.runtime.lifecycle` |
| `runtime.dispatcher` | `EventDispatcher` | `agt.runtime.lifecycle` |
| `runtime.events_repo` | `EventRepository` | `agt.runtime.lifecycle` |
| `runtime.events_store` | `EventStore` | `agt.runtime.lifecycle` |
| `runtime.goals` | `GoalService` | `agt.runtime.lifecycle` |
| `runtime.grants` | `GrantService` | `agt.runtime.lifecycle` |
| `runtime.hierarchy` | `Hierarchy` | `agt.runtime.lifecycle` |
| `runtime.instructions` | `InstructionLoader` | `agt.runtime.lifecycle` |
| `runtime.ipc` | `IPCServer` | `agt.runtime.lifecycle` |
| `runtime.items` | `ItemStore` | `agt.runtime.lifecycle` |
| `runtime.migrator` | `Migrator` | `agt.runtime.lifecycle` |
| `runtime.models` | `ModelService` | `agt.runtime.lifecycle` |
| `runtime.modes` | `ModeService` | `agt.runtime.lifecycle` |
| `runtime.monitors` | `MonitorManager` | `agt.runtime.lifecycle` |
| `runtime.orchestrator` | `AgentOrchestrator` | `agt.runtime.lifecycle` |
| `runtime.permissions` | `PermissionManager` | `agt.runtime.lifecycle` |
| `runtime.permissions_repo` | `PermissionRepository` | `agt.runtime.lifecycle` |
| `runtime.plugin_store` | `PluginStore` | `agt.runtime.lifecycle` |
| `runtime.processes_repo` | `ProcessRepository` | `agt.runtime.lifecycle` |
| `runtime.questions` | `QuestionService` | `agt.runtime.lifecycle` |
| `runtime.scheduler` | `TaskScheduler` | `agt.runtime.lifecycle` |
| `runtime.schedules` | `ScheduleService` | `agt.runtime.lifecycle` |
| `runtime.services` | `ServiceRunner` | `agt.runtime.lifecycle` |
| `runtime.session_overview` | `SessionOverview` | `agt.runtime.api` |
| `runtime.sessions` | `SessionManager` | `agt.runtime.lifecycle` |
| `runtime.sessions_repo` | `SessionRepository` | `agt.runtime.lifecycle` |
| `runtime.skills` | `SkillRegistry` | `agt.runtime.lifecycle` |
| `runtime.supervisor` | `ProcessSupervisor` | `agt.runtime.lifecycle` |
| `runtime.tasks` | `TaskManager` | `agt.runtime.lifecycle` |
| `runtime.tasks_repo` | `TaskRepository` | `agt.runtime.lifecycle` |
| `runtime.todos` | `TodoService` | `agt.runtime.lifecycle` |
| `runtime.tools` | `ToolExecutor` | `agt.runtime.lifecycle` |
| `runtime.trust` | `TrustService` | `agt.runtime.lifecycle` |
| `runtime.turn_engine` | `TurnEngine` | `agt.runtime.lifecycle` |
| `runtime.turn_store` | `TurnStore` | `agt.runtime.lifecycle` |
| `runtime.workspaces` | `WorkspaceManager` | `agt.runtime.lifecycle` |
| `runtime.workspaces_repo` | `WorkspaceRepository` | `agt.runtime.lifecycle` |

## `agt.schedules`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `schedule.kinds` | Schedule kind -> ScheduleKind(first, following, describe). | `cron`, `interval`, `once` | `agt.schedules.service` |
| `schedule.units` | Interval unit as typed -> a timedelta argument (seconds, minutes, hours, days, weeks). | `d`, `day`, `days`, `h`, `hour`, `hours`, `m`, `min`, `mins`, `minute`, `minutes`, `s`, `sec`, `second`, `seconds`, `secs` | `agt.schedules.service` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `schedule.create` | around | (service, session_id, prompt, cron=, every=, at=, kind=, spec=, expires_at=) -> row. | `agt.schedules.service` |
| `schedule.delete` | around | (service, schedule_id, session_id=) -> whether it existed. | `agt.schedules.service` |
| `schedule.fire` | around | Run one due schedule: (service, row, now) -> whether it ran. | `agt.schedules.service` |

## `agt.seams`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `limits` | Name -> number: how much, how many, how long. Read at each use. | `agent.heartbeat_interval`, `agent.reap_grace`, `agents.name_chars`, `delegation.max_result_chars`, `delegation.timeout`, `goal.max_attempts`, `goal.max_condition_chars`, `goal.max_evaluation_failures`, `goal.retry_seconds`, `goal.transcript_chars`, `goal.transcript_item_chars`, `goal.verdict_tokens`, `instructions.import_depth`, `monitor.batch_seconds`, `monitor.max_lines`, `monitor.poll_seconds`, `recap.prompt_chars`, `reference.count`, `reference.dir_entries`, `reference.file_bytes`, `reference.total_bytes`, `session.branch_seconds`, `skills.name_chars`, `workspace.diff_bytes`, `workspace.git_listing_seconds`, `workspace.listing_depth`, `workspace.listing_entries`, `workspace.untracked_files` | `agt.seams` |
| `prompts` | Name -> text agt sends to a model or shows as its own words: a str.format template, or a function taking the same values. | `agent.child_failed`, `delegation.background`, `delegation.title`, `delegation.truncated`, `goal.blocked`, `goal.continue`, `goal.default_step`, `goal.evaluator`, `goal.met`, `goal.question`, `monitor.dropped`, `monitor.event`, `reference.header`, `session.fork_name`, `system.base` | `agt.seams` |

## `agt.sessions`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `model.efforts` | Effort level -> Effort(budget, description, label, aliases); offered in ascending budget. | `high`, `low`, `max`, `medium`, `xhigh` | `agt.sessions.model_service` |
| `permission.grant_scopes` | Scopes of a "don't ask again" rule -> whether it reaches past its own session. | `project`, `session`, `workspace` | `agt.sessions.parity` |
| `permission.mode_aliases` | Other spellings of a permission mode, in lower case -> its name. | ``, `accept-edits`, `accept_edits`, `acceptedits`, `bypass`, `bypasspermissions`, `dont_ask`, `dontask`, `manual`, `plan`, `yolo` | `agt.sessions.parity` |
| `permission.modes` | The permission modes a session can be in: name -> PermissionMode. | `acceptEdits`, `auto`, `bypassPermissions`, `default`, `dontAsk`, `plan` | `agt.sessions.parity` |
| `plan.placeholder_names` | Session names a plan's title replaces, in lower case; only the keys count. | ``, `idle`, `new session`, `session`, `untitled` | `agt.sessions.plans` |
| `session.transitions` | Session status -> the statuses it may move to. A new key is a new status. | `active`, `archived`, `completed`, `failed`, `suspended`, `terminated` | `agt.sessions.models` |
| `todo.statuses` | The states of a todo item; only the keys count. Any other becomes pending. | `completed`, `in_progress`, `pending` | `agt.sessions.parity` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `autocompact.parse` | around | (value) -> 'auto' or a token count: read what a client sent. | `agt.sessions.autocompact` |
| `autocompact.setting` | filter | The threshold every surface reads (context: service, value). | `agt.sessions.autocompact` |
| `autocompact.threshold` | around | (service, model) -> int: the token count 'auto' means. | `agt.sessions.autocompact` |
| `checkpoint.create` | around | (service, *, session_id, prompt, item_id, turn_id, files) -> row: snapshot files. | `agt.sessions.parity` |
| `checkpoint.place` | around | (workspace, path, *, resolved, existed) -> Path a rewind puts a file back to, or raise PathSafetyError to skip it. | `agt.sessions.parity` |
| `checkpoint.restore` | around | (service, checkpoint_id, *, files_only): put files back. | `agt.sessions.parity` |
| `models.catalogue` | filter | The models the daemon knows, as the picker and /model see them (a list of dicts). | `agt.sessions.model_service` |
| `models.resolve` | filter | The model and effort the next request uses, and their sources (context: session_id). Asked before every request. | `agt.sessions.model_service` |
| `models.set` | around | Change the model or effort: (session_id, model=, effort=, scope=, by=) -> what changed. | `agt.sessions.model_service` |
| `permission.grant` | around | (service, **grant) -> row: record a "don't ask again" rule. | `agt.sessions.parity` |
| `permission.grant_matches` | around | (service, *, session_id, kind, subject) -> grant or None: is this call already allowed? | `agt.sessions.parity` |
| `permission.mode.set` | around | (service, session_id, mode, *, by) -> name: change a session's mode. | `agt.sessions.parity` |
| `permission.subject_matches` | around | (pattern, subject) -> bool: does a rule cover this text? | `agt.sessions.parity` |
| `plan.file` | around | (config, session_id) -> Path: where a plan is kept. | `agt.sessions.plans` |
| `plan.title` | around | (plan) -> str or None: the session name a plan gives. | `agt.sessions.plans` |
| `question.answer` | around | (service, question_id, answers, *, by) -> answers: the user's answer. | `agt.sessions.parity` |
| `question.ask` | around | (service, *, session_id, agent_id, questions, turn_id) -> answers: ask the user. | `agt.sessions.parity` |
| `session.candidates` | around | The sessions -c chooses from: (sessions, workspace, workspace_paths) -> rows. | `agt.sessions.resume` |
| `session.compact` | around | Truncate the transcript: (manager, session_id, keep=, dry_run=). | `agt.sessions.manager` |
| `session.create` | around | (manager, name, prompt=, workspace_id=, model=, execution_config=, ...) -> row. | `agt.sessions.manager` |
| `session.delete` | around | (manager, session_id, confirm=). | `agt.sessions.manager` |
| `session.fork` | around | (manager, session_id, name) -> row. | `agt.sessions.manager` |
| `session.rename` | around | (manager, session_id, name) -> row. | `agt.sessions.manager` |
| `session.resolve_continue` | around | What -c continues: (sessions, workspace, workspace_paths) -> id, or raise ResumeError. | `agt.sessions.resume` |
| `session.resolve_resume` | around | What -r resumes: (sessions, argument) -> id, or raise ResumeError. | `agt.sessions.resume` |
| `session.resume` | around | (manager, session_id) -> row. | `agt.sessions.manager` |
| `session.rows` | filter | The enriched rows of the session list and the resume picker. Add or change fields here. | `agt.sessions.overview` |
| `session.summary` | around | (manager, session_id) -> row with counts. | `agt.sessions.manager` |
| `session.terminate` | around | (manager, session_id) -> row. | `agt.sessions.manager` |
| `session.transition` | around | (manager, session_id, new_status) -> row. | `agt.sessions.manager` |
| `todos.replace` | around | (service, session_id, items, *, owner_agent_id) -> rows: write the checklist. | `agt.sessions.parity` |
| `trust.check` | around | (service, workspace_path) -> bool: may agt work here? | `agt.sessions.parity` |
| `trust.decide` | around | (service, record_id, decision) -> row: answer a trust record. | `agt.sessions.parity` |
| `trust.external_imports` | around | (service, workspace_path) -> approved, declined or pending: may a project's instruction files load others from outside it? | `agt.sessions.parity` |
| `trust.grant` | around | (service, workspace_path, *, by): trust a workspace. | `agt.sessions.parity` |
| `trust.path` | around | (workspace_path) -> str: the identity a workspace is trusted under. | `agt.sessions.parity` |
| `trust.revoke` | around | (service, workspace_path): stop trusting a workspace. | `agt.sessions.parity` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `workspace.git` | `GitAdapter` | `agt.sessions.overview`, `agt.workspaces.manager` |

## `agt.skills`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `skills` | Name -> Skill (or its SKILL.md text): skills a plugin provides. | none of agt's own | `agt.skills.discovery` |
| `skills.sources` | Name -> function(workspace) returning Skills. Asked on every read, so keep it quick. | none of agt's own | `agt.skills.discovery` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `skills.directories` | filter | Where skills are read: ((directory, source), ...), first wins (context: workspace). | `agt.skills.discovery` |
| `skills.loaded` | filter | The SkillSet for a workspace, files and plugins together (context: workspace). | `agt.skills.discovery` |

## `agt.tasks`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `task.open_statuses` | Statuses in which a task still keeps its session open (the values are unused). | `blocked`, `pending`, `ready`, `running` | `agt.tasks.models` |
| `task.terminal_statuses` | Statuses in which a task is over (the values are unused). | `cancelled`, `completed`, `failed` | `agt.tasks.models` |
| `task.transitions` | Task status -> the statuses it may move to. A new key is a new status. | `blocked`, `cancelled`, `completed`, `failed`, `pending`, `ready`, `running` | `agt.tasks.models` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `scheduler.pick` | around | Which idle agent takes a task: (idle, task) -> agent, or None to leave it waiting. | `agt.tasks.scheduler` |
| `scheduler.tasks` | filter | The ready tasks of one sweep, in assignment order. | `agt.tasks.scheduler` |
| `task.assign` | around | (manager, task_id, agent_id) -> row. | `agt.tasks.manager` |
| `task.cancel` | around | (manager, task_id) -> row. | `agt.tasks.manager` |
| `task.complete` | around | (manager, task_id, result) -> row. | `agt.tasks.manager` |
| `task.create` | around | (manager, session_id=, title=, description=, agent_id=, parent_task_id=, depends_on=) -> row. | `agt.tasks.manager` |
| `task.dispatch` | around | Hand a ready task to its agent: (manager, row). | `agt.tasks.manager` |
| `task.evaluate` | around | Decide whether a task is ready or blocked: (manager, task_id). | `agt.tasks.manager` |
| `task.fail` | around | (manager, task_id, reason) -> row. | `agt.tasks.manager` |
| `task.progress` | around | (manager, task_id, progress, message) -> row. | `agt.tasks.manager` |
| `task.transition` | around | (manager, task_id, new_status, started=) -> row. | `agt.tasks.manager` |

## `agt.tui`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `tui.commands` | Slash commands: name -> agt.tui.commands.Command. | many | `agt.tui.commands` |
| `tui.completion.limits` | How much the completion popups show, and when the emoji one opens. | `emoji`, `emoji_query`, `mentions`, `walk` | `agt.tui.mentions` |
| `tui.completion_sources` | Popups with their own trigger: name -> source(text, cursor, composer) giving (start, rows) or None. | none of agt's own | `agt.tui.mentions` |
| `tui.context.labels` | Context category → its label; a new one is listed after agt's own. | `custom agents`, `mcp instructions`, `mcp tools`, `memory`, `messages`, `skills`, `system prompt`, `system tools` | `agt.tui.context_rows` |
| `tui.context.notes` | Context category → the note beside it in the details. | `custom agents`, `mcp instructions`, `mcp tools`, `memory`, `messages`, `skills`, `system prompt`, `system tools` | `agt.tui.context_rows` |
| `tui.context.sections` | Blocks of /context → Section(order, fn(report, width, *, expanded) -> rows). | `autocompact`, `details`, `footer`, `suggestion`, `unaccounted`, `usage` | `agt.tui.context_rows` |
| `tui.css` | Extra Textual CSS: name -> source. | none of agt's own | `agt.tui.shell` |
| `tui.dialog.tabs` | Tab of the /status dialog → Section(order, fn(snapshot, width) -> rows). | `Config`, `Stats`, `Status`, `Usage` | `agt.tui.status_rows` |
| `tui.diff.syntax` | File extension (or whole lower-case name) → (comment markers, quote characters) coloured in a diff. | many | `agt.tui.diff` |
| `tui.emoji` | Emoji shortcodes: name -> character. | many | `agt.tui.emoji` |
| `tui.focus.kinds` | Row kinds the focus view keeps. | `agent`, `header`, `user` | `agt.tui.transcript` |
| `tui.glyphs` | Glyph name → glyph (or frames), or fn(glyph, theme), over every glyph set. | none of agt's own | `agt.tui.theme` |
| `tui.goal.states` | Goal state -> GoalState(glyph, words, token) in the /goal dialog. | `active`, `blocked`, `met`, `paused` | `agt.tui.goal_prompt` |
| `tui.hub.groups` | Title -> HubGroup(order, blurb). Sessions of a group that is not here are shown under Completed. | `Completed`, `Needs input`, `Pinned`, `Ready for review`, `Working` | `agt.tui.hub` |
| `tui.hub.states` | Session state -> HubState(glyph, token, words, group). Set a session's state in `tui.hub.sessions`. | `completed`, `failed`, `needs_input`, `review`, `starting`, `stopped`, `working` | `agt.tui.hub` |
| `tui.item.kinds` | Item kind → fn(draw, transcript, item) that adds its entries; draw() adds agt's own, if agt has any. | none of agt's own | `agt.tui.items` |
| `tui.keys` | Key bindings: '&lt;scope>:&lt;key>' -> KeyBinding. | many | `agt.tui.keys` |
| `tui.limits` | Row counts, widths and intervals the TUI renders with. | `answer.indent`, `answer.max_width`, `compact.keep`, `composer.chord_seconds`, `composer.mention_seconds`, `composer.paste_characters`, `composer.paste_lines`, `context.suggest_pct`, `dialog.settle_seconds`, `diff.max_rows`, `diff.word_ratio`, `follow.slack`, `goal.breath_depth`, `goal.breath_seconds`, `hub.name_width`, `live.hint_after`, `live.tail_lines`, `live.tick_seconds`, `menu.rows`, `meter.context_cells`, `minimum.columns`, `minimum.rows`, `resume.visible_rows`, `running.counters_after`, `running.tip_after`, `running.tip_seconds`, `sanitize.max_line_cells`, `session.paint_seconds`, `spellcheck.seconds`, `tool.diff_context`, `tool.diff_gutter`, `tool.diff_rows`, `tool.output_rows`, `tool.result_lines`, `tool.result_width`, `user.keep_lines`, `user.max_lines` | `agt.tui.parts` |
| `tui.markdown.blocks` | Markdown block → Block(match, render); a plugin's are tried first. | `bullet`, `fence`, `heading`, `ordered`, `paragraph`, `quote` | `agt.tui.markdown` |
| `tui.markdown.fences` | Fence tag (lower case) or * → fn(code, tag, width=, indent=) -> rows, in place of the code. | none of agt's own | `agt.tui.markdown` |
| `tui.markdown.inline` | Inline element → fn(text, url) -> (text, style); a new name takes an Inline(pattern, render). | `bold`, `code`, `italic`, `link`, `strike` | `agt.tui.markdown` |
| `tui.mention_sources` | What @ offers: name -> source(query, MentionContext) giving rows. | `agents`, `definitions`, `files` | `agt.tui.mentions` |
| `tui.mode.labels` | Permission mode → its name in /status and the mode picker. | `acceptEdits`, `auto`, `bypassPermissions`, `default`, `dontAsk`, `plan` | `agt.tui.status_rows` |
| `tui.model.columns` | Fact in a row of the model picker → Section(order, fn(entry) -> str). | `context`, `price`, `provider` | `agt.tui.model_picker` |
| `tui.notice.kinds` | Severity → NoticeKind. A new name is a severity of its own. | `error`, `info`, `success`, `warning` | `agt.tui.notice` |
| `tui.palette` | Token → colour, or fn(colour, theme) -> colour, over every theme. | none of agt's own | `agt.tui.theme` |
| `tui.parts` | Row builders and wordings of the TUI, by name; same signature as agt's own. | many | `agt.tui.parts` |
| `tui.permission.grants` | Kind of request → the category its "don't ask again" rule is recorded under. | `create`, `edit`, `monitor`, `shell` | `agt.tui.permission_actions` |
| `tui.permission.kinds` | Tool name → the kind of request it is prompted as: shell, monitor, edit, create, mcp, tool, or a new one. | none of agt's own | `agt.tui.permission_prompt` |
| `tui.permission.subjects` | Tool name, kind or * → fn(request, width) -> rows: what the user is asked to approve. | none of agt's own | `agt.tui.permission_prompt` |
| `tui.permission.titles` | Kind of request → the title of its prompt. | `create`, `edit`, `mcp`, `monitor`, `shell`, `tool` | `agt.tui.permission_prompt` |
| `tui.rows` | Transcript entry kind → fn(transcript, entry, width) -> rows. | `agent`, `header`, `notice`, `plan`, `reasoning`, `tool`, `user` | `agt.tui.transcript` |
| `tui.sanitize.rules` | Sanitising step → fn(text, tabstop, report) -> text, in order; a new one runs last. | `c0`, `c1`, `carriage_returns`, `escapes`, `invisible`, `long_lines`, `tabs` | `agt.tui.sanitize` |
| `tui.slots` | Widgets on every page: name -> {'slot', 'widget', 'pages'}; widget is factory(app) or text. | none of agt's own | `agt.tui.shell` |
| `tui.spinners` | Spinner → its frames. The tool, hub and compaction spinners are glyphs (tui.glyphs). | `turn` | `agt.tui.running` |
| `tui.status.modes` | Permission mode → (mark: go or pause, words, palette token) of its footer pill. | `acceptEdits`, `auto`, `bypassPermissions`, `default`, `dontAsk`, `plan` | `agt.tui.statusline` |
| `tui.status.segments` | Footer segment → StatusSegment(order, render, side). | `agents`, `cycle_hint`, `goal`, `hint`, `interrupt`, `manage_hint`, `mode`, `model`, `tasks`, `transcript` | `agt.tui.statusline` |
| `tui.status.sources` | Instruction file kind → the setting source it is called. | `local`, `managed`, `project`, `user` | `agt.tui.status_rows` |
| `tui.status.tokens` | Domain status (running, failed, …) → palette token. | `active`, `blocked`, `cancelled`, `completed`, `created`, `error`, `failed`, `idle`, `interrupted`, `offline`, `online`, `paused`, `read-only`, `running`, `starting`, `terminated`, `waiting` | `agt.tui.formatters` |
| `tui.syntax.aliases` | Fence tag → language. | `c++`, `console`, `golang`, `h`, `hpp`, `js`, `jsx`, `mysql`, `node`, `postgres`, `postgresql`, `py`, `python3`, `rb`, `rs`, `sh`, `shell`, `ts`, `tsx`, `yml`, `zsh` | `agt.tui.syntax` |
| `tui.syntax.comments` | Language → its comment markers. | `bash`, `c`, `cpp`, `go`, `java`, `javascript`, `json`, `python`, `ruby`, `rust`, `sql`, `toml`, `typescript`, `yaml` | `agt.tui.syntax` |
| `tui.syntax.highlighters` | Language → fn(line, language) -> [(text, token)] that concatenates to line. | none of agt's own | `agt.tui.syntax` |
| `tui.syntax.keywords` | Language → its keywords. Adding a language makes its fences colour. | `bash`, `c`, `cpp`, `go`, `java`, `javascript`, `json`, `python`, `ruby`, `rust`, `sql`, `toml`, `typescript`, `yaml` | `agt.tui.syntax` |
| `tui.syntax.tokens` | Token → (palette token, bold). | `builtin`, `comment`, `keyword`, `number`, `plain`, `string` | `agt.tui.syntax` |
| `tui.terminal.restore` | Written when the TUI gives the terminal back: name -> sequence. | `bracketed paste`, `cursor`, `focus reporting`, `mouse reporting`, `progress`, `title` | `agt.tui.restore` |
| `tui.theme.backgrounds` | Theme name → the RGB background its panel tint is derived from. | `dark`, `high-contrast`, `light` | `agt.tui.theme` |
| `tui.themes` | Theme name → Theme; what [ui] theme, /theme and the picker choose from. | `ansi`, `dark`, `high-contrast`, `light`, `no-color` | `agt.tui.theme` |
| `tui.timers` | name -> {'every' or 'after': seconds, 'run': function(app)}. | none of agt's own | `agt.tui.shell` |
| `tui.timings` | How long notices, toasts and the exit confirmation last, and the spinner's step, in seconds. | `notice`, `quit_confirm`, `spinner`, `toast` | `agt.tui.app` |
| `tui.tips` | Name → a tip shown under a long turn. | `compact`, `context`, `diff`, `modes`, `permissions`, `rewind`, `tasks`, `transcript` | `agt.tui.running` |
| `tui.tool.groups` | Collapsed-run clause → (word before the count, noun for one, noun for several). | `agents`, `commands`, `listings`, `reads`, `thoughts`, `writes` | `agt.tui.transcript` |
| `tui.tool.results` | Tool name → fn(ToolOutcome) -> str: the words of a finished call's result row. | `Agent`, `Bash`, `CronCreate`, `CronDelete`, `CronList`, `Edit`, `Monitor`, `Patch`, `Skill`, `Task`, `Update`, `Write`, `apply_patch`, `bash`, `command`, `edit`, `edit_file`, `exec`, `run_command`, `shell`, `write`, `write_file` | `agt.tui.tool_result` |
| `tui.tool.rows` | Tool name, verb or * → fn(draw, tool, args, **fields) -> rows. | none of agt's own | `agt.tui.transcript` |
| `tui.tool.traits` | Verb → ToolTraits. A verb that is not listed counts as a command and wears no brackets. | `Bash`, `CronCreate`, `CronDelete`, `Edit`, `Fetch`, `Find`, `List`, `Monitor`, `Patch`, `Read`, `Search`, `Skill`, `Task`, `Update`, `Write` | `agt.tui.transcript` |
| `tui.tool.verbs` | Tool name (as called, or lower case) → the verb its row shows. | `apply_patch`, `askuserquestion`, `bash`, `command`, `cron_create`, `cron_delete`, `croncreate`, `cronlist`, `edit`, `edit_file`, `exec`, `find_files`, `glob`, `grep`, `list_files`, `ls`, `monitor`, `read`, `read_file`, `run_command`, `search`, `search_files`, `shell`, `skill`, `task`, `todo_write`, `view_file`, `web_fetch`, `web_search`, `write_file` | `agt.tui.transcript` |
| `tui.verbs` | Verb of a finished turn → its participle on the running line. | `Baked`, `Beachcombed`, `Brewed`, `Bushwhacked`, `Calibrated`, `Charted`, `Chiselled`, `Churned`, `Cogitated`, `Combed`, `Cooked`, `Crunched`, `Dowsed`, `Fiddled`, `Grepped`, `Lassoed`, `Noodled`, `Pruned`, `Rustled`, `Sautéed`, `Scribbled`, `Sleuthed`, `Soldered`, `Stitched`, `Tidepooled`, `Worked` | `agt.tui.transcript` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `tui.animation.flash` | filter | The theme token a just-finished row is tinted with; NONE for no tint (context: frame, since). | `agt.tui.animation` |
| `tui.animation.marker` | filter | A running tool's marker (context: frame, awaiting, replaying). | `agt.tui.animation` |
| `tui.clipboard.copy` | around | Copy text: (call_next, text, *, timeout) -> (copied, message). | `agt.tui.clipboard` |
| `tui.command.run` | around | Settle one slash command: (call_next, app, text), text being '/name argument'. | `agt.tui.app` |
| `tui.commands.suggestions` | filter | The / menu's rows (CommandSuggestion list; context: prefix, custom). | `agt.tui.commands` |
| `tui.context.report` | filter | The daemon's context report before /context draws it. | `agt.tui.context_rows` |
| `tui.debug.fields` | filter | The fields /debug reports, by name. | `agt.tui.command_actions` |
| `tui.doctor.checks` | filter | The checks /doctor reports, as a list of strings. | `agt.tui.command_actions` |
| `tui.event` | filter | A runtime event before the TUI reads it; NONE drops it (context: app). May be async. | `agt.tui.app` |
| `tui.event.refreshes` | filter | Whether an event makes a session page read the daemon again (context: envelope). | `agt.tui.state.store` |
| `tui.exit_line` | filter | What is printed after the TUI closes (context: app). | `agt.tui.app` |
| `tui.export.text` | filter | The markdown /export writes (context: session, messages, target). | `agt.tui.command_actions` |
| `tui.files.rank` | around | Rank the @ popup's files: (call_next, entries, query) -> best first. | `agt.tui.file_mentions` |
| `tui.files.walk` | around | List a local workspace for @ when no daemon does: (call_next, root) -> paths. | `agt.tui.mentions` |
| `tui.hub.sessions` | filter | The HubSessions of the hub (context: rows, what the daemon answered). | `agt.tui.hub` |
| `tui.items` | filter | A session's items before they become transcript entries (context: transcript). | `agt.tui.items` |
| `tui.key` | filter | A pressed key's name before anything sees it; NONE swallows it (context: app, event). | `agt.tui.app` |
| `tui.landing` | around | Choose the first page: async (call_next) -> (page, params). | `agt.tui.app` |
| `tui.mention.references` | filter | The files a prompt references (context: text, entries, agents). | `agt.tui.mentions` |
| `tui.mention.route` | around | Pick the addressee: (call_next, text, agents) -> (agent id or None, text). | `agt.tui.mentions` |
| `tui.motion` | filter | How much the TUI animates, as it starts: `full`, `reduced` or `off`. | `agt.tui.motion` |
| `tui.mounted` | event | The app is up; no page yet (context: app). | `agt.tui.shell` |
| `tui.navigate` | around | Open a page: async (call_next, page, **params). | `agt.tui.navigation.navigator` |
| `tui.notice` | filter | A Notice about to be drawn; return another, or NONE to draw nothing. | `agt.tui.notice` |
| `tui.notice.show` | around | Show a line above the footer: (call_next, severity, message). | `agt.tui.app` |
| `tui.palette.entries` | filter | The command palette's (command, label) pairs. | `agt.tui.commands` |
| `tui.permission.actions` | filter | The options of a permission prompt, a tuple of PromptAction (context: request, kind). Return your own sequence. | `agt.tui.permission_actions` |
| `tui.permission.decision` | filter | The Decision the user made (context: request). It may be made stricter, never turned into an approval. | `agt.tui.permission_actions` |
| `tui.plan.options` | filter | The options of the plan dialog, a tuple of PlanOption (context: assistant). Return your own sequence. | `agt.tui.plan_prompt` |
| `tui.prompt.ghost` | filter | The dim continuation of a draft (context: draft, last_prompt, enabled). | `agt.tui.prompt_suggestions` |
| `tui.prompt.placeholder` | filter | The empty prompt's text (context: shell_mode, index, enabled). | `agt.tui.prompt_suggestions` |
| `tui.ready` | event | The first page is open, or plugins were reloaded (context: app, reloaded). | `agt.tui.shell` |
| `tui.request` | around | One request to the daemon: async (call_next, method, payload, *, timeout) -> reply. | `agt.tui.runtime_client` |
| `tui.row.lines` | filter | One entry's finished rows (context: entry, width, transcript). | `agt.tui.transcript` |
| `tui.sanitize.text` | filter | Untrusted text after sanitising, before it is drawn. Runs on every repaint and must be idempotent. | `agt.tui.sanitize` |
| `tui.screen.changed` | event | Another page or dialog is on top (context: app, screen, page). | `agt.tui.shell` |
| `tui.scroll.rows` | filter | Rows one wheel notch scrolls (context: speed, streak, since_last, acceleration). | `agt.tui.scroll_speed` |
| `tui.shortcuts` | filter | The ? panel's lines, a tuple of agt.tui.shortcuts.Shortcut. | `agt.tui.shortcuts` |
| `tui.spellcheck` | around | Find misspellings: (call_next, text, *, preferred) -> [(start, end)] offsets. | `agt.tui.spellcheck` |
| `tui.status_state` | filter | The footer's StatusState before it is drawn (context: app). | `agt.tui.app` |
| `tui.table.styled` | event | A DataTable was given the TUI's look (context: table). | `agt.tui.widgets` |
| `tui.templates.directories` | filter | (directory, source) pairs searched for command files (context: workspace). | `agt.tui.templates` |
| `tui.templates.loaded` | filter | The TemplateSet just read; add, change or drop templates (context: workspace). | `agt.tui.templates` |
| `tui.templates.prompt` | filter | The prompt a command file expanded to (context: template, argument). | `agt.tui.templates` |
| `tui.terminal.write` | filter | A control sequence for the terminal; NONE drops it (context: app). | `agt.tui.app` |
| `tui.text` | filter | A string of the interface about to be drawn (context: where); return another, for wording or translation. | `agt.tui.parts` |
| `tui.toast` | around | Show a hint on the footer: (call_next, text, seconds). | `agt.tui.app` |
| `tui.transcript.entries` | filter | The transcript's entries before a repaint; return the list to draw (context: transcript). | `agt.tui.transcript` |
| `tui.unmounted` | event | The app is closing; the terminal is restored (context: app). | `agt.tui.shell` |
| `tui.window_title` | filter | The terminal tab's title (context: app). | `agt.tui.app` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `tui.app` | `AgtApp` | `agt.tui.app` |
| `tui.command_actions` | `CommandActions` | `agt.tui.app` |
| `tui.command_palette` | `CommandPalette` | `agt.tui.app` |
| `tui.goal_dialog` | `GoalDialog` | `agt.tui.command_actions` |
| `tui.help_dialog` | `HelpDialog` | `agt.tui.app` |
| `tui.model_picker` | `ModelPicker` | `agt.tui.app` |
| `tui.navigator` | `PageNavigator` | `agt.tui.app` |
| `tui.plugins_dialog` | `PluginsDialog` | `agt.tui.command_actions` |
| `tui.resume_picker` | `ResumePicker` | `agt.tui.app`, `agt.tui.command_actions` |
| `tui.runtime_client` | `TuiRuntimeClient` | `agt.tui.app` |
| `tui.scroll_speed_dialog` | `ScrollSpeedDialog` | `agt.tui.app` |
| `tui.state` | `UIState` | `agt.tui.app` |
| `tui.trust_dialog` | `WorkspaceTrustDialog` | `agt.tui.app`, `agt.tui.command_actions`, `agt.tui.pages.hub`, `agt.tui.pages.sessions` |

## `agt.tui.components`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `tui.composer.keys` | Key, or *, → fn(composer, event), before agt sees it. Return False to let agt handle it as usual. | none of agt's own | `agt.tui.components.composer` |
| `tui.dialog.keys` | "&lt;component>:&lt;key>" → fn(dialog), run when the key is pressed in that dialog. Return False to let agt act too. | none of agt's own | `agt.tui.components.dialog_keys` |
| `tui.help.tabs` | Tab of the help dialog → Section(order, fn(dialog, width) -> rows). | `Commands`, `Custom commands`, `General` | `agt.tui.components.help_dialog` |
| `tui.notifications` | Runtime event type → Notification(build, preference, timeout). | `agent.completed`, `agent.failed`, `permission.requested` | `agt.tui.components.notifications` |
| `tui.resume.columns` | Fact under a session in /resume → Section(order, fn(row) -> str). | `age`, `branch`, `clients`, `goal`, `model`, `outcome`, `size`, `state` | `agt.tui.components.resume_picker` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `tui.composer.ghost` | filter | The dim continuation after the caret (composer, draft). | `agt.tui.components.composer` |
| `tui.composer.history` | filter | The prompts Up and Ctrl+R offer, oldest first (composer). | `agt.tui.components.composer` |
| `tui.composer.paste` | filter | Pasted text, before it is cleaned and collapsed (composer). | `agt.tui.components.composer` |
| `tui.composer.placeholder` | filter | What the empty prompt says (composer, shell). | `agt.tui.components.composer` |
| `tui.composer.submit` | filter | The text about to be sent (context: composer, shell). NONE sends nothing; raise PluginVeto to keep the draft. | `agt.tui.components.composer` |
| `tui.model.entries` | filter | The models the picker lists, as dicts (context: state). Return them sorted, hidden or added to. | `agt.tui.components.model_picker` |
| `tui.picker.groups` | filter | The PickerGroups a list dialog shows for a query (context: picker, query). picker.component_name says which. | `agt.tui.components.picker` |
| `tui.resume.sessions` | filter | The sessions /resume lists, as dicts, after its own scope and search (context: picker, query). Sort, hide or add. | `agt.tui.components.resume_picker` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `tui.composer_input` | `_PromptArea` | `agt.tui.components.composer` |
| `tui.context_dialog` | `ContextDialog` | `agt.tui.components.context_dialog` |
| `tui.external_imports_dialog` | `ExternalImportsDialog` | `agt.tui.components.external_imports` |
| `tui.history_search` | `HistorySearch` | `agt.tui.components.composer` |
| `tui.status_line` | `StatusLine` | `agt.tui.components.status_bar` |

## `agt.tui.pages`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `tui.pages` | Pages: name -> factory(app, params) giving a Screen, usually a PageBase subclass. | `activity`, `agent`, `agents`, `approvals`, `home`, `hub`, `session`, `sessions`, `settings`, `task`, `tasks`, `workspace` | `agt.tui.pages.registry` |
| `tui.settings` | The /config list: key -> row (label, source, values, …). | `model.autocompact_threshold`, `model.effort`, `model.name`, `notifications.agent_completed`, `notifications.agent_failed`, `notifications.permission_requested`, `runtime.database_path`, `runtime.socket_path`, `ui.glyphs`, `ui.motion`, `ui.progress`, `ui.prompt_suggestions`, `ui.scroll_acceleration`, `ui.scroll_speed`, `ui.show_timestamps`, `ui.show_turn_duration`, `ui.syntax_highlighting`, `ui.theme`, `ui.tool_output_verbosity` | `agt.tui.pages.settings` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `tui.prompt.submit` | filter | The text sent from the composer, commands included; NONE keeps it from going anywhere (context: app, page, files). May be async. | `agt.tui.pages.base` |
| `tui.status.snapshot` | filter | What /status draws, as read from the daemon (context: app). May be async. | `agt.tui.pages.status` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `tui.agent_tree` | `AgentTree` | `agt.tui.pages.agents` |
| `tui.composer` | `Composer` | `agt.tui.pages.agent`, `agt.tui.pages.session` |
| `tui.conversation` | `ConversationScroll` | `agt.tui.pages.session` |
| `tui.permission_prompt` | `PermissionPrompt` | `agt.tui.pages.session` |
| `tui.plan_dialog` | `PlanDialog` | `agt.tui.pages.session` |
| `tui.settings_dialog` | `SettingsDialog` | `agt.tui.pages.status` |
| `tui.status_bar` | `StatusBar` | `agt.tui.pages.base` |

## `agt.turns`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `context.unaccounted` | What /context cannot count: category -> reason. | `custom agents`, `deferred tools`, `mcp instructions`, `mcp tools` | `agt.turns.usage` |
| `item.kinds` | The kinds of transcript item; only the keys count. turn.message_kinds decides what the model sees. | `answer`, `assistant`, `compaction`, `goal`, `inbound_message`, `mode`, `monitor`, `notice`, `plan`, `question`, `rewind`, `schedule`, `skill`, `subagent`, `system`, `thinking`, `tool_result`, `tool_use`, `turn_summary`, `user`, `user_shell` | `agt.turns.items` |
| `permissions.protected` | Text in a command or path that asks even in a mode that bypasses permissions; only the keys count. | `/bin/`, `/boot/`, `/dev/`, `/etc/`, `/sbin/`, `/sys/`, `/usr/`, `rm -rf /`, `rm -rf ~` | `agt.turns.engine` |
| `plan.choices` | The permission mode an answer to a plan leaves the session in. Any other approval counts as accept_edits. | `accept_edits`, `accept_manual`, `reject` | `agt.turns.plan_flow` |
| `recap.tools` | Tools a recap counts: lower-case name -> (verb, noun), as in 'edited 2 files'. | `bash`, `create_file`, `edit`, `edit_file`, `execute`, `patch`, `read`, `read_file`, `run_command`, `shell`, `view`, `write`, `write_file` | `agt.turns.recap` |
| `tools` | The tools a model can call: name -> ToolSpecEntry. | `AskUserQuestion`, `Bash`, `Edit`, `ExitPlanMode`, `Glob`, `Grep`, `ListAgents`, `Monitor`, `Read`, `SendMessage`, `Task`, `TodoWrite`, `Write` | `agt.turns.tools` |
| `tools.limits` | Sizes and timeouts of the model tools, read on every call. | `glob_results`, `grep_line_chars`, `grep_results`, `output_chars`, `preview_chars`, `read_lines`, `timeout`, `timeout_max` | `agt.turns.tools` |
| `tools.read_only_commands` | Leading words of the shell commands that never ask; only the keys count. | many | `agt.turns.tools` |
| `tools.subjects` | What a grant's pattern is matched against: tool -> (args) -> str. Other tools use their path. | `Bash` | `agt.turns.tools` |
| `tools.unsafe_fragments` | Fragments that make any shell command unsafe; only the keys count. | many | `agt.turns.tools` |
| `turn.limits` | Limits of a turn, read every time they apply. | `head_lines`, `item_chars`, `provider_retries`, `retry_delay`, `rounds` | `agt.turns.engine` |
| `turn.message_kinds` | How an item becomes model context: kind -> (item, expand) -> message, ContentBlock or None. A kind that is not listed is not sent. | `assistant`, `inbound_message`, `tool_result`, `tool_use`, `user` | `agt.turns.engine` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `context.categories` | filter | Tokens per /context category, before they are summed (context: runtime, session_id). | `agt.turns.usage` |
| `context.report` | filter | The whole /context report (context: runtime, session_id). | `agt.turns.usage` |
| `item.created` | event | An Item was stored (context: item, store). | `agt.turns.items` |
| `item.creating` | filter | An Item about to be stored (context: store). | `agt.turns.items` |
| `permission.authorize` | around | (engine, session_id, agent, tool, args, mode) -> True: may this call run? Anything else refuses it. | `agt.turns.engine` |
| `permission.protected` | around | (args) -> bool: does this call ask even when the mode bypasses permissions? | `agt.turns.engine` |
| `plan.approve` | around | (engine, session_id, turn, agent, plan) -> bool: put a plan to the user. | `agt.turns.engine` |
| `plan.decide` | around | (runtime, session_id, *, approve, choice, by) -> what changed: apply an answer to a plan. | `agt.turns.plan_flow` |
| `recap.compose` | around | (items, *, session_name) -> str: the recap of a session. | `agt.turns.recap` |
| `recap.line` | around | (recap) -> str: the recap as it is printed. | `agt.turns.recap` |
| `tool.args` | filter | The arguments of a call, before hooks and permissions see them (context: tool, session_id, agent, turn). | `agt.turns.tools` |
| `tool.command.read_only` | around | (command) -> bool: may a shell command run without asking? | `agt.turns.tools` |
| `tool.execute` | around | (tool, args, ctx) -> ToolResult: run one authorised tool call. | `agt.turns.tools` |
| `tool.resolve` | around | (name) -> ToolSpecEntry: find the tool the model called. | `agt.turns.tools` |
| `tool.result` | filter | The ToolResult of a call (context: tool, args, ctx). | `agt.turns.tools` |
| `tool.shell.argv` | around | (command, *, cwd, background) -> argv that runs a shell string. | `agt.turns.tools` |
| `tool.shell.background` | around | (runtime, *, session_id, agent_id, command, description, cwd) -> dict: start a background command. | `agt.turns.tools` |
| `tool.shell.kill` | around | (process): stop a command and its children. | `agt.turns.tools` |
| `tool.shell.run` | around | (command, *, cwd, timeout, emit) -> ToolResult: run a command and wait. | `agt.turns.tools` |
| `tool.shell.spawn` | around | (argv, *, cwd, new_session) -> process: start a foreground command. | `agt.turns.tools` |
| `tool.spec` | filter | A tool as offered, authorised and run (a ToolSpecEntry; context: name). | `agt.turns.tools` |
| `turn.after` | around | (engine, session_id, turn_id): judge the goal, then start the next queued turn. | `agt.turns.engine` |
| `turn.cancel` | around | (engine, session_id, *, reason) -> bool: interrupt the running turn. | `agt.turns.engine` |
| `turn.creating` | filter | A TurnRecord about to be queued, whatever submitted it (context: store). | `agt.turns.store` |
| `turn.drain` | around | (engine, session_id) -> row: start the next queued turn if idle. | `agt.turns.engine` |
| `turn.event` | filter | One StreamEvent as it arrives (context: provider, request, attempt); NONE drops it. | `agt.turns.engine` |
| `turn.followup` | filter | A prompt to go on with when the model is done; empty ends the turn (context: engine, session_id, turn, agent, answer, stop_reason). | `agt.turns.engine` |
| `turn.inject` | around | (engine, session_id, turn, agent): deliver a prompt sent during the turn, between rounds. | `agt.turns.engine` |
| `turn.interrupted` | around | (engine, session_id, turn_id, turn, *, agent): record an interrupted turn. | `agt.turns.engine` |
| `turn.loop` | around | (engine, session_id, turn, agent, usage, cancel, state) -> stop reason: all model rounds of a turn. | `agt.turns.engine` |
| `turn.messages` | filter | The conversation as the model gets it (context: engine, session_id, agent_id). | `agt.turns.engine` |
| `turn.model` | filter | The ModelConfig of the next request (context: engine, turn, agent, resolved). | `agt.turns.engine` |
| `turn.next` | filter | The queued turn about to start (context: engine, session_id); NONE holds the queue. | `agt.turns.engine` |
| `turn.references` | around | (engine, item, workspace_root) -> str: a prompt with what it mentions. | `agt.turns.engine` |
| `turn.request` | filter | The provider Request (context: engine, session_id, turn, agent, config). | `agt.turns.engine` |
| `turn.request.building` | event | A request is about to be built from the item log (context: engine, session_id, turn, agent, config). | `agt.turns.engine` |
| `turn.retry` | filter | Seconds to wait before retrying a failed request (context: error, attempt, provider, request); NONE gives up. | `agt.turns.engine` |
| `turn.run` | around | (engine, session_id, turn_id): one whole turn. | `agt.turns.engine` |
| `turn.schedule` | around | (engine, calls, run): await run(call) for each call of a round, once. | `agt.turns.engine` |
| `turn.send_now` | around | (engine, session_id) -> rows: move queued prompts into the running turn. | `agt.turns.engine` |
| `turn.skills` | filter | The skills the model is told about (context: engine, workspace). | `agt.turns.engine` |
| `turn.steer` | around | (engine, session_id, prompt, *, idempotency_key) -> row: add to the running turn. | `agt.turns.engine` |
| `turn.stream` | around | (engine, provider, request) -> events: one model request, with its retries. | `agt.turns.engine` |
| `turn.submit` | around | (engine, session_id, prompt, **options) -> row: accept a prompt. | `agt.turns.engine` |
| `turn.summary` | filter | The payload of a turn's closing line (context: engine, session_id, turn, agent, usage). | `agt.turns.engine` |
| `turn.take_back` | around | (engine, session_id, turn_id) -> row: unqueue a prompt. | `agt.turns.engine` |
| `turn.tool_call` | around | (engine, session_id, turn, agent, call, mode) -> ToolResult: one call with its hooks and permission check. | `agt.turns.engine` |
| `turn.tools` | filter | The tools of the next request (context: engine, session_id, agent). | `agt.turns.engine` |
| `usage.cost` | filter | The price of a turn in micro-USD, or None (context: engine, model, usage). | `agt.turns.engine` |
| `usage.estimate` | around | (text) -> int: how many tokens a text is, for /context. | `agt.turns.usage` |
| `usage.record` | around | (engine, session_id, turn, agent, usage, *, model): store what a turn used. | `agt.turns.engine` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `tool.context` | `ToolContext` | `agt.turns.engine` |

## `agt.utils`

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `clock.now` | filter | The current time agt stamps things with (an aware UTC datetime). | `agt.utils` |
| `ids.new` | around | A new identifier is made: (prefix) -> str. | `agt.utils` |
| `logging.setup` | around | agt configures its logging: (level, log_file). Add handlers after call_next. | `agt.utils` |

## `agt.workspaces`

### Tables

| Table | What | Entries | Declared in |
| --- | --- | --- | --- |
| `workspace.base_branches` | Integration branches a feature branch is reviewed against, first found wins (the values are unused). | `main`, `master` | `agt.workspaces.manager` |
| `workspace.review_modes` | What /review can show: mode -> async (manager, path) -> (label, unified diff). | `branch`, `commit`, `uncommitted` | `agt.workspaces.manager` |

### Points

| Point | Kind | What | Declared in |
| --- | --- | --- | --- |
| `git.commit` | around | (adapter, path, message, author) -> output. | `agt.workspaces.git` |
| `git.diff` | around | (adapter, path, staged=, context=, ...) -> DiffResult. | `agt.workspaces.git` |
| `git.merge` | around | (adapter, repo_root, branch, into=) -> {merged, conflicts}. | `agt.workspaces.git` |
| `git.run` | around | Every git command of the workspace layer: (adapter, *args, cwd=) -> (code, stdout, stderr). | `agt.workspaces.git` |
| `reference.read` | around | What the model sees of a mentioned file: (reference, budget) -> (text, truncated, note). Read PDFs here. | `agt.workspaces.references` |
| `reference.render` | around | The block for all mentions of a turn: (references, max_file_bytes=, max_total_bytes=) -> str. | `agt.workspaces.references` |
| `reference.resolve` | around | Validate one @ mention: (root, path) -> FileReference, or raise. | `agt.workspaces.references` |
| `workspace.files` | around | The files @ offers: (root, honour_gitignore=, include_dirs=, max_entries=, query=) -> listing. | `agt.workspaces.listing` |
| `workspace.hidden_dirs` | filter | Dot-directories that are listed all the same (a set, asked once per listing). | `agt.workspaces.listing` |
| `workspace.register` | around | (manager, path, name) -> row. | `agt.workspaces.manager` |
| `workspace.review` | around | (manager, path, mode) -> {label, diff, files, empty}. | `agt.workspaces.manager` |
| `workspace.skip_dirs` | filter | Directory names never listed (a set of names, asked once per listing). | `agt.workspaces.listing` |
| `workspace.validate_path` | around | Confine a path to a workspace: (root, candidate) -> Path, or raise PathSafetyError. | `agt.workspaces.worktrees` |
| `worktree.branch` | around | What its branch is called: (manager, agent_name, agent_id) -> str. | `agt.workspaces.worktrees` |
| `worktree.commit` | around | (manager, worktree_path, message, author). | `agt.workspaces.manager` |
| `worktree.create` | around | (manager, workspace_path, workspace_id, agent) -> row, or None for no worktree. | `agt.workspaces.worktrees` |
| `worktree.ensure` | around | Decide whether an agent gets a worktree: (manager, agent_row) -> row or None. | `agt.workspaces.manager` |
| `worktree.merge` | around | (manager, worktree_id) -> {merged, conflicts}. | `agt.workspaces.manager` |
| `worktree.path` | around | Where an agent worktree goes: (manager, workspace_path, agent_name, agent_id) -> Path. | `agt.workspaces.worktrees` |
| `worktree.release` | around | (manager, agent_id, cleanup_git=). | `agt.workspaces.manager` |
| `worktree.remove` | around | (manager, agent_id, cleanup_git=) -> row. | `agt.workspaces.worktrees` |

### Components

| Component | Default | Built in |
| --- | --- | --- |
| `workspace.worktrees` | `WorktreeManager` | `agt.workspaces.manager` |
