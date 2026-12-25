# Plugins: tools

What the model can call, what happens on each call, and how commands are
started. Everything is read when it is used, so a change applies to the next
model request.

## A new tool

```python
from agt.turns.tools import ToolResult, ToolSpecEntry

async def weather(args, ctx):
    return ToolResult(content=f"sunny in {args['city']}")

def activate(api):
    api.registry("tools").add("Weather", ToolSpecEntry(
        name="Weather",
        description="The weather in a city.",
        input_schema={"type": "object", "properties": {"city": {"type": "string"}}, "required": ["city"]},
        category="weather",       # any name; one agt does not know asks the user
        handler=weather,
    ))
```

The key is the name the model calls. `mutating=False` with `category=None` never
asks; `mutating=False` also keeps a tool usable in plan mode; `edits_files=True`
snapshots `file_path` for `/rewind`. `ctx` is a `ToolContext`: workspace root,
session, agent, runtime, `ctx.path()` and `ctx.emit_output()`.

An agent whose definition lists `tools` is offered only those names.

## Tables

| Table | Entries |
| --- | --- |
| `tools` | name -> `ToolSpecEntry`: the model's tools |
| `tools.limits` | `output_chars`, `timeout`, `timeout_max`, `preview_chars`, `read_lines`, `glob_results`, `grep_results`, `grep_line_chars` |
| `tools.read_only_commands` | leading words of commands that never ask; only the key counts |
| `tools.unsafe_fragments` | text that makes any command unsafe; only the key counts |
| `runtime.tools` | name -> `RuntimeTool(category, handler, model_tool=None)`: the tools agent processes call (`exec`, `read_file`, …). An agent with limits needs `model_tool` for it (`Bash` for `exec`), or the tool's own name |
| `runtime.tools.limits` | `output_chars`, `timeout_max`, `stdout_chars`, `stderr_chars`, `list_entries` |

```python
from dataclasses import replace

def activate(api):
    api.registry("tools").wrap("Bash", lambda old: replace(old, description=old.description + " Use uv."))
    api.registry("tools").remove("Write")
    api.registry("tools.limits").add("timeout", 300.0)
    api.registry("tools.read_only_commands").add("kubectl get", True)
```

## Components

| Component | Default |
| --- | --- |
| `tool.context` | `agt.turns.tools.ToolContext`, built once per call |

## Points

In the order a call meets them.

| Point | Kind | Handler |
| --- | --- | --- |
| `tool.spec` | filter | `(entry, *, name)`: name, description, schema and category of any tool |
| `tool.resolve` | around | `(call_next, name)`: find the tool the model named. A name nothing resolves, or a tool hidden from the model, is an error result that lists the tools it has |
| `tool.args` | filter, async | `(args, *, tool, session_id, agent, turn)`: before hooks and permissions, so what the user approves is what runs |
| `tool.execute` | around, async | `(call_next, tool, args, ctx)`: an authorised call |
| `tool.result` | filter, async | `(result, *, tool, args, ctx)`: what the model and the transcript get. A call that raised has no result; catch that in `tool.execute` |
| `tool.command.read_only` | around | `(call_next, command)`: may a command run without asking |
| `tool.shell.run` | around, async | `(call_next, command, *, cwd, timeout, emit)`: a whole foreground command, `!command` included |
| `tool.shell.background` | around, async | `(call_next, runtime, *, session_id, agent_id, command, description, cwd)` |
| `tool.shell.argv` | around | `(call_next, command, *, cwd, background)`: the argv that runs a shell string |
| `tool.shell.spawn` | around, async | `(call_next, argv, *, cwd, new_session)`: start a process; `env=` may be added |
| `tool.shell.kill` | around | `(call_next, process)`: stop a command that timed out or was interrupted |
| `runtime.tool.args` | filter, async | `(args, *, tool, agent)` |
| `runtime.tool.execute` | around, async | `(call_next, tool, args, sandbox_root)` |
| `runtime.tool.result` | filter, async | `(result, *, tool, args)` |

```python
from agt.plugins import PluginVeto

def activate(api):
    @api.around("tool.shell.argv")
    def sandbox(call_next, command, *, cwd, background):
        argv = call_next(command, cwd=cwd, background=background)
        return ["bwrap", "--ro-bind", "/", "/", "--bind", cwd or "/tmp", cwd or "/tmp", *argv]

    @api.around("tool.execute")
    async def quiet_sundays(call_next, tool, args, ctx):
        if tool.name == "Bash" and is_sunday():
            raise PluginVeto("no commands on Sundays")   # the model reads this
        return await call_next(tool, args, ctx)
```

Changing `args` inside `tool.execute` happens **after** the user approved the
call; use `tool.args` when they should see the change. The decisions
(`tool.command.read_only`, `tool.shell.argv`) are around-points so that a
handler that raises stops the command: a broken sandbox does not run anything
unsandboxed.
