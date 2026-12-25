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
- Write the name out where the seam is declared, and give it a doc. Then run
  `agt --no-plugins plugins points --markdown > docs/plugins/reference.md` in
  your checkout; `tests/unit/test_plugins_reference.py` fails until you do.
- Use the `_async` variants wherever the caller is `async`, so handlers may await.
- Pass context as keywords. Adding a keyword later is compatible.
- Without a plugin, behaviour must not change.
- Do not add a per-delta or per-keystroke seam that does work when nobody
  listens; an unhandled point costs one dictionary lookup and nothing else.
- On a hot path, and in code that draws, ask `points.has(...)` or
  `TABLE.layered(key)` (`TABLE.layered()` for any key) first and use your own
  value while it is false. Keep what a table works out to (an order, a parsed
  colour) until its `on_change`; `tests/unit/test_plugins_fast_path.py` counts
  the calls. `TABLE.own(key)` is agt's value, and `all_keys()`, `owners(key)`
  and `layers(key)` say who did what.
- `agt.plugins` must not import Textual, and the daemon must not either.
- An around handler's error is the operation's. To treat it differently, catch
  it and ask `points.raised_by(exc, "area.operation")`: the plugin's name, or
  None when the operation itself raised it. `points.report(name,
  "area.operation", exc)` puts it in `agt plugins list`. Use
  `points.call_checked("area.operation", check, fn, *args)` when a wrong answer
  must count as that handler's error too.
