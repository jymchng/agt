# Adding a seam (for agt's own code)

Every behaviour gets a named seam; `api.patch` is the safety net, not the plan.

| You have | Write |
| --- | --- |
| a dict or tuple something is looked up in | `TABLE = registry("area.table", {...}, "doc")` and read it **at use time**, never a copy made at import |
| a class agt instantiates | `build("area.part", Part, *args)` where it is constructed |
| a value about to be used | `points.apply("area.value", value, **context)` |
| an operation | `points.call("area.operation", self._operation, *args)` |
| a fact | `points.emit("area.happened", **context)` |

- Name points and tables `area.thing`, and declare points once at module level:
  `X = points.declare("area.thing", "filter", "one sentence")`.
- Use the `_async` variants wherever the caller is `async`, so handlers may await.
- Pass context as keywords. Adding a keyword later is compatible.
- Without a plugin, behaviour must not change.
- Do not add a per-delta or per-keystroke seam that does work when nobody
  listens; an unhandled point costs one dictionary lookup and nothing else.
- On a hot path ask `TABLE.layered(key)` (or `TABLE.layered()` for any key) and
  use your own value while it is false; `TABLE.own(key)` is agt's value, and
  `all_keys()`, `owners(key)` and `layers(key)` say who did what.
- `agt.plugins` must not import Textual, and the daemon must not either.
