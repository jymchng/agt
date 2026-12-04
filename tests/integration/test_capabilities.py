"""``runtime.capabilities``: the daemon states the routes it serves.

This exists because a TUI newer than its daemon silently degrades: the footer
asks for the session's permission mode, a pre-parity daemon refuses the request,
and the user sees a missing pill rather than a stale server.
"""

from __future__ import annotations

from agt import PROTOCOL_VERSION


async def test_the_daemon_reports_its_routes(client) -> None:
    reply = await client.request("runtime.capabilities", {})
    methods = set(reply["methods"])
    # The routes the Claude Code chrome is built on.
    assert {"session.mode", "turn.submit", "runtime.capabilities"} <= methods
    assert "runtime.hello" in methods
    assert reply["protocol_version"] == PROTOCOL_VERSION
    assert reply["version"]


async def test_the_report_is_sorted_and_has_no_duplicates(client) -> None:
    methods = (await client.request("runtime.capabilities", {}))["methods"]
    assert methods == sorted(methods)
    assert len(methods) == len(set(methods))


async def test_every_reported_route_is_dispatchable(client) -> None:
    """A route in the report must exist, or the report is worse than nothing."""
    from agt.exceptions import AgtError

    methods = (await client.request("runtime.capabilities", {}))["methods"]
    for method in methods:
        try:
            await client.request(method, {})
        except AgtError as exc:
            # Validation failures are fine; "unknown request type" is not.
            assert "unknown request type" not in str(exc), method
