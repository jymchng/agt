"""Lifecycle hooks (EXT-01): the module's contract, without a daemon.

The measured Claude Code behaviour is the spec
(``claude-code-parity/docs/cc-parity/captures/claude-code/14-hook-deny-pretooluse.txt``,
``captures/tui/14-…``): a ``PreToolUse`` hook that exits ``2`` blocks the call
and its message reaches the model; exit ``0`` succeeds and stdout becomes added
context; any other code is a non-blocking error that is reported and ignored.

Every test here either builds a registry from a mapping (pure) or runs a real
``sh -c`` hook through :func:`agt.hooks.run_hook`. The subprocesses are short
and awaited, so there is nothing left behind to clean up on the failure path —
the hook runner kills a timed-out child itself.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agt.hooks import (
    EVENTS,
    Hook,
    build_registry,
    command_argv,
    load_registry,
    payload_for,
    run_event,
    run_hook,
)

# ── configuration ────────────────────────────────────────────────────────────


def test_a_config_table_becomes_hooks_indexed_by_event() -> None:
    registry = build_registry(
        {
            "PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "check-bash"}]}
            ],
            "Stop": [{"hooks": [{"type": "command", "command": "say-done"}]}],
        }
    )
    assert registry.count() == 2
    assert [h.command for h in registry.for_event("PreToolUse", "Bash")] == ["check-bash"]
    assert [h.command for h in registry.for_event("Stop")] == ["say-done"]


def test_an_event_this_runtime_never_fires_is_dropped() -> None:
    """A configured hook that can never run is a lie the user finds by waiting."""
    registry = build_registry({"NoSuchEvent": [{"hooks": [{"command": "x"}]}]})
    assert registry.count() == 0


def test_a_matcher_is_an_exact_name_or_an_alternation() -> None:
    hook = Hook(event="PreToolUse", command="c", matcher="Bash|Edit|Write")
    assert hook.matches("Bash") and hook.matches("Edit") and hook.matches("Write")
    assert not hook.matches("Read")


def test_an_empty_matcher_matches_every_tool() -> None:
    assert Hook(event="PreToolUse", command="c").matches("Read")


def test_the_flat_string_shorthand_is_accepted() -> None:
    """Claude Code also takes ``{"Stop": ["cmd"]}``."""
    registry = build_registry({"Stop": ["say-done"]})
    assert [h.command for h in registry.for_event("Stop")] == ["say-done"]


def test_only_command_handlers_are_wired_and_the_rest_are_kept_visible() -> None:
    """An ``http`` hook is named by its type so ``/hooks`` can say what it is."""
    registry = build_registry(
        {"Stop": [{"hooks": [{"type": "http", "command": "not used"}]}]}
    )
    rows = registry.rows()
    assert rows and rows[0]["type"] == "http"


def test_the_rows_carry_the_browser_wording_in_event_order() -> None:
    registry = build_registry(
        {
            "Stop": [{"hooks": [{"command": "b"}]}],
            "PreToolUse": [{"hooks": [{"command": "a", "type": "command"}]}],
        }
    )
    rows = registry.rows()
    assert [row["event"] for row in rows] == ["PreToolUse", "Stop"]
    assert rows[0]["when"] == EVENTS["PreToolUse"]
    assert rows[0]["matcher"] == "*"


# ── the project file ─────────────────────────────────────────────────────────


def test_a_workspace_hook_file_is_merged_over_the_user_config(tmp_path: Path) -> None:
    (tmp_path / ".agt").mkdir()
    (tmp_path / ".agt" / "hooks.json").write_text(
        json.dumps({"Stop": [{"hooks": [{"command": "project-stop"}]}]}), encoding="utf-8"
    )
    registry = load_registry(tmp_path, {"Stop": [{"hooks": [{"command": "user-stop"}]}]})
    assert [h.command for h in registry.for_event("Stop")] == ["user-stop", "project-stop"]
    assert {h.source for h in registry.hooks["Stop"]} == {"user", "project"}


def test_a_broken_hook_file_is_named_rather_than_silently_skipped(tmp_path: Path) -> None:
    (tmp_path / ".agt").mkdir()
    (tmp_path / ".agt" / "hooks.json").write_text("{not json", encoding="utf-8")
    registry = load_registry(tmp_path, {})
    assert registry.count() == 0
    assert "not valid JSON" in registry.load_error


def test_no_workspace_and_no_file_is_an_empty_registry(tmp_path: Path) -> None:
    assert load_registry(tmp_path, None).count() == 0


# ── running one ──────────────────────────────────────────────────────────────


async def test_exit_zero_succeeds_and_stdout_becomes_context() -> None:
    hook = Hook(event="PreToolUse", command="printf 'looks fine'")
    outcome = await run_hook(hook, {"hook_event_name": "PreToolUse"})
    assert not outcome.blocked and not outcome.failed
    assert outcome.context == "looks fine"


async def test_exit_two_blocks_and_carries_the_reason() -> None:
    """``● Blocked: commands containing forbidden-word are blocked.``"""
    hook = Hook(event="PreToolUse", command="echo 'commands containing forbidden-word are blocked.' >&2; exit 2")
    outcome = await run_hook(hook, {"hook_event_name": "PreToolUse"})
    assert outcome.blocked
    assert "forbidden-word" in outcome.message


async def test_exit_two_without_a_message_still_blocks() -> None:
    outcome = await run_hook(Hook(event="PreToolUse", command="exit 2"), {})
    assert outcome.blocked and outcome.message


async def test_another_exit_code_is_a_reported_failure_not_a_block() -> None:
    outcome = await run_hook(Hook(event="PreToolUse", command="echo boom >&2; exit 7"), {})
    assert not outcome.blocked
    assert outcome.failed
    assert outcome.exit_code == 7
    assert "boom" in outcome.describe()


async def test_the_payload_arrives_on_stdin_as_one_json_object() -> None:
    hook = Hook(event="PreToolUse", command="cat")
    data = payload_for(
        "PreToolUse", session_id="s1", cwd="/tmp", tool_name="Bash", tool_input={"command": "ls"}
    )
    outcome = await run_hook(hook, data, workspace="/tmp")
    seen = json.loads(outcome.stdout)
    assert seen["hook_event_name"] == "PreToolUse"
    assert seen["tool_name"] == "Bash"
    assert seen["tool_input"] == {"command": "ls"}
    assert seen["session_id"] == "s1"


async def test_the_workspace_is_the_cwd_and_is_exported() -> None:
    hook = Hook(event="PreToolUse", command="printf '%s|%s' \"$PWD\" \"$CLAUDE_PROJECT_DIR\"")
    outcome = await run_hook(hook, {}, workspace="/tmp")
    assert outcome.stdout == "/tmp|/tmp"


async def test_a_hanging_hook_is_killed_rather_than_blocking_the_turn() -> None:
    hook = Hook(event="PreToolUse", command="sleep 30", timeout=0.2)
    outcome = await run_hook(hook, {})
    assert outcome.timed_out
    assert "timed out" in outcome.describe()


async def test_the_run_stops_at_the_first_block() -> None:
    """A blocked call must not then run the hooks that were queued after it."""
    registry = build_registry(
        {
            "PreToolUse": [
                {
                    "hooks": [
                        {"command": "exit 2"},
                        {"command": "echo never"},
                    ]
                }
            ]
        }
    )
    outcomes = await run_event(registry, "PreToolUse", {}, subject="Bash")
    assert len(outcomes) == 1 and outcomes[0].blocked


async def test_every_non_blocking_hook_runs_in_order() -> None:
    registry = build_registry(
        {"PostToolUse": [{"hooks": [{"command": "echo one"}, {"command": "echo two"}]}]}
    )
    outcomes = await run_event(registry, "PostToolUse", {})
    assert [o.context for o in outcomes] == ["one", "two"]


async def test_no_registry_runs_nothing() -> None:
    assert await run_event(None, "Stop", {}) == []


def test_the_helper_argv_is_what_a_test_can_assert_on() -> None:
    assert command_argv("sh -c 'echo hi'") == ["sh", "-c", "echo hi"]


@pytest.mark.parametrize("event", ["PreToolUse", "PostToolUse", "UserPromptSubmit", "Stop"])
def test_the_four_events_the_turn_engine_fires_are_known(event: str) -> None:
    assert event in EVENTS
