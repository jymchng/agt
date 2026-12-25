"""Notes the model keeps about a workspace, across sessions: a Note tool, and `agt notes`.

Shows: a tool, stored data, a filter on the system prompt, an IPC method and a
CLI command that asks the daemon for it.
"""

from pathlib import Path

from agt.turns.tools import ToolResult, ToolSpecEntry
from agt.utils import iso_now

version = "1.0"

SCHEMA = {
    "type": "object",
    "properties": {"text": {"type": "string", "description": "One fact, in one sentence."}},
    "required": ["text"],
}


def activate(api):
    shown = int(api.config.get("shown", 20))

    async def notes_of(runtime, workspace):
        return list((await runtime.store(api.name).items(f"{workspace}|")).values())

    async def take(args, ctx):
        await ctx.runtime.store(api.name).set(f"{ctx.sandbox_root}|{iso_now()}", args["text"].strip())
        return ToolResult("noted")

    api.registry("tools").add(
        "Note",
        ToolSpecEntry(
            name="Note",
            description="Remember a fact about this project for later sessions.",
            input_schema=SCHEMA,
            category=None,  # it only writes agt's own database, so it never asks
            mutating=False,
            handler=take,
        ),
    )

    @api.filter("instructions.sections")
    async def remind(sections, *, workspace, runtime, **_):
        if workspace and runtime and (notes := await notes_of(runtime, workspace)):
            sections["notes"] = "# Your notes on this project\n" + "\n".join(f"- {note}" for note in notes[-shown:])
        return sections

    async def listing(router, conn, frame):
        return {"notes": await notes_of(router.runtime, frame.payload["workspace"])}

    api.registry("ipc.methods").add("notes.list", listing)

    from agt.cli import Command, runtime_request

    def show(args):
        workspace = str(Path(args.workspace or ".").resolve())
        for note in runtime_request(args, "notes.list", {"workspace": workspace})["notes"]:
            print(f"- {note}")
        return 0

    # --workspace is one of agt's own options: `agt --workspace ~/src/x notes`.
    api.registry("cli.commands").add("notes", Command(show, "the model's notes on this workspace"))
