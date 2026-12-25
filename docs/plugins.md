# Plugins

Everything in agt can be changed by a plugin: the tools the model has, the
prompt it gets, the provider it runs on, every subsystem of the daemon, every
IPC method, every command, key, colour, row and dialog of the TUI, and the
command line itself.

A plugin is a Python file with an `activate(api)` function:

```python
# ~/.config/agt/plugins/hello.py
"""Says hello before every command."""

def activate(api):
    @api.around("cli.run")
    def hello(call_next, argv):
        print("hello")
        return call_next(argv)
```

There is nothing to register. Files and packages in `~/.config/agt/plugins`
(`$XDG_CONFIG_HOME` is honoured) load by themselves, in every agt process.

## Trust

A plugin runs inside agt with your full authority. It can read your
credentials and change what is allowed to run without asking. agt therefore
loads plugins only from places **you** control:

| Source | How it is enabled |
| --- | --- |
| `~/.config/agt/plugins` | putting a file there |
| `[plugins] paths` | naming the path in your own config file |
| installed packages | the `agt.plugins` entry-point group; `entry_points = false` turns it off |

A repository's own `.agt/plugins` is **never** loaded because you opened the
repository. To use it, add its path to `[plugins] paths`. A relative path there
starts at the folder of the config file, never at the working directory. A
plugin is refused when another user could change it: its files or a folder it is
in are writable by everybody, or by a group that is not your own.

`agt --no-plugins` (or `AGT_NO_PLUGINS=1`) starts without any plugin. It is read
before plugins load, so it always works. A running daemon stays as it was started,
with plugins or without: `agt stop` it first. When the daemon and the `agt` that
connects to it differ in this, `agt` says so.

## Configuration

```toml
[plugins]
enabled = true
paths = ["~/src/my-plugin"]
disabled = ["noisy-plugin"]
entry_points = true

[plugins.settings.my-plugin]   # api.config in my-plugin
colour = "teal"
```

## The four ways to change something

Use the first that fits. All of them are undone when the plugin unloads, in
whatever order plugins unload.

### 1. Tables: `api.registry(name)`

```python
tools = api.registry("tools")
tools.add("Weather", spec)               # add, or replace
tools.wrap("Bash", lambda old: ...)      # derive from what is there
tools.remove("Write")                    # hide
```

### 2. Components: the parts agt builds itself from

```python
def louder(Base):
    class Broker(Base):
        async def publish(self, *args, **kwargs): ...
    return Broker

api.wrap_component("runtime.broker", louder)     # subclass agt's own
api.replace_component("runtime.broker", MyBroker)
```

The `component.built` filter receives each finished object, with its `name`.

### 3. Points: moments in a flow

```python
@api.on("plugins.changed")              # observe; the result is ignored
def changed(): ...

@api.filter("some.value")               # return the value to use instead
def shorter(value, **context): ...      # None means "unchanged"; NONE means None

@api.around("some.operation")           # change arguments or result, retry, or skip
async def timed(call_next, *args, **kwargs):
    return await call_next(*args, **kwargs)
```

Take `**context` in handlers: points gain context over time. Raise `PluginVeto`
to refuse an operation.

### 4. Anything else: `api.patch`, `api.wrap`, `api.overlay`

```python
api.patch("agt.turns.engine:MAX_TOOL_ROUNDS", 200)
api.wrap("agt.utils:iso_now", lambda old: lambda: old().replace("T", " "))
api.overlay("agt.tui.markdown", my_module)     # a whole module
```

Any module, constant, function, class or method can be named, private ones
included. Copies made by `from agt.x import y` follow, and a module that is not
imported yet is patched when it is. Names 1–3 are supported interfaces; a
patched private name may change in any release.

A patch cannot follow a reference that has no name: a default argument, or a
bound method already stored on a live object. Patch early (in `activate`), and
patch the class rather than the instance.

## Order and failure

- Plugins activate dependencies first (`requires = ["other"]`), then by
  `priority` (low to high), then by name. The highest priority has the last word
  in a table and is outermost around an operation. Each call also takes
  `priority=`.
- If `activate` raises, everything it did is undone and the plugin is listed as
  failed. The others load.
- If a component's factory raises, that is recorded against its plugin and agt
  builds its own part instead. (What an `async` method of the part raises later
  is the part's own error.)
- A failing observer or filter is recorded against its plugin and skipped. An
  *around* handler owns its operation, so what it raises is the operation's error.

## Module attributes

| Name | Meaning |
| --- | --- |
| `activate(api)` | required |
| `deactivate(api)` | optional, before the automatic undo; for sockets, tasks, files |
| `requires` | names of plugins that must be active first |
| `priority` | default rank for everything the plugin does |
| `version`, `description` | shown in listings; the docstring's first line is the fallback |

`api` also has `name`, `config`, `log`, and `own(undo)` to run your own cleanup.

`api.process` is the kind of agt process the plugin is in. Each one loads the
plugin for itself:

| Value | Process |
| --- | --- |
| `"cli"` | an `agt` subcommand, `agt -p`, `agt --help` |
| `"tui"` | `agt` or `agt attach` |
| `"daemon"` | `agt daemon`, also when the TUI or `agt -p` starts it |
| `"agent"` | an agent built on `agt.agents.sdk` |

```python
def activate(api):
    if api.process == "daemon":
        start_my_server()
```

Tables, points and components need no such check: one that belongs to another
process is never used.

## Commands

| Command | Does |
| --- | --- |
| `agt plugins new <name>` | writes a working plugin to start from |
| `agt plugins list` | the plugins found, their state and their errors; `(x12)` is one that happened twelve times |
| `agt plugins reload` | loads the running daemon's plugins again |
| `agt plugins points` | everything a plugin can change by name, and who changed it ([reference](./plugins/reference.md)) |
| `agt --no-plugins` | starts without them |

`/reload-plugins` in the TUI reloads both the TUI's plugins and the daemon's.
`agt plugins reload` reloads the daemon's; an open TUI keeps its own until
`/reload-plugins`, and an agent that is already running keeps its own until it
ends. An agent cannot ask for a reload.

A part that is built when its process starts (a *component* such as
`workspace.git` or `tui.app`) changes when that process is started again; both
commands name those. Everything else changes on reload, with every module of a
plugin that is a folder.

A plugin that is an *installed package* is not read again, and both commands say
so: other code may be using the package, and would be left with classes and state
that are no longer its. Stop and start agt instead (`agt stop`). While you work
on one, name its folder in `[plugins] paths`, which goes before the installed one
of the same name; its modules are then read again if it imports them relatively
(`from . import x`).

## Areas

Start with the [cookbook](./plugins/cookbook.md): eight small plugins that are
tested, and which seam to use when. Then, by area:

| Area | Contents |
| --- | --- |
| [tools](./plugins/tools.md) | the model's tools, the shell, limits |
| [turns](./plugins/turns.md) | the turn loop, requests, retries, compaction, cost |
| [permissions](./plugins/permissions.md) | modes, policy, grants, hooks, trust, plans |
| [providers](./plugins/providers.md) | model providers, models and prices, sign-ins |
| [domains](./plugins/domains.md) | agents, sessions, tasks, goals, schedules, skills, instructions, workspaces |
| [runtime](./plugins/runtime.md) | the daemon, its services, processes, monitors, events |
| [ipc](./plugins/ipc.md) | methods, frames, transports, clients |
| [config](./plugins/config.md), [persistence](./plugins/persistence.md) | settings and sections; stored data and migrations |
| [cli](./plugins/cli.md) | subcommands, output, exit codes, headless runs |
| [tui-commands](./plugins/tui-commands.md) | slash commands, dialogs, completion |
| [tui-rendering](./plugins/tui-rendering.md), [tui-chrome](./plugins/tui-chrome.md) | transcript rows; themes, footer, status, notices |
| [tui-shell](./plugins/tui-shell.md), [tui-components](./plugins/tui-components.md) | pages, keys, widgets, CSS, timers; composer, dialogs, prompts, pickers |
| [reference](./plugins/reference.md) | every table, point and component by name, written from the code |
| [writing-seams](./plugins/writing-seams.md) | for changing agt itself: how to add a seam |
| [coverage](./plugins/coverage.md) | what can only be patched, and why |
