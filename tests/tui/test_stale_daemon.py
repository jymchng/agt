"""A TUI newer than its daemon must say so, not draw a silently empty footer.

The user-visible bug this pins: the footer asks the daemon for the session's
permission mode. A daemon started before the parity work answers
``unknown request type 'session.mode'``, the footer therefore shows no mode
pill, and that reads as "the new footer never rendered" rather than "your
daemon is seven hours old". ``runtime.capabilities`` makes the difference
reportable.
"""

from __future__ import annotations

import pytest

from agt.tui.app import PARITY_METHODS
from agt.tui.runtime_client import TuiRuntimeClient
from tests.fixtures.conftest import wait_for


class _FakeClient:
    """A stand-in ``RuntimeClient`` that answers ``runtime.capabilities``."""

    def __init__(self, reply, *, raises: Exception | None = None) -> None:
        self.reply = reply
        self.raises = raises
        self.requests: list[str] = []

    async def request(self, request_type: str, payload=None, timeout: float = 30.0):
        _ = payload, timeout
        self.requests.append(request_type)
        if self.raises is not None:
            raise self.raises
        return self.reply


async def test_capabilities_are_read_as_a_set_of_methods() -> None:
    client = TuiRuntimeClient("unused", on_event=lambda _event: None)
    methods = await client._read_capabilities(
        _FakeClient({"methods": ["session.mode", "turn.submit", "runtime.capabilities"]})
    )
    assert methods == {"session.mode", "turn.submit", "runtime.capabilities"}


async def test_a_daemon_that_cannot_answer_reports_an_empty_set() -> None:
    """A pre-parity daemon has no such route; that is the signal, not an error."""
    client = TuiRuntimeClient("unused", on_event=lambda _event: None)
    methods = await client._read_capabilities(_FakeClient(None, raises=RuntimeError("nope")))
    assert methods == set()


def test_missing_methods_names_the_routes_a_stale_daemon_lacks() -> None:
    client = TuiRuntimeClient("unused", on_event=lambda _event: None)
    client.methods = {"runtime.hello", "runtime.status"}
    assert client.missing_methods(PARITY_METHODS) == list(PARITY_METHODS)


def test_a_current_daemon_has_nothing_missing() -> None:
    client = TuiRuntimeClient("unused", on_event=lambda _event: None)
    client.methods = set(PARITY_METHODS) | {"runtime.hello"}
    assert client.missing_methods(PARITY_METHODS) == []


def test_an_unreported_daemon_never_produces_a_warning() -> None:
    """No answer is not evidence: never warn on a guess."""
    client = TuiRuntimeClient("unused", on_event=lambda _event: None)
    assert client.methods is None
    assert client.missing_methods(PARITY_METHODS) == []
    assert client.supports("session.mode") is True


def test_supports_is_true_for_a_reported_route_and_false_for_an_absent_one() -> None:
    client = TuiRuntimeClient("unused", on_event=lambda _event: None)
    client.methods = {"session.mode"}
    assert client.supports("session.mode") is True
    assert client.supports("turn.submit") is False


def test_parity_methods_are_the_ones_the_claude_code_chrome_needs() -> None:
    assert "session.mode" in PARITY_METHODS
    assert "runtime.capabilities" in PARITY_METHODS


@pytest.mark.parametrize("method", PARITY_METHODS)
def test_a_daemon_lacking_any_parity_method_is_reported(method: str) -> None:
    client = TuiRuntimeClient("unused", on_event=lambda _event: None)
    client.methods = set(PARITY_METHODS) - {method}
    assert client.missing_methods(PARITY_METHODS) == [method]


async def test_a_current_daemon_raises_no_notice(tui_app) -> None:
    """The fixture runs a daemon from this tree, so the warning stays quiet."""
    app, pilot = tui_app
    await pilot.pause()
    await wait_for(lambda: app.runtime.connected, timeout=10)
    assert app.runtime.missing_methods(PARITY_METHODS) == []
    notice = app.state.notice
    text = "" if notice is None else str(notice.message)
    assert "older than the TUI" not in text


async def test_the_notice_names_the_missing_route_and_the_fix(tui_app, monkeypatch) -> None:
    """A stale daemon produces one warning that says how to fix it."""
    app, pilot = tui_app
    await pilot.pause()
    await wait_for(lambda: app.runtime.connected, timeout=10)
    # Pretend the daemon answered without the parity routes, which is exactly
    # what a daemon started before them does.
    monkeypatch.setattr(app.runtime, "methods", {"runtime.hello", "runtime.status"})
    app._warn_if_stale_daemon()
    await pilot.pause()
    notice = app.state.notice
    assert notice is not None
    warning = str(notice.message)
    assert "older than the TUI" in warning
    assert "session.mode" in warning
    assert "agt stop && agt daemon" in warning
