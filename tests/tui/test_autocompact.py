"""CMD-12: ``/autocompact [auto|<tokens>]`` and the session's threshold.

The row is the *command and the recorded setting* only. The automatic trigger is
SESS-10, a separate row, so nothing here asserts that compaction happens — the
tests pin what a user can see and read back: the daemon's route, the client's
parsing, the TUI's notices, and ``/context``'s buffer agreeing with both.

Every test drives the real runtime through its socket (or the real service
against the real database), so a passing assertion means the capability is
there rather than that a mock agreed with itself.
"""

from __future__ import annotations

import pytest

from agt.exceptions import AgtError, ProtocolError
from agt.ipc.client import RuntimeClient
from agt.sessions.autocompact import AUTO, AutocompactService, parse_setting
from agt.tui.command_actions import (
    _autocompact_argument,
    _describe_autocompact,
    _name_autocompact,
)
from agt.turns.usage import context_report


@pytest.fixture()
async def client(runtime):
    runtime_client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await runtime_client.connect(client_kind="cli")
    yield runtime_client
    await runtime_client.close()


async def _session(runtime, name: str = "autocompact") -> str:
    return (await runtime.sessions.create(name))["id"]


def _notice(app) -> str:
    notice = app.state.notice
    return notice.message if notice is not None else ""


async def _open(app, pilot, session_id: str) -> None:
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()


# ── the route ───────────────────────────────────────────────────────────────


async def test_a_fresh_session_reads_auto(client, runtime):
    """No stored choice means ``auto``: the model's window × the config fraction."""
    session_id = await _session(runtime)

    reply = await client.request("session.autocompact", {"session_id": session_id})

    setting = reply["autocompact"]
    assert setting["value"] == AUTO
    assert setting["source"] == "model"
    assert setting["ceiling"] == runtime.config.model.context_window
    assert setting["tokens"] == int(
        runtime.config.model.context_window * runtime.config.model.autocompact_threshold
    )
    assert "previous" not in reply, "a read has no previous value to report"


async def test_setting_a_number_comes_back_as_the_sessions_own(client, runtime):
    session_id = await _session(runtime)

    reply = await client.request(
        "session.autocompact", {"session_id": session_id, "value": 150_000}
    )

    setting = reply["autocompact"]
    assert setting == {
        "value": 150_000,
        "tokens": 150_000,
        "floor": 1,
        "ceiling": runtime.config.model.context_window,
        "source": "session",
    }
    assert reply["previous"]["value"] == AUTO, "the reply names what it changed from"
    # Durable, not per-connection state: a second read sees the same number.
    again = await client.request("session.autocompact", {"session_id": session_id})
    assert again["autocompact"] == setting


async def test_auto_reverts_to_the_derived_window(client, runtime):
    session_id = await _session(runtime)
    await client.request("session.autocompact", {"session_id": session_id, "value": 120_000})

    reply = await client.request(
        "session.autocompact", {"session_id": session_id, "value": "auto"}
    )

    setting = reply["autocompact"]
    assert setting["value"] == AUTO
    assert setting["source"] == "model"
    assert reply["previous"]["value"] == 120_000
    assert setting["tokens"] == int(
        runtime.config.model.context_window * runtime.config.model.autocompact_threshold
    )


async def test_auto_is_absence_in_the_store(client, runtime):
    """``auto`` deletes the row, so a later ``/reload`` is followed, not frozen."""
    session_id = await _session(runtime)
    await client.request("session.autocompact", {"session_id": session_id, "value": 100_000})
    await client.request("session.autocompact", {"session_id": session_id, "value": "auto"})

    row = await runtime.db.fetch_one(
        "SELECT COUNT(*) AS n FROM settings_values WHERE scope = ? AND key = 'autocompact'",
        (f"session:{session_id}",),
    )
    assert int(row["n"]) == 0
    runtime.config.model.autocompact_threshold = 0.5
    try:
        report = await client.request("session.autocompact", {"session_id": session_id})
        assert report["autocompact"]["tokens"] == int(
            runtime.config.model.context_window * 0.5
        )
    finally:
        runtime.config.model.autocompact_threshold = 0.9


async def test_a_window_above_the_context_window_is_refused(client, runtime):
    """Refused, never clamped: a clamped threshold is one nobody asked for."""
    session_id = await _session(runtime)
    window = runtime.config.model.context_window

    with pytest.raises(AgtError) as caught:
        await client.request(
            "session.autocompact", {"session_id": session_id, "value": window + 1}
        )

    message = str(caught.value)
    assert str(window) in message
    assert "context window" in message
    # Nothing was written: the refusal must not leave a half-made setting.
    reply = await client.request("session.autocompact", {"session_id": session_id})
    assert reply["autocompact"]["value"] == AUTO


@pytest.mark.parametrize("value", ["enormous", 1.5, [150_000], {}, True])
async def test_a_non_number_is_refused(client, runtime, value):
    session_id = await _session(runtime)
    with pytest.raises(AgtError):
        await client.request("session.autocompact", {"session_id": session_id, "value": value})
    reply = await client.request("session.autocompact", {"session_id": session_id})
    assert reply["autocompact"]["value"] == AUTO


async def test_a_negative_or_zero_window_is_refused(runtime):
    session_id = await _session(runtime)
    for value in (0, -1):
        with pytest.raises(AgtError):
            await runtime.autocompact.set(session_id, value)
    assert (await runtime.autocompact.get(session_id))["value"] == AUTO


async def test_an_unknown_session_is_not_found(client):
    with pytest.raises(AgtError):
        await client.request("session.autocompact", {"session_id": "no-such-session"})


async def test_the_route_is_in_the_daemons_capability_list(client):
    methods = (await client.request("runtime.capabilities", {}))["methods"]
    assert "session.autocompact" in methods


async def test_a_setting_emits_an_event(client, runtime):
    """A second client learns about the change without polling for it."""
    session_id = await _session(runtime)
    await client.subscribe_events(["session.autocompact_changed"])
    await client.request("session.autocompact", {"session_id": session_id, "value": 90_000})
    events = await runtime.events_store.query(event_type="session.autocompact_changed")
    assert events["items"], "the change must be on the event log"
    assert events["items"][-1]["payload"]["value"] == 90_000


# ── the service itself ──────────────────────────────────────────────────────


def test_parse_setting_takes_only_auto_or_a_number():
    assert parse_setting("auto") == AUTO
    assert parse_setting(" AUTO ") == AUTO
    assert parse_setting(150_000) == 150_000
    for bad in ("150k", "1.5", "", None, [1]):
        with pytest.raises(ProtocolError):
            parse_setting(bad)


async def test_the_service_survives_a_fresh_instance(runtime):
    """The value is a row, not an in-memory field: a restart keeps the window."""
    session_id = await _session(runtime)
    await runtime.autocompact.set(session_id, 42_000)

    fresh = AutocompactService(runtime.db, lambda: runtime.config.model)
    assert (await fresh.get(session_id))["value"] == 42_000


# ── ``/context`` agrees with ``/autocompact`` ───────────────────────────────


async def test_context_report_uses_the_sessions_window(runtime):
    """``/context``'s buffer is the gap the session's threshold leaves."""
    session_id = await _session(runtime)
    window = runtime.config.model.context_window

    before = await context_report(runtime, session_id)
    assert before["autocompact_setting"]["value"] == AUTO
    assert before["buffer"] == window - before["autocompact_setting"]["tokens"]

    await runtime.autocompact.set(session_id, 150_000)
    after = await context_report(runtime, session_id)

    assert after["autocompact_setting"]["value"] == 150_000
    assert after["autocompact_setting"]["source"] == "session"
    assert after["buffer"] == window - 150_000, "the buffer follows the session, not the config"


async def test_context_report_falls_back_to_the_config(runtime):
    """A session that is gone still yields a report rather than an error."""
    report = await context_report(runtime, "no-such-session")
    assert report["autocompact_setting"]["source"] == "model"
    assert report["buffer"] >= 0


# ── the command ─────────────────────────────────────────────────────────────


async def test_autocompact_reports_the_current_setting(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-autocompact")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/autocompact")
    await pilot.pause()

    line = _notice(app)
    window = runtime.config.model.context_window
    assert line.startswith("autocompact: auto (")
    assert "tokens of a" in line
    assert "/autocompact 150k to change" in line
    assert str(window // 1000) in line.replace(",", ""), "the window is named in the answer"


async def test_the_hint_names_the_change_that_is_a_change(tui_app, runtime):
    """With a window set, ``/autocompact 150k`` would be a no-op, so it is not the hint."""
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-autocompact-hint")
    await _open(app, pilot, session_id)
    await app.run_slash_command("/autocompact 150k")
    await pilot.pause()

    await app.run_slash_command("/autocompact")
    await pilot.pause()

    line = _notice(app)
    assert line.startswith("autocompact: 150k tokens of a")
    assert "/autocompact auto" in line
    assert "/autocompact 150k to change" not in line


async def test_autocompact_sets_a_window_and_names_it(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-autocompact-set")
    await _open(app, pilot, session_id)

    await app.run_slash_command("/autocompact 150k")
    await pilot.pause()

    line = _notice(app)
    assert line.startswith("autocompact set to 150k tokens")
    assert "was auto" in line
    assert (await runtime.autocompact.get(session_id))["value"] == 150_000


async def test_autocompact_auto_reverts(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-autocompact-auto")
    await _open(app, pilot, session_id)
    await app.run_slash_command("/autocompact 100k")
    await pilot.pause()

    await app.run_slash_command("/autocompact auto")
    await pilot.pause()

    line = _notice(app)
    assert line.startswith("autocompact set to auto")
    assert "was 100k tokens" in line
    assert (await runtime.autocompact.get(session_id))["value"] == AUTO


@pytest.mark.parametrize("typed", ["lots", "150kk", "0", "-5", "1e6", "k"])
async def test_an_unparseable_argument_changes_nothing(tui_app, runtime, typed):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-autocompact-bad")
    await _open(app, pilot, session_id)

    await app.run_slash_command(f"/autocompact {typed}")
    await pilot.pause()

    line = _notice(app)
    assert "is not an auto-compact window" in line
    assert "/autocompact auto" in line, "the answer names what would work"
    assert (await runtime.autocompact.get(session_id))["value"] == AUTO


async def test_a_window_above_the_context_window_keeps_the_old_one(tui_app, runtime):
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-autocompact-over")
    await _open(app, pilot, session_id)
    await app.run_slash_command("/autocompact 100k")
    await pilot.pause()

    await app.run_slash_command("/autocompact 900k")
    await pilot.pause()

    line = _notice(app)
    assert "autocompact not set" in line
    assert "context window" in line
    assert (await runtime.autocompact.get(session_id))["value"] == 100_000


async def test_autocompact_answer_while_a_turn_runs(tui_app, runtime, monkeypatch):
    """CMD-51: setting a window touches no turn, so it answers at once."""
    app, pilot = tui_app
    session_id = await _session(runtime, "tui-autocompact-busy")
    await _open(app, pilot, session_id)
    monkeypatch.setattr(app, "turn_running", lambda: True)

    await app.run_slash_command("/autocompact 120k")
    await pilot.pause()

    assert _notice(app).startswith("autocompact set to 120k tokens")
    assert "waits for the running turn" not in _notice(app)


async def test_autocompact_with_no_session_says_so(tui_app):
    app, pilot = tui_app
    await pilot.pause()

    await app.run_slash_command("/autocompact")
    await pilot.pause()

    assert "no session open" in _notice(app)


# ── the parsing and the wording, as pure functions ──────────────────────────


@pytest.mark.parametrize(
    ("typed", "expected"),
    [
        ("auto", "auto"),
        ("AUTO", "auto"),
        ("150k", 150_000),
        ("150K", 150_000),
        ("1m", 1_000_000),
        ("1.5k", 1_500),
        ("150000", 150_000),
        (" 150 k ", 150_000),
    ],
)
def test_the_argument_parser_accepts_the_spellings_a_person_types(typed, expected):
    assert _autocompact_argument(typed) == expected


@pytest.mark.parametrize("typed", ["", "lots", "150kk", "k", "0", "-1", "1.5.5k"])
def test_the_argument_parser_refuses_the_rest(typed):
    assert _autocompact_argument(typed) is None


def test_the_description_names_the_value_tokens_and_window():
    setting = {"value": "auto", "tokens": 180_000, "ceiling": 200_000, "source": "model"}
    assert _describe_autocompact(setting) == "auto (180k tokens of a 200k window)"

    chosen = {"value": 150_000, "tokens": 150_000, "ceiling": 1_000_000, "source": "session"}
    assert _describe_autocompact(chosen) == "150k tokens of a 1m window"


def test_the_description_omits_a_window_it_does_not_have():
    setting = {"value": 150_000, "tokens": 150_000, "ceiling": 0, "source": "session"}
    assert _describe_autocompact(setting) == "150k tokens"


def test_the_previous_value_is_named_without_repeating_the_window():
    """A change notice is read once: ``was auto`` beats an echoed window."""
    setting = {"value": "auto", "tokens": 180_000, "ceiling": 200_000, "source": "model"}
    assert _name_autocompact(setting) == "auto"
    chosen = {"value": 150_000, "tokens": 150_000, "ceiling": 200_000, "source": "session"}
    assert _name_autocompact(chosen) == "150k tokens"
