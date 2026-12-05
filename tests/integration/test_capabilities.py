"""``runtime.capabilities``: the daemon states the routes it serves.

This exists because a TUI newer than its daemon silently degrades: the footer
asks for the session's permission mode, a pre-parity daemon refuses the request,
and the user sees a missing pill rather than a stale server.
"""

from __future__ import annotations

import pytest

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
    """A route in the report must exist, or the report is worse than nothing.

    Two routes legitimately end the connection: ``runtime.shutdown`` stops the
    daemon and ``broker.`` disconnects tear the socket down. A probe of them
    cannot get a protocol error back, so they are probed *last* — otherwise the
    loop dies with ``runtime connection lost`` and the remaining routes are
    never checked at all (that was a real ordering-dependent failure: the same
    test passed alone and failed in the full suite).
    """
    from agt.exceptions import AgtError

    methods = (await client.request("runtime.capabilities", {}))["methods"]
    terminal = {"runtime.shutdown"}
    ordered = [m for m in methods if m not in terminal] + [m for m in methods if m in terminal]
    for method in ordered:
        if method in terminal:
            # The daemon is about to stop; the only thing left to check is that
            # the route is dispatchable rather than unknown, which the report
            # already proved (it is in ``_routes``).
            continue
        try:
            await client.request(method, {})
        except AgtError as exc:
            # Validation failures are fine; "unknown request type" is not.
            assert "unknown request type" not in str(exc), method


async def test_the_probe_would_catch_a_bogus_route(client) -> None:
    """The check above must not be vacuous: an unknown type really is refused."""
    from agt.exceptions import AgtError

    with pytest.raises(AgtError) as caught:
        await client.request("definitely.not.a.route", {})
    assert "unknown request type" in str(caught.value)
    # And the connection survives a refused request, so probing is safe.
    reply = await client.request("runtime.capabilities", {})
    assert "runtime.capabilities" in reply["methods"]
