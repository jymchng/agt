"""Ticket numbers are links, and `/ticket OPS-12` starts work on one.

    [plugins.settings.tickets]
    url = "https://tracker.example.com/browse/{id}"

Shows: a slash command, and changing how the transcript is drawn. It imports
nothing of the TUI's, because plugins load in the daemon too.
"""

import re

version = "1.0"

TICKET = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")


def activate(api):
    url = api.config.get("url", "https://tracker.example.com/browse/{id}")

    async def ticket(actions, argument):
        """Work on a ticket"""
        name, _, wish = argument.partition(" ")
        if not TICKET.fullmatch(name):
            return "usage: /ticket OPS-12 [what to do]"
        if not actions.session_id:
            return "open a session first"
        await actions.submit(f"Work on ticket {name} ({url.format(id=name)}). {wish}".strip())
        return None

    api.registry("tui.commands").add("ticket", {"run": ticket, "argument_hint": "<id> [what to do]"})

    @api.filter("tui.row.lines")
    def link(rows, *, entry, **_):
        if entry.kind not in ("user", "agent"):
            return None  # unchanged
        linked = [row.copy() for row in rows]
        for row in linked:
            row.highlight_regex(TICKET, lambda name: f"underline link {url.format(id=name)}")
        return linked
