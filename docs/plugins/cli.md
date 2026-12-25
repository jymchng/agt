# The command line and headless runs

Code: `agt/cli.py`, `agt/headless.py`, `agt/completions.py`.

```python
from agt.cli import Command, runtime_request

def activate(api):
    # `agt sessions count`, with help and shell completion:
    api.registry("cli.commands").add("sessions count", Command(count, "how many sessions there are"))
    # Scripts can tell an untrusted workspace from other failures:
    api.registry("cli.exit_codes").add("WORKSPACE_TRUST_REQUIRED", 77)

def count(args):
    print(len(runtime_request(args, "session.list")["sessions"]))
    return 0
```

## `agt plugins`

| Command | What |
| --- | --- |
| `agt plugins list [--json]` | the plugins of this process: state, version, source, errors |
| `agt plugins reload [--json]` | load the running daemon's plugins again; the errors of the daemon and of this command, and the parts that need a restart. Exit code 1 if a plugin failed |
| `agt plugins points [--json \| --markdown]` | every declared point, every table with its keys and who changed them, every component, live patches. `--markdown` prints the [reference](./reference.md) |
| `agt plugins new <name>` | write a working plugin to the user plugin directory; never overwrites |

Except `reload`, they look at the `agt` process they run in and need no daemon. A
running daemon may have loaded an older version of the same files. Components are listed once
something has been built from them.

## Tables

| Name | Entries |
| --- | --- |
| `cli.commands` | path (`"status"`, `"sessions list"`) → `Command(run, help, arguments, description, defaults, config)`. `run(args)` returns the exit code; without `run` it is a group. Missing groups are made. To hide a group remove its subcommands too |
| `cli.exit_codes` | `success`, `error`, `usage`, `interrupted`; add an error code or how a headless turn ended (`failed`, `cancelled`) to tell them apart |
| `cli.shells` | shell → `function(parser, program)` returning a completion script |
| `headless.formats` | `--output-format` → a `Writer` class: `start(info)`, `on_event(payload)`, `finish(result)`, and `topics` |

A command whose arguments cannot be added is left out and reported under its
plugin; the other commands work.

## Component

`cli.client`: the `RuntimeClient(address, endpoint=)` commands talk through.

## Points

| Name | Kind | What |
| --- | --- | --- |
| `cli.run` | around | `(argv)` → exit code, the whole invocation |
| `cli.parser` | filter | the finished `argparse` parser |
| `cli.command` | around | `(args)` → exit code, for every command, `-p` and the plain `agt` |
| `cli.table` | around | `(rows, columns, name=, records=)`: `name` is the command, `records` the full rows from the daemon |
| `cli.json` | around | `(data)` |
| `cli.spawn_daemon` | around | `(config_path)` → `Popen` or `None` |
| `cli.launch_tui` | around | `(socket_path, config, motion=, glyphs_choice=, endpoint=, resume_session=)` → exit code |
| `headless.run` | around, async | `(client, prompt, **options)` → result |
| `headless.result` | filter | the result object (`session_id`, `items`), before the format writes it |

`--no-plugins` is read before plugins load, so no plugin can take it away.
