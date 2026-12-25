# Cookbook

Eight small plugins that do something useful. Together they use every way a
plugin can change agt. To install one, copy it to `~/.config/agt/plugins`, or
name it in your config file:

```toml
[plugins]
paths = ["~/src/agt/examples/plugins/notes.py"]
```

Then stop the daemon, start `agt`, and look at `agt plugins list`. Settings go in
`[plugins.settings.<file name>]`; each file starts with its own.

| Plugin | What it does | What it shows |
| --- | --- | --- |
| [`examples/plugins/notes.py`](../../examples/plugins/notes.py) | the model remembers facts about a project; `agt notes` prints them | tool, stored data, async filter, IPC method, CLI command |
| [`examples/plugins/guardrails.py`](../../examples/plugins/guardrails.py) | no force-push, secrets masked, `find` asks | settings; add, wrap and remove in tables; filter; around with `PluginVeto` |
| [`examples/plugins/command_model.py`](../../examples/plugins/command_model.py) | any program that answers on stdout becomes a model | provider, model |
| [`examples/plugins/backup.py`](../../examples/plugins/backup.py) | copies the database daily and when the daemon stops | service, event |
| [`examples/plugins/signed_commits.py`](../../examples/plugins/signed_commits.py) | `Signed-off-by` on agt's commits | component wrap |
| [`examples/plugins/token_estimate.py`](../../examples/plugins/token_estimate.py) | better token estimates for text that is not English | patch |
| [`examples/plugins/clipboard_command.py`](../../examples/plugins/clipboard_command.py) | `/copy` through a command of yours, such as over ssh | overlay |
| [`examples/plugins/tickets.py`](../../examples/plugins/tickets.py) | ticket numbers are links; `/ticket OPS-12` starts on one | slash command, transcript rows |

## Which seam to use

| To | Use | See |
| --- | --- | --- |
| add, change or hide a named thing | `api.registry(table)` with `add`, `wrap`, `remove` | guardrails |
| change a value on its way | `api.filter(point)` | notes, guardrails, tickets |
| refuse, retry or replace an operation | `api.around(point)` | guardrails, token_estimate |
| be told that something happened | `api.on(point)` | backup |
| run in the background | the `runtime.services` table | backup |
| change how a part of agt works | `api.wrap_component(name, wrapper)` | signed_commits |
| change what has no name above | `api.patch`, `api.overlay` | token_estimate, clipboard_command |

`agt plugins points` lists the names there are.

## Things the examples do on purpose

- They import nothing of the TUI's that loads Textual or Rich: every plugin
  loads in the daemon as well. `tickets.py` changes rows it is handed instead.
- A missing setting raises in `activate`, so that `agt plugins list` says what is
  missing.
- What can block (a file copy) runs in a thread.
- They keep no state in the module: it is gone after a reload. `runtime.store`
  stays.
