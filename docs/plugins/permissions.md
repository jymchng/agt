# Plugins: permissions, modes, hooks, plans

A plugin is code you trust, so it may loosen what agt asks about. What it may
not do is loosen it by accident: a handler that **fails**, or gives no answer,
while a call is being judged refuses the call or leaves it to you.

## How a call is judged

1. `tool.args` ([tools.md](./tools.md)), then the `PreToolUse` hooks.
2. `permission.authorize`, around all that follows.
3. The mode's `decide`, then its other fields.
4. "Don't ask again" rules (`permission.grant_matches`).
5. The policy of the category (`permission.decide`): allow, deny, or ask you.

## Tables

| Table | Entries |
| --- | --- |
| `permissions.categories` | category -> `allow`, `deny` or `ask`; above the config file. A category that is not listed asks |
| `permission.modes` | name -> `PermissionMode` |
| `permission.mode_aliases` | another spelling, lower case -> mode |
| `permission.grant_scopes` | scope -> whether a rule reaches past its own session |
| `permissions.protected`, `tools.subjects` | see [turns.md](./turns.md) |
| `hooks` | any name -> `Hook`: a plugin's hooks, run after the configured ones |
| `hooks.events` | event -> when it fires; a config file may then use it |
| `hooks.types` | type -> `async (hook, data, *, workspace) -> HookOutcome`; `hook.options` is the configured table |
| `hooks.mode_names` | mode -> the word a hook payload calls it |
| `hooks.limits` | `context_chars`, `error_chars`, `timeout` |
| `todo.statuses` | states of a todo item; only the key counts |
| `plan.choices` | answer to a plan (`accept_edits`, `accept_manual`, `reject`) -> mode |
| `plan.placeholder_names` | session names that a plan's title replaces |

## Points

| Point | Kind | Handler |
| --- | --- | --- |
| `permission.authorize` | around, async | `(call_next, engine, session_id, agent, tool, args, mode)`: return `True` to run the call; **anything else refuses it**, so `return await call_next(...)` |
| `permission.decide` | around, async | `(call_next, request)` -> `allow`, `deny` or `ask`. If it fails you are asked, a `deny` stays, and `agt plugins list` shows the error |
| `permission.request` | around, async | `(call_next, manager, **request)` -> `{"status": "approved"}` or `{"status": "rejected", "note": ...}`: ask somewhere else |
| `permission.respond` | around, async | `(call_next, manager, request_id, approve, *, note, by)` |
| `permission.mode.set` | around, async | `(call_next, service, session_id, mode, *, by)` |
| `permission.grant` | around, async | `(call_next, service, *, session_id, scope, kind, pattern, ...)` |
| `permission.grant_matches` | around, async | `(call_next, service, *, session_id, kind, subject)` |
| `permission.subject_matches` | around | `(call_next, pattern, subject)` |
| `trust.check`, `trust.grant`, `trust.revoke` | around, async | `(call_next, service, workspace_path, ...)` |
| `trust.decide` | around, async | `(call_next, service, record_id, decision)` |
| `trust.external_imports` | around, async | `(call_next, service, workspace_path)` -> `approved`, `declined` or `pending`: may a project's instruction files load others from outside it. One that fails or answers anything else is `declined` |
| `trust.path` | around | `(call_next, workspace_path)`: the identity a workspace is trusted under |
| `hooks.load` | around | `(call_next, workspace, section)` -> `HookRegistry` |
| `hooks.match` | around | `(call_next, hook, subject)` |
| `hooks.payload` | filter | `(data, *, event)` |
| `hooks.run` | around, async | `(call_next, registry, event, data, *, workspace, subject)` -> list of outcomes |
| `question.ask`, `question.answer` | around, async | `(call_next, service, ...)` |
| `todos.replace` | around, async | `(call_next, service, session_id, items, *, owner_agent_id)` |
| `checkpoint.create`, `checkpoint.restore` | around, async | `(call_next, service, ...)` |
| `checkpoint.place` | around | `(call_next, workspace, path, *, resolved, existed)` -> the `Path` a rewind puts a file back to; raise `PathSafetyError` to skip it. One that fails skips it |
| `plan.approve` | around, async | `(call_next, engine, session_id, turn, agent, plan)` -> bool. agt's own also leaves plan mode; to approve without the dialog answer `permission.request` for category `plan` |
| `plan.decide` | around, async | `(call_next, runtime, session_id, *, approve, choice, by)` |
| `plan.file`, `plan.title` | around | `(call_next, config, session_id)`, `(call_next, plan)` |

## A mode

```python
from agt.sessions.parity import PermissionMode

def activate(api):
    def decide(tool, args, **context):
        if tool.category == "file_write" and str(args.get("file_path", "")).startswith("docs/"):
            return "allow"
        if tool.name == "Bash" and "git push" in args.get("command", ""):
            return "deny"
        return None          # the fields below and the usual rules

    api.registry("permission.modes").add("docs", PermissionMode(cycle=35, decide=decide))
```

`cycle` is the place in the Shift+Tab order (agt's own are 10 to 50). The fields
are `read_only`, `bypasses`, `allows` (categories), `denies_asks` and `guarded`
(left out of the cycle where bypassing is not allowed). `decide` sees every
call, read-only ones too, and the commands you type with `!` (as `Bash`); its
`"ask"` asks you whatever rules and policy say.
A session whose mode is gone because the plugin is falls back to `default`.

## A hook in Python

```python
from agt.hooks import Hook
from agt.plugins import PluginVeto

def no_force_push(data):
    if "push --force" in data["tool_input"].get("command", ""):
        raise PluginVeto("no force pushes")     # blocks; the model reads this

def activate(api):
    api.registry("hooks").add(
        "no-force-push",
        Hook("PreToolUse", "", matcher="Bash", type="python", run=no_force_push),
    )
```

`run(data)` gets its own copy of the payload and may be async. It returns
nothing, text to add as context, or a `HookOutcome`. When it raises, times out
or returns something else, `PreToolUse` blocks the call; after other events the
failure is shown and the turn goes on. (A configured *command* that exits with
anything but 2 does not block; that is unchanged.)
