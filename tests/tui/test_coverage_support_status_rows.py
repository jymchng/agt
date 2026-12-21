"""Coverage of the ``/status`` dialog's rows (``agt.tui.status_rows``).

The module is pure text, so every assertion is on what a row really reads --
and, just as often, on what is deliberately absent: a fact the daemon did not
report is omitted, never drawn as a zero or a placeholder.
"""

from __future__ import annotations

from rich.cells import cell_len
from rich.text import Text

from agt import __version__
from agt.tui import status_rows as status_rows_module
from agt.tui.status_rows import (
    MODE_LABELS,
    NO_SESSION,
    RENAME_HINT,
    TABS,
    _cut,
    _wrap,
    config_rows,
    dialog_rows,
    features,
    footer_row,
    mode_label,
    rows_for,
    setting_sources,
    stats_rows,
    status_rows,
    tab_bar,
    usage_rows,
)
from agt.tui.theme import glyphs, style


def _plain(rows: list[Text]) -> str:
    return "\n".join(row.plain for row in rows)


# ── chrome ──────────────────────────────────────────────────────────────────


def test_the_tab_bar_names_the_dialog_and_lights_the_active_tab():
    row = tab_bar("Usage", 120)
    assert "Settings" in row.plain
    for tab in TABS:
        assert tab in row.plain
    lit = [span for span in row.spans if span.style == style("accent", bold=True)]
    assert any(row.plain[span.start : span.end] == "Usage" for span in lit)
    dim = [span for span in row.spans if span.style == style("muted")]
    assert any(row.plain[span.start : span.end] == "Status" for span in dim)


def test_a_narrow_tab_bar_keeps_the_tabs_and_cuts_the_title():
    narrow = tab_bar("Status", 20).plain
    assert "Status" in narrow
    assert "Settings" not in narrow, "the tabs are what the keys act on; the title goes first"


def test_the_footer_is_claude_codes_own_words():
    g = glyphs()
    assert footer_row(80).plain == f"  {g.left}/{g.right} to switch {g.sep} Esc to close"


# ── Status tab ─────────────────────────────────────────────────────────────


def test_with_no_session_and_no_daemon_every_row_says_so():
    body = _plain(status_rows({}, 120))
    assert f"Version: agt {__version__} (daemon unreachable)" in body
    assert f"Session name: {NO_SESSION}" in body
    assert f"Session ID: {NO_SESSION}" in body
    assert f"Permission mode: {NO_SESSION}" in body
    assert "MCP servers: none (agt has no MCP client)" in body
    assert "Daemon: disconnected" in body
    assert "Features:" in body
    assert "no daemon connection" in body


def test_a_connected_daemon_reports_its_version_socket_and_client():
    snapshot = {
        "session": {"id": "ses_1", "name": "fix parser", "cwd": "/srv/code", "mode": "acceptEdits"},
        "daemon": {"connected": True, "version": "9.9.9", "socket": "/run/agt.sock"},
        "config": {"model": {"protocol": "anthropic", "base_url": "http://x", "name": "gpt-6-luna"}},
        "additional_directories": ["/srv/extra"],
        "instructions": [{"kind": "user"}, {"kind": "project"}],
        "attached_as": "tui",
        "verbose": True,
        "client_id": "client-7",
        "capabilities": ["files", "shell"],
    }
    body = _plain(status_rows(snapshot, 120))
    assert f"Version: agt {__version__} (daemon 9.9.9)" in body
    assert "Session name: fix parser" in body
    assert "Session ID: ses_1" in body
    assert "cwd: /srv/code" in body
    assert "Additional directories: /srv/extra" in body
    assert "Provider: anthropic (http://x)" in body
    assert "Model: gpt-6-luna" in body
    assert f"Permission mode: {MODE_LABELS['acceptEdits']}" in body
    assert "Setting sources: User settings, Project settings" in body
    assert f"Daemon: connected {glyphs().sep} /run/agt.sock" in body
    assert "Attached as: tui" in body
    assert "Client: client-7" in body
    assert "Capabilities: files, shell" in body


def test_a_nameless_session_shows_the_rename_hint_and_no_provider_url_when_absent():
    snapshot = {"session": {"id": "ses_2", "mode": "plan"}, "config": {"model": {"protocol": "openai"}}}
    body = _plain(status_rows(snapshot, 120))
    assert f"Session name: {RENAME_HINT}" in body
    assert "Provider: openai" in body
    assert "(" not in body.split("Provider: openai", 1)[1].split("\n", 1)[0]
    assert "Permission mode: Plan mode" in body


def test_a_long_value_wraps_under_its_own_column():
    """The continuation is indented past ``  Label: ``, so it reads as the same row."""
    long_cwd = "/very/long/path/" + "segment/" * 30
    rows = status_rows({"session": {"id": "s", "cwd": long_cwd}}, 40)
    cwd_row = next(row for row in rows if row.plain.startswith("  cwd: "))
    lines = cwd_row.plain.split("\n")
    assert len(lines) > 1
    assert lines[1].startswith(" " * len("  cwd: "))
    for line in lines:
        assert cell_len(line) <= 40


def test_a_word_longer_than_the_dialog_is_cut_with_an_ellipsis():
    long_word = "x" * 300
    rows = status_rows({"session": {"id": "s", "cwd": long_word}}, 40)
    cwd_row = next(row for row in rows if row.plain.startswith("  cwd: "))
    for line in cwd_row.plain.split("\n"):
        assert cell_len(line) <= 40
    assert glyphs().ellipsis in cwd_row.plain


def test_the_text_helpers_handle_a_width_with_no_room():
    """``_cut`` and ``_wrap`` are the ones a 1-cell dialog narrows to nothing."""
    assert _cut("abc", 0) == ""
    assert _cut("abc", 10) == "abc"
    assert _wrap("anything", 0) == [""]
    assert _wrap("", 80) == [""]


def test_the_verbose_rows_appear_independently_of_each_other():
    """Client and capabilities are two rows, each only when it has content."""
    no_client = _plain(status_rows({"verbose": True, "capabilities": ["files"]}, 80))
    assert "Capabilities: files" in no_client
    assert "Client:" not in no_client

    no_caps = _plain(status_rows({"verbose": True, "client_id": "c1"}, 80))
    assert "Client: c1" in no_caps
    assert "Capabilities:" not in no_caps


def test_the_features_row_is_omitted_when_there_is_nothing_to_name(monkeypatch):
    monkeypatch.setattr(status_rows_module, "_ABSENT_FEATURES", ())
    body = _plain(status_rows({"daemon": {"connected": True}}, 80))
    assert "Features:" not in body


def test_usage_without_a_cost_or_unpriced_models_skips_both_rows():
    snapshot = {"session": {"id": "s"}, "usage": {"requests": 1}}
    body = _plain(usage_rows(snapshot, 80))
    assert "Estimated cost" not in body
    assert "Unpriced models" not in body
    assert "Prompt cache: 0 read, 0 written" in body


# ── shared vocabulary ──────────────────────────────────────────────────────


def test_a_mode_is_translated_and_an_unknown_one_kept_verbatim():
    assert mode_label("acceptEdits") == "Accept edits"
    assert mode_label("") == "Default"
    assert mode_label(None) == "Default"
    assert mode_label("customMode") == "customMode"


def test_setting_sources_distinguish_unknown_from_empty():
    assert setting_sources({}) is None, "the daemon did not answer"
    assert setting_sources({"instructions": []}) == []
    kinds = {"instructions": [{"kind": "user"}, {"kind": "project"}, {"kind": "local"}]}
    assert setting_sources(kinds) == ["User settings", "Project settings", "Project local settings"]
    managed = {"instructions": [{"kind": "managed"}], "managed_settings": True}
    assert setting_sources(managed)[-1] == "Managed settings"
    assert setting_sources({"instructions": [{"kind": "memory"}]}) == [], "memory is not a setting"


def test_features_name_missing_routes_and_absent_capabilities():
    named = features({"daemon": {"connected": True}, "missing_methods": ["session.mode"]})
    assert any("permission mode unavailable" in line for line in named)
    assert any("no managed settings policy" in line for line in named)
    offline = features({})
    assert any(line.startswith("no daemon connection") for line in offline)


# ── Config tab ────────────────────────────────────────────────────────────


def test_config_rows_never_print_a_secret_but_say_whether_it_is_set():
    snapshot = {
        "config": {
            "model": {"name": "m", "api_key": "sk-super-secret", "token": ""},
            "workspace": {"roots": ["a", "b"], "empty": ""},
        }
    }
    body = _plain(config_rows(snapshot, 120))
    assert "sk-super-secret" not in body
    assert "api_key: (set)" in body
    assert "token: (set)" in body, "a secret row is present even when unset"
    assert "roots: a, b" in body
    assert "empty: (empty)" in body
    assert "model" in body, "a section heading groups the flattened keys"


def test_config_rows_without_configuration_says_so():
    body = _plain(config_rows({}, 80))
    assert "did not report its configuration" in body


# ── Usage tab ────────────────────────────────────────────────────────────


def test_usage_without_a_session_or_a_report_says_which_it_is():
    assert "No session open" in _plain(usage_rows({}, 80))
    assert "did not report usage" in _plain(usage_rows({"session": {"id": "s"}}, 80))


def test_usage_with_no_requests_stops_at_the_honest_sentence():
    rows = usage_rows({"session": {"id": "s"}, "usage": {"requests": 0}}, 80)
    body = _plain(rows)
    assert "No usage recorded yet." in body
    assert "Stats appear after your first conversation." in body
    assert "Estimated cost" not in body


def test_usage_draws_cost_models_and_cache_only_when_reported():
    snapshot = {
        "session": {"id": "s"},
        "usage": {
            "requests": 4,
            "cost_state": "priced",
            "cost": "$0.42",
            "unpriced_models": ["mystery"],
            "totals": {"cache_read_tokens": 1200, "cache_write_tokens": 300},
            "by_model": [
                {
                    "model": "gpt-6-luna",
                    "priced": True,
                    "cost_micro_usd": 420_000,
                    "input_tokens": 1000,
                    "output_tokens": 2000,
                    "cache_read_tokens": 1200,
                    "cache_write_tokens": 300,
                },
                {"model": "mystery", "priced": False, "input_tokens": 5},
            ],
            "sessions": ["a", "b"],
        },
    }
    body = _plain(usage_rows(snapshot, 120))
    assert "Estimated cost: $0.42" in body
    assert "Unpriced models: mystery" in body
    assert "Prompt cache: 1,200 read, 300 written" in body
    assert "Usage by model" in body
    assert "$0.42" in body.split("gpt-6-luna", 1)[1]
    bucket = next(line for line in body.splitlines() if line.strip().startswith("mystery:"))
    assert "(unpriced)" in bucket
    assert "Totals cover 2 sessions" in body
    assert "Not reported by this daemon" in body


def test_usage_says_unpriced_when_the_daemon_priced_nothing():
    snapshot = {"session": {"id": "s"}, "usage": {"requests": 1, "cost_state": "unpriced"}}
    assert "Estimated cost: unpriced" in _plain(usage_rows(snapshot, 80))


# ── Stats tab ────────────────────────────────────────────────────────────


def test_stats_without_a_report_says_so():
    assert "did not report stats" in _plain(stats_rows({}, 80))


def test_stats_lists_only_the_counts_the_daemon_sent():
    stats = {
        "sessions": 3,
        "agents": 2,
        "messages": 1200,
        "events": 9,
        "tokens_in": 500,
        "tokens_out": 250,
        "context_window": 200_000,
        "usage_status": "estimated",
        "version": "0.1.1",
        "database_path": "/data/agt.db",
        "socket_path": "/run/agt.sock",
    }
    body = _plain(stats_rows({"stats": stats}, 120))
    assert "Sessions: 3" in body
    assert "Active sessions" not in body, "a missing count is omitted, not zeroed"
    assert "Messages: 1,200" in body
    assert f"Input tokens: {glyphs().approx} 500" in body
    assert "Context window: 200,000" in body
    assert "Version: 0.1.1" in body
    assert "Database: /data/agt.db" in body
    assert "Socket: /run/agt.sock" in body
    assert "Not kept by this daemon" in body


def test_an_unavailable_usage_status_drops_the_approximation_mark():
    body = _plain(stats_rows({"stats": {"tokens_in": 5, "usage_status": "unavailable"}}, 80))
    assert "Input tokens: 5" in body
    assert glyphs().approx not in body


# ── the whole dialog ─────────────────────────────────────────────────────


def test_every_tab_starts_with_its_bar_and_ends_with_the_footer():
    snapshot = {"session": {"id": "s"}, "usage": {"requests": 0}, "stats": {"sessions": 1}}
    for tab in TABS:
        rows = dialog_rows(tab, snapshot, 80)
        assert rows[0].plain == tab_bar(tab, 80).plain
        assert rows[-1].plain == footer_row(80).plain
        assert rows[1].plain == ""


def test_an_unknown_tab_falls_back_to_status():
    assert _plain(rows_for("nope", {}, 80)) == _plain(status_rows({}, 80))
