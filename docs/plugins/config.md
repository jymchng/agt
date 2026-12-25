# Configuration and paths

## Your own settings

Two ways, by how much checking you want:

- `[plugins.settings.<name>]` arrives as the plain dict `api.config`.
- A typed table of your own: declare a pydantic model for it.

```python
from pydantic import BaseModel, Field

class Weather(BaseModel):
    city: str = "Oslo"
    days: int = Field(default=3, ge=1)

def activate(api):
    api.registry("config.sections").add("weather", Weather)          # [weather]
    api.registry("config.writable_tables").add("weather", True)      # config.set may write it

    @api.on("runtime.ready")
    def show(runtime, **_):
        api.log.info("forecast for %s", runtime.config.section("weather").city)
```

A mistake in the table is reported with the file, like one in agt's own tables.
`config.section(name)` reads agt's tables too. Read it when you need the value:
`config.reload` replaces the section.

To add a field to one of agt's tables, register a subclass under its name:

```python
def activate(api):
    def extended(Ui):
        class MyUi(Ui):
            sparkle: bool = False
        return MyUi
    api.registry("config.sections").wrap("ui", extended)             # config.ui.sparkle
```

A core table is typed when the file is read, so after `plugins.reload` a changed
subclass takes effect at the next `config.reload`.

## Tables

| Table | Entries |
| --- | --- |
| `config.sections` | config.toml table -> pydantic model |
| `config.writable_tables` | tables `config.set` may write (the keys) |
| `config.live_sections`, `config.deferred_sections` | agt's tables a reload applies at once, or to what starts afterwards; a plugin's own are always live |

## Points

| Point | Kind | Arguments or context |
| --- | --- | --- |
| `config.raw` | filter | the parsed file before validation, `{}` without one; `path` |
| `config.loaded` | filter | the validated `AgtConfig`; `path` |
| `config.default_toml` | filter | the sample file `agt config` prints |
| `config.write` | around | `(table, name, value, path)` -> `Path` |
| `config.reload`, `config.set` | around, async | see [ipc.md](./ipc.md) |
| `config.path` | filter | a `Path`; `name` is `config_file`, `data_dir` or `runtime_dir` |
| `clock.now` | filter | the time agt stamps things with. Do not call `iso_now` in it |
| `ids.new` | around | `(prefix)` -> identifier |

`[plugins]` itself is read before any plugin runs, so these points cannot change
which plugins load. The same goes for `config.path`: plugins are looked for next
to the original config file. The database, sockets and logs follow `data_dir` and
`runtime_dir` only where the file does not name a path.

```python
import os

def activate(api):
    @api.filter("config.raw")
    def key_from_env(table, **_):
        model = {**table.get("model", {}), "api_key": os.environ.get("MY_KEY")}
        return {**table, "model": model}
```
