# TUI commands and completion

Slash commands, the `/` and `@` menus, command files, and the small helpers of
the prompt. All of this runs in the TUI process, except the `tui.templates.*`
points, which also run in the daemon: it reads the command files for the menu.

`agt.tui.commands`, `agt.tui.mentions` and `agt.tui.templates` do not load
Textual, so a plugin may import from them at its top level.

## Tables

| Registry | Entry |
| --- | --- |
| `tui.commands` | name → a command (below) |
| `tui.mention_sources` | name → `source(query, context)`: what `@` offers. agt's are `agents`, `definitions`, `files` |
| `tui.completion_sources` | name → `source(text, cursor, composer)`: a popup with its own trigger |
| `tui.completion.limits` | `mentions`, `emoji` (rows), `emoji_query` (characters that open the emoji popup), `walk` (files looked at when the daemon cannot list them) |
| `tui.emoji` | shortcode → character |

### Commands

A command is a mapping with these fields, an `agt.tui.commands.Command`, or just
a function:

| Field | Meaning |
| --- | --- |
| `run` | `run(actions, argument)`, sync or async. A string it returns is shown as the notice |
| `description` | the menu's text; the handler's docstring when omitted |
| `argument_hint` | the dim text after the completed name |
| `aliases` | other names, which work but are not listed |
| `immediate` | runs during a turn. Without it the command waits, and says so |
| `page` | with no `run`: the page to open |
| `listed` | `False` hides it from the menu, `/help` and the palette |
| `unavailable` | with no `run`: the reason it cannot work |

A name is letters, digits, `-` and `_`, in lower case. `actions` has `app`,
`client` (`await client.request(method, payload)`), `session_id`,
`say(message, severity)` and `await submit(prompt)`, which sends a turn.

```python
def activate(api):
    commands = api.registry("tui.commands")

    async def standup(actions, argument):
        """Summarise yesterday"""
        await actions.submit(f"Summarise the commits since yesterday. {argument}")

    commands.add("standup", {"run": standup, "argument_hint": "[focus]", "aliases": ["su"]})
    commands.remove("radio")
```

Wrapping a built-in keeps the rest of it:

```python
from dataclasses import replace

def activate(api):
    def confirm(old):
        async def run(actions, argument):
            if argument != "yes":
                return "/clear yes to clear"
            await old.run(actions, argument)
        return replace(old, run=run)

    api.registry("tui.commands").wrap("clear", confirm)
```

`run` is `None` for a command that only opens a page (`/tasks`) or that agt cannot
do (`/radio`); give those a `run` and they work.

### Completion

A mention source returns `agt.tui.mentions.Mention` rows, mappings of its fields
(`insert`, `label`, `kind`, `detail`, `marker`), or plain names. `context` has
`agents`, `definitions`, `files` and `composer`. Sources run on each keystroke of
a mention and must not block: fetch in the background, keep the answer, and call
`context.composer.refresh_menu()`. `context.composer` is `None` when agt only
asks whether a name at the start of a sent prompt is one the source knows.

```python
def activate(api):
    tickets = ["OPS-1", "OPS-2"]
    api.registry("tui.mention_sources").add(
        "tickets", lambda query, context: [t for t in tickets if t.lower().startswith(query.lower())]
    )

    def branches(text, cursor, composer):          # typed as  ~name
        start = text.rfind("~", 0, cursor)
        if start < 0 or " " in text[start:cursor]:
            return None
        return start, [{"insert": name, "label": name, "kind": "branch"} for name in ("main", "dev")]

    api.registry("tui.completion_sources").add("branches", branches)
```

## Components

| Name | What |
| --- | --- |
| `tui.command_actions` | the object handlers receive; built for each command. agt's handlers are its `_do_<name>` methods |
| `tui.plugins_dialog` | the `/plugin` dialog |

## Points

| Point | Kind | Value and context |
| --- | --- | --- |
| `tui.command.run` | around | `(call_next, app, text)`; async; every command, `text` being `/name argument`. Raise `PluginVeto("why")` to refuse |
| `tui.commands.suggestions` | filter | the `/` menu's rows; `prefix`, `custom` |
| `tui.palette.entries` | filter | the palette's `(command, label)` pairs |
| `tui.templates.directories` | filter | `(directory, source)` pairs; `workspace` |
| `tui.templates.loaded` | filter | the `TemplateSet`; `workspace` |
| `tui.templates.prompt` | filter | a command file's expanded prompt; `template`, `argument` |
| `tui.files.rank` | around | `(call_next, entries, query)` → `FileMatch` rows, best first |
| `tui.files.walk` | around | `(call_next, root)` → paths, when no daemon lists the workspace |
| `tui.mention.route` | around | `(call_next, text, agents)` → `(agent id or None, text)` |
| `tui.mention.references` | filter | the `{"path", "kind"}` files a prompt references; `text`, `entries`, `agents` |
| `tui.spellcheck` | around | `(call_next, text, *, preferred)` → `(start, end)` offsets |
| `tui.prompt.placeholder` | filter | the empty prompt's text; `shell_mode`, `index`, `enabled` |
| `tui.prompt.ghost` | filter | the dim continuation Tab accepts; `draft`, `last_prompt`, `enabled` |
| `tui.export.text` | filter | the markdown `/export` writes; `session`, `messages`, `target` |
| `tui.doctor.checks` | filter | the strings `/doctor` reports; `actions`; may be async |
| `tui.debug.fields` | filter | the fields `/debug` reports, by name; `actions` |

```python
from agt.plugins import PluginVeto

def activate(api):
    @api.around("tui.command.run")
    async def no_exit_on_friday(call_next, app, text):
        if text.startswith("/exit"):
            raise PluginVeto("one more thing first")
        await call_next(app, text)
```

## `/plugin` and `/reload-plugins`

`/plugin` lists every plugin with its state, version and errors, in the TUI and in
the daemon. `/reload-plugins` (or `/plugin reload`) reads the files again in both,
names the parts that still need a restart, and opens the list when a plugin fails.
When the daemon cannot reload its plugins the notice says why, and only the TUI's
are reloaded.
