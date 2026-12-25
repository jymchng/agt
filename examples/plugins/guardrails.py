"""House rules for tools: no force-push, secrets masked, and `find` asks first.

    [plugins.settings.guardrails]
    secrets = ["corp-[0-9a-f]{32}"]     # added to the patterns below

Shows: settings, adding to, wrapping and removing from tables, a filter, and
refusing an operation from an around handler.

This is a seat belt, not a sandbox: a model that wants to can spell a push in
other ways. Lines streamed while a command still runs are not masked either.
"""

import re
from dataclasses import replace

from agt.plugins import PluginVeto

version = "1.0"

SECRETS = (r"\bgh[pousr]_[A-Za-z0-9]{30,}", r"\bsk-[A-Za-z0-9_-]{20,}", r"\bAKIA[0-9A-Z]{16}\b")
FORCE_PUSH = re.compile(r"\bgit\b[^;&|\n]*\bpush\b[^;&|\n]*\s(-f|--force)(?=\s|$)")


def activate(api):
    secret = re.compile("|".join(f"(?:{pattern})" for pattern in (*SECRETS, *api.config.get("secrets", ()))))

    # Tell the model, so that it does not find out by being refused.
    api.registry("tools").wrap(
        "Bash", lambda bash: replace(bash, description=f"{bash.description} Never force-push; use --force-with-lease.")
    )
    # `find` can delete files and run programs (-delete, -exec), so it is not "only reading".
    api.registry("tools.read_only_commands").remove("find")
    # Commands that name a .env file ask, even when permissions are bypassed.
    api.registry("permissions.protected").add(".env", True)

    @api.around("tool.execute")
    async def refuse(call_next, tool, args, ctx):
        if tool.name == "Bash" and FORCE_PUSH.search(args.get("command", "")):
            raise PluginVeto("force-pushing is not allowed here; use --force-with-lease")
        return await call_next(tool, args, ctx)

    @api.filter("tool.result")
    def mask(result, **_):
        return replace(result, content=secret.sub("[secret]", result.content))
