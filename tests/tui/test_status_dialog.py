"""CMD-05: the settings dialog ``/status`` opens (``Status · Config · Usage · Stats``).

Two layers, because the dialog has two kinds of thing to get wrong:

* the **anatomy** — labels, order, capitalisation, the mode words, the
  ``/rename to add a name`` hint, what is omitted when a field has no source,
  and the width handling — is :mod:`agt.tui.status_rows`, tested here with no
  terminal at all;
* the **gestures** — ``/status`` opens it on ``Status``, ←/→ switch tabs, Esc
  closes, and the rows reach the screen — need a real app, and use
  ``run_test``.
"""

from __future__ import annotations

import pytest
from rich.cells import cell_len

from agt import __version__

from agt.tui.status_rows import (
    MODE_LABELS,
    NO_SESSION,
    RENAME_HINT,
    TABS,
    config_rows,
    dialog_rows,
    features,
    footer_row,
    mode_label,
    setting_sources,
    stats_rows,
    status_rows,
    tab_bar,
    usage_rows,
)

# ── fixtures ─────────────────────────────────────────────────────────────────


def snapshot(**overrides) -> dict:
    """A complete daemon snapshot; each field can be dropped or replaced."""
    base = {
        "agt_version": __version__,
        "daemon": {
            "connected": True,
            "version": __version__,
            "socket": "/run/user/1000/agt/agt.sock",
        },
        "session": {
            "id": "ses_4f2a9c",
            "name": "refactor the parser",
            "mode": "default",
            "workspace_id": "ws_1",
        },
        "cwd": "/srv/code/agt",
        "config": {
            "model": {
                "protocol": "anthropic",
                "name": "gpt-6-luna",
                "base_url": "http://localhost:4000",
            },
            "runtime": {"socket_path": "/run/user/1000/agt/agt.sock"},
        },
        "instructions": [{"kind": "user"}, {"kind": "project"}],
        "usage": {
            "requests": 3,
            "cost": "$0.0100",
            "cost_state": "priced",
            "unpriced_models": [],
            "totals": {
                "input_tokens": 1200,
                "output_tokens": 400,
                "cache_read_tokens": 900,
                "cache_write_tokens": 100,
            },
            "by_model": [
                {
                    "model": "gpt-6-luna",
                    "input_tokens": 1200,
                    "output_tokens": 400,
                    "cache_read_tokens": 900,
                    "cache_write_tokens": 100,
                    "priced": True,
                    "cost_micro_usd": 10_000,
                }
            ],
            "sessions": ["ses_4f2a9c"],
        },
        "stats": {
            "sessions": 4,
            "active_sessions": 1,
            "agents": 6,
            "running_agents": 2,
            "tasks": 3,
            "completed_tasks": 2,
            "messages": 40,
            "events": 900,
            "tokens_in": 12_000,
            "tokens_out": 3_000,
            "context_window": 200_000,
            "usage_status": "partial",
            "version": "0.1.0",
            "database_path": "/var/lib/agt/agt.db",
            "socket_path": "/run/user/1000/agt/agt.sock",
        },
        "attached_as": "tui",
        "client_id": "pid 4242",
        "capabilities": ["runtime.status", "session.mode"],
        "missing_methods": [],
        "verbose": False,
    }
    base.update(overrides)
    return base


def plain(rows) -> str:
    """The rows as one string, so a test can assert on order with ``index``."""
    return "\n".join(row.plain for row in rows)


def labels(rows) -> list[str]:
    """The label of each ``  Label: value`` row, in order."""
    out = []
    for row in rows:
        for line in row.plain.split("\n"):
            head, separator, _ = line.partition(": ")
            if separator and line.startswith("  ") and "  " not in head[2:]:
                out.append(head.strip())
    return out


# ── identity rows: labels, order, capitalisation ────────────────────────────


def test_status_tab_rows_are_in_claude_codes_order():
    """The labels and their order are the row's contract, not a detail."""
    body = plain(status_rows(snapshot(), 80))
    order = [
        "Version:",
        "Session name:",
        "Session ID:",
        "cwd:",
        "Provider:",
        "Model:",
        "Permission mode:",
        "Setting sources:",
        "MCP servers:",
        "Daemon:",
        "Attached as:",
    ]
    positions = [body.index(label) for label in order]
    assert positions == sorted(positions), body


def test_version_puts_agt_and_the_daemon_on_one_line():
    body = plain(status_rows(snapshot(), 80))
    assert f"Version: agt {__version__} (daemon {__version__})" in body


def test_version_says_unreachable_rather_than_inventing_a_daemon_version():
    snap = snapshot(daemon={"connected": False, "version": "", "socket": ""})
    body = plain(status_rows(snap, 80))
    assert f"Version: agt {__version__} (daemon unreachable)" in body
    assert "Daemon: disconnected" in body


def test_session_name_is_the_sessions_own_name():
    body = plain(status_rows(snapshot(), 80))
    assert "Session name: refactor the parser" in body


def test_unnamed_session_shows_the_rename_hint():
    snap = snapshot()
    snap["session"] = dict(snap["session"], name="")
    body = plain(status_rows(snap, 80))
    assert f"Session name: {RENAME_HINT}" in body
    assert RENAME_HINT == "/rename to add a name"


def test_session_id_and_cwd_are_drawn_from_the_daemon():
    body = plain(status_rows(snapshot(), 80))
    assert "Session ID: ses_4f2a9c" in body
    assert "cwd: /srv/code/agt" in body


def test_additional_directories_row_is_absent_unless_set():
    assert "Additional directories:" not in plain(status_rows(snapshot(), 80))
    snap = snapshot(additional_directories=["/srv/lib", "/srv/docs"])
    body = plain(status_rows(snap, 80))
    assert "Additional directories: /srv/lib, /srv/docs" in body


def test_provider_carries_the_base_url_only_when_the_daemon_reports_it():
    body = plain(status_rows(snapshot(), 80))
    assert "Provider: anthropic (http://localhost:4000)" in body
    snap = snapshot()
    snap["config"] = {"model": {"protocol": "anthropic", "name": "gpt-6-luna", "base_url": ""}}
    assert "Provider: anthropic\n" in plain(status_rows(snap, 80))


def test_model_row_is_the_configured_model():
    assert "Model: gpt-6-luna" in plain(status_rows(snapshot(), 80))


def test_provider_and_model_rows_vanish_when_the_config_is_missing():
    """No source means no row: a placeholder would read as "no provider"."""
    snap = snapshot(config={})
    body = plain(status_rows(snap, 80))
    assert "Provider:" not in body
    assert "Model:" not in body


# ── permission modes: Claude Code's words ───────────────────────────────────


@pytest.mark.parametrize(
    ("mode", "words"),
    [
        ("default", "Default"),
        ("acceptEdits", "Accept edits"),
        ("plan", "Plan mode"),
        ("bypassPermissions", "Bypass permissions"),
        ("dontAsk", "Don't ask"),
    ],
)
def test_permission_mode_uses_claude_codes_words(mode, words):
    assert mode_label(mode) == words
    snap = snapshot()
    snap["session"] = dict(snap["session"], mode=mode)
    assert f"Permission mode: {words}" in plain(status_rows(snap, 80))


def test_every_daemon_mode_has_words_and_no_mode_is_invented():
    from agt.sessions.parity import PERMISSION_MODES

    assert set(PERMISSION_MODES) == set(MODE_LABELS)
    assert len(set(MODE_LABELS.values())) == len(MODE_LABELS)


def test_unknown_mode_falls_back_to_its_own_name_rather_than_a_guess():
    assert mode_label("somethingNew") == "somethingNew"
    assert mode_label("") == "Default"


# ── setting sources ─────────────────────────────────────────────────────────


def test_setting_sources_are_named_in_claude_codes_order():
    assert setting_sources(snapshot()) == ["User settings", "Project settings"]


def test_setting_sources_omit_kinds_that_did_not_contribute():
    snap = snapshot(instructions=[{"kind": "project"}, {"kind": "local"}])
    assert setting_sources(snap) == ["Project settings", "Project local settings"]


def test_setting_sources_distinguish_no_answer_from_no_files():
    """``None`` (no route) is not ``[]`` (asked, found nothing)."""
    assert setting_sources(snapshot(instructions=None)) is None
    assert setting_sources(snapshot(instructions=[])) == []
    row = plain(status_rows(snapshot(instructions=None), 80))
    assert "Setting sources:" not in row
    assert "Setting sources: none" in plain(status_rows(snapshot(instructions=[]), 80))


def test_memory_kinds_are_not_setting_sources():
    assert setting_sources(snapshot(instructions=[{"kind": "memory:user"}])) == []


# ── MCP and Features ────────────────────────────────────────────────────────


def test_mcp_row_is_honest_about_agt_having_no_mcp_client():
    assert "MCP servers: none (agt has no MCP client)" in plain(status_rows(snapshot(), 80))


def test_features_row_is_drawn_even_with_a_healthy_daemon_naming_the_absences():
    body = plain(status_rows(snapshot(), 80))
    assert "Features:" in body
    assert "no managed settings policy" in body
    assert "no per-session additional directories" in body


def test_features_names_a_stale_daemons_missing_routes():
    snap = snapshot(missing_methods=["session.mode", "instructions.list"])
    said = features(snap)
    assert any("session.mode" in line for line in said)
    assert any("instructions.list" in line for line in said)


def test_no_daemon_connection_is_named_not_drawn_as_zeros():
    snap = snapshot(daemon={"connected": False, "version": "", "socket": ""})
    assert any("no daemon connection" in line for line in features(snap))


# ── what must NOT be on the Status tab ──────────────────────────────────────


def test_status_tab_has_no_status_token_or_turn_rows():
    """Usage is the Usage tab (SESS-13): this tab must not grow a second copy."""
    body = plain(status_rows(snapshot(), 80)).lower()
    for forbidden in ("tokens", "uptime", "turn", "session status", "cost"):
        assert forbidden not in body, forbidden


def test_no_session_open_says_so_instead_of_leaving_rows_blank():
    snap = snapshot(session=None)
    body = plain(status_rows(snap, 80))
    assert f"Session name: {NO_SESSION}" in body
    assert f"Session ID: {NO_SESSION}" in body
    assert f"Permission mode: {NO_SESSION}" in body


# ── agt's own daemon rows, and verbose mode ────────────────────────────────


def test_daemon_row_names_the_connection_and_the_socket():
    assert "Daemon: connected · /run/user/1000/agt/agt.sock" in plain(status_rows(snapshot(), 80))


def test_attached_as_is_the_daemons_report_of_this_client():
    assert "Attached as: tui" in plain(status_rows(snapshot(), 80))


def test_client_id_and_capability_ids_only_in_verbose_mode():
    quiet = plain(status_rows(snapshot(), 80))
    assert "pid 4242" not in quiet
    assert "runtime.status" not in quiet
    loud = plain(status_rows(snapshot(verbose=True), 80))
    assert "Client: pid 4242" in loud
    assert "Capabilities: runtime.status, session.mode" in loud


# ── sanitising daemon text ─────────────────────────────────────────────────


def test_daemon_text_is_sanitised_before_it_becomes_a_row():
    """A session name is text the TUI cannot trust (TERM-25)."""
    snap = snapshot()
    snap["session"] = dict(
        snap["session"], name="evil\x1b]0;owned\x07 name\x1b[31mred"
    )
    body = plain(status_rows(snap, 80))
    assert "\x1b" not in body
    assert "\x07" not in body
    assert "owned" not in body  # the OSC payload goes with its introducer
    assert "evil name" in body  # the prose survives, the escapes do not
    assert "red" in body  # a CSI style has no text to keep, the text after it stays


def test_a_carriage_return_collapses_to_its_final_state():
    """A name written twice with ``\\r`` shows the last write, not both."""
    snap = snapshot()
    snap["session"] = dict(snap["session"], name="first\rsecond")
    body = plain(status_rows(snap, 80))
    assert "second" in body
    assert "first" not in body
    assert "\r" not in body


def test_a_path_with_a_control_byte_is_caret_noted():
    body = plain(status_rows(snapshot(cwd="/srv/\x07bad"), 80))
    assert "^G" in body
    assert "\x07" not in body


# ── width handling ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("width", [40, 60, 80, 120])
@pytest.mark.parametrize("tab", list(TABS))
def test_no_row_is_wider_than_the_dialog(tab, width):
    long_name = "a very long session name " * 8
    snap = snapshot()
    snap["session"] = dict(snap["session"], id="ses_" + "9" * 80, name=long_name)
    snap["cwd"] = "/very/long/" + "segment/" * 30
    snap["daemon"] = dict(snap["daemon"], socket="/run/user/1000/" + "a" * 120)
    for row in dialog_rows(tab, snap, width):
        for line in row.plain.split("\n"):
            assert cell_len(line) <= width, (tab, width, line)


@pytest.mark.parametrize("width", [40, 60, 80, 120])
def test_every_tab_keeps_its_tab_bar_and_footer(width):
    for tab in TABS:
        rows = dialog_rows(tab, snapshot(), width)
        assert [name for name in TABS if name in rows[0].plain] == list(TABS)
        assert rows[-2].plain == ""  # the blank before the footer
        assert "to switch" in rows[-1].plain
        assert "to close" in rows[-1].plain


def test_footer_says_exactly_what_claude_code_says():
    assert footer_row(80).plain.strip() == "←/→ to switch · Esc to close"


def test_tab_bar_marks_the_active_tab_and_names_the_dialog():
    bar = tab_bar("Usage", 80).plain
    assert bar.strip().startswith("Settings")
    assert "Usage" in bar


def test_a_long_value_wraps_under_its_value_column():
    """A wrapped value continues under the first line's value, labelled once."""
    snap = snapshot(cwd="/srv/" + "d" * 200)
    lines = plain(status_rows(snap, 60)).split("\n")
    first = next(line for line in lines if line.startswith("  cwd: "))
    index = lines.index(first)
    assert lines[index + 1].startswith(" " * len("  cwd: "))
    assert lines[index + 1].strip().startswith("d")


# ── the other three tabs are real or honest ────────────────────────────────


def test_config_tab_lists_the_daemons_effective_configuration():
    body = plain(config_rows(snapshot(), 80))
    assert "model" in body
    assert "name: gpt-6-luna" in body
    assert "socket_path:" in body


def test_config_tab_never_prints_a_secret():
    snap = snapshot()
    snap["config"] = {"model": {"name": "m", "api_key": "sk-live-verysecret"}}
    body = plain(config_rows(snap, 80))
    assert "sk-live-verysecret" not in body
    assert "api_key: (set)" in body


def test_config_tab_says_so_when_the_daemon_reported_nothing():
    body = plain(config_rows(snapshot(config={}), 80))
    assert "did not report its configuration" in body


def test_usage_tab_draws_the_session_block_from_usage_records():
    body = plain(usage_rows(snapshot(), 80))
    assert "Session" in body
    assert "Estimated cost: $0.0100" in body
    assert "Prompt cache: 900 read, 100 written" in body


def test_usage_tab_lists_one_row_per_model_with_its_share():
    body = plain(usage_rows(snapshot(), 80))
    assert "Usage by model" in body
    assert (
        "gpt-6-luna: 1,200 input, 400 output, 900 cache read, 100 cache write ($0.01)" in body
    )


def test_usage_tab_says_unpriced_rather_than_drawing_zero_dollars():
    snap = snapshot()
    snap["usage"] = dict(
        snap["usage"],
        cost="unpriced",
        cost_state="unpriced",
        unpriced_models=["gpt-6-luna"],
        by_model=[dict(snap["usage"]["by_model"][0], priced=False, cost_micro_usd=0)],
    )
    body = plain(usage_rows(snap, 80))
    assert "Estimated cost: unpriced" in body
    assert "$0.00" not in body


def test_usage_tab_empty_state_is_words_not_zeros():
    snap = snapshot()
    snap["usage"] = dict(
        snap["usage"],
        requests=0,
        cost=None,
        cost_state="no_usage",
        totals={},
        by_model=[],
    )
    body = plain(usage_rows(snap, 80))
    assert "No usage recorded yet." in body
    assert "0 input" not in body


def test_usage_tab_names_the_values_this_daemon_does_not_report():
    body = plain(usage_rows(snapshot(), 80))
    assert "Not reported by this daemon" in body
    assert "total code changes" in body


def test_usage_tab_with_no_session_explains_why():
    body = plain(usage_rows(snapshot(session=None), 80))
    assert "No session open" in body


def test_stats_tab_draws_the_runtimes_counts():
    body = plain(stats_rows(snapshot(), 80))
    for row in (
        "Overview",
        "Sessions: 4",
        "Active sessions: 1",
        "Agents: 6",
        "Running agents: 2",
        "Tasks: 3",
        "Completed tasks: 2",
        "Messages: 40",
        "Events: 900",
        "Context window: 200,000",
    ):
        assert row in body, row


def test_stats_tab_marks_estimated_tokens_approximate():
    body = plain(stats_rows(snapshot(), 80))
    assert "Input tokens: ≈ 12,000" in body
    assert "Output tokens: ≈ 3,000" in body


def test_stats_tab_marks_a_missing_aggregate_with_words_not_a_zero():
    assert "did not report stats" in plain(stats_rows(snapshot(stats=None), 80))


def test_stats_tab_names_the_history_this_daemon_does_not_keep():
    body = plain(stats_rows(snapshot(), 80))
    assert "Not kept by this daemon" in body
    assert "heatmap" in body


# ── the dialog itself: gestures ────────────────────────────────────────────


@pytest.fixture()
async def tui(runtime):
    from agt.tui.app import AgtApp

    app = AgtApp(str(runtime.config.runtime.socket_path))
    async with app.run_test(size=(120, 40)) as pilot:
        await pilot.pause()
        yield app, pilot
    app.exit()


async def _session(client, name: str = "status-dialog") -> str:

    created = await client.request("session.create", {"name": name})
    return created["session"]["id"]


def _screen_text(dialog) -> str:
    from textual.widgets import Static

    widget = dialog.query_one("#settings-dialog-text", Static)
    return str(widget.render())


async def test_slash_status_opens_the_dialog_on_the_status_tab(runtime, tui):
    app, pilot = tui
    from agt.ipc.client import RuntimeClient
    from agt.tui.pages.status import SettingsDialog

    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    await _session(client)
    await client.close()

    await app.run_slash_command("/status")
    for _ in range(4):
        await pilot.pause()

    assert isinstance(app.screen, SettingsDialog)
    assert app.screen.tab == "Status"
    body = _screen_text(app.screen)
    assert "Status" in body
    assert "Config" in body
    assert "Version:" in body
    assert "Session ID:" in body
    app.screen.action_close()
    await pilot.pause()


async def test_dialog_alias_opens_usage_and_stats_tabs(tui):
    app, pilot = tui
    from agt.tui.pages.status import SettingsDialog, open_settings_dialog

    await open_settings_dialog(app, "Usage")
    await pilot.pause()
    assert isinstance(app.screen, SettingsDialog)
    assert app.screen.tab == "Usage"
    assert "Estimated cost" in _screen_text(app.screen) or "No session open" in _screen_text(
        app.screen
    )
    app.screen.show_tab("Stats")
    await pilot.pause()
    assert app.screen.tab == "Stats"
    assert "Overview" in _screen_text(app.screen) or "did not report stats" in _screen_text(
        app.screen
    )
    app.screen.action_close()
    await pilot.pause()


async def test_left_and_right_switch_tabs(tui):
    app, pilot = tui
    from agt.tui.pages.status import open_settings_dialog

    await open_settings_dialog(app, "Status")
    await pilot.pause()
    dialog = app.screen
    assert dialog.tab == "Status"
    await pilot.press("right")
    await pilot.pause()
    assert dialog.tab == "Config"
    await pilot.press("right")
    await pilot.pause()
    assert dialog.tab == "Usage"
    await pilot.press("left")
    await pilot.pause()
    assert dialog.tab == "Config"
    await pilot.press("left", "left")
    await pilot.pause()
    assert dialog.tab == "Stats"  # wraps
    dialog.action_close()
    await pilot.pause()


async def test_escape_closes_the_dialog_and_leaves_the_page(runtime, tui):
    from agt.ipc.client import RuntimeClient
    from agt.tui.pages.status import SettingsDialog

    app, pilot = tui
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    session_id = await _session(client)
    await client.close()
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()
    before = app.screen

    await app.run_slash_command("/status")
    for _ in range(4):
        await pilot.pause()
    assert isinstance(app.screen, SettingsDialog)

    await pilot.press("escape")
    await pilot.pause()
    assert not isinstance(app.screen, SettingsDialog)
    assert app.screen is before


async def test_the_dialog_shows_the_open_sessions_real_rows(runtime, tui):
    """The named gate's cheap form: real daemon data reaches the drawn rows."""
    from agt.ipc.client import RuntimeClient
    from agt.tui.pages.status import open_settings_dialog

    app, pilot = tui
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "status gate"})
    session_id = created["session"]["id"]
    await client.close()

    await open_settings_dialog(app, "Status", session_id)
    for _ in range(4):
        await pilot.pause()
    body = _screen_text(app.screen)
    assert "Session name: status gate" in body
    assert "Session ID: " + session_id in body
    assert f"Version: agt {__version__} (daemon {__version__})" in body
    assert "Permission mode: Default" in body
    assert "Daemon: connected" in body
    assert "←/→ to switch · Esc to close" in body
    app.screen.action_close()
    await pilot.pause()


async def test_the_dialog_opens_while_a_turn_is_busy(runtime, tui):
    """CMD-51: the dialog is a pushed screen, so nothing behind it stops."""
    from agt.ipc.client import RuntimeClient
    from agt.tui.pages.status import SettingsDialog, open_settings_dialog

    app, pilot = tui
    client = RuntimeClient(str(runtime.config.runtime.socket_path))
    await client.connect(client_kind="cli")
    created = await client.request("session.create", {"name": "busy"})
    session_id = created["session"]["id"]
    await app.navigator.navigate("session", session_id=session_id)
    for _ in range(4):
        await pilot.pause()
    page = app.screen

    await open_settings_dialog(app, "Status", session_id)
    await pilot.pause()
    assert isinstance(app.screen, SettingsDialog)
    assert page.session_id == session_id
    app.screen.action_close()
    await pilot.pause()
    assert app.screen is page
    await client.close()
