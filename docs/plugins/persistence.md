# Stored data

The daemon owns one SQLite database, `runtime.db`. A plugin in another process
(the TUI) reaches its data by adding an [IPC method](./ipc.md).

## Keys and values

```python
def activate(api):
    async def count(runtime):
        store = runtime.store(api.name)
        await store.set("starts", await store.get("starts", 0) + 1)
    api.registry("runtime.services").add("count-starts", count)
```

`runtime.store(name)` has `get(key, default)`, `set(key, value)`, `delete(key)`,
`items(prefix)` and `clear()`, all `async`. A value is anything JSON can hold.
Names are kept apart, and the data stays when the plugin is unloaded.

## Your own tables

```python
def activate(api):
    api.registry("db.migrations").add(api.name, [
        ("0001_init", "CREATE TABLE notes_note (id TEXT PRIMARY KEY, session_id TEXT, body TEXT)"),
        ("0002_index", "CREATE INDEX notes_by_session ON notes_note (session_id)"),
    ])
```

- Versions are yours: they are recorded per plugin in `plugin_migrations`, apart
  from agt's `schema_migrations`. Append to the list; never change an entry that
  has shipped.
- Prefix table and index names with the plugin's name. They share the database
  with agt's, and agt does not check.
- They run after agt's migrations, and again after `plugins.reload`, before the
  plugin's services start. Each one is a single transaction. If one fails it is
  undone and recorded against the plugin, whose later ones wait; the daemon
  starts anyway.
- A script is split at every `;`. Give a list of statements when one contains a
  semicolon (a trigger, a string).

## Tables and components

| Table | Entries |
| --- | --- |
| `db.migrations` | plugin name -> `[(version, script), …]` |
| `db.pragmas` | pragma -> value, set in order on a new connection |

Repositories and stores are components, `runtime.<name>`: `events_repo`,
`agents_repo`, `sessions_repo`, `tasks_repo`, `processes_repo`,
`permissions_repo`, `workspaces_repo`, `broker_repo`, `conversations`,
`turn_store`, `items`. So are `runtime.db`, `runtime.migrator` and
`runtime.plugin_store`.

## Points

All are async.

| Point | Kind | Arguments or context |
| --- | --- | --- |
| `db.migrate` | around | `(database)` -> versions applied; the database opens inside |
| `db.connected` | event | `database`, `connection` (aiosqlite), before any query |
| `db.write` | around | `([(sql, params), …])`, one transaction |
| `db.read` | around | `(sql, params, one)` -> list of dicts; with `one`, at most the first row is used |

`db.read` and `db.write` run for every query: keep handlers cheap, and do not
query the same database inside a `db.write` handler without excluding your own
statements.

```python
import sqlite3

def activate(api):
    @api.around("db.migrate")
    async def backup_first(call_next, database):
        if database.path.exists():
            with sqlite3.connect(database.path) as now, sqlite3.connect(f"{database.path}.before") as copy:
                now.backup(copy)
        return await call_next(database)
```
