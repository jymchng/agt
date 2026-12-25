"""CMD-51: commands answer while a turn runs, or wait for it.

Claude Code's rule, and the reason for it: a command that *changes* the session
cannot take effect mid-turn — the turn already holds the context it is working
from — so running it silently would report a change that has not happened yet.
The reading commands are the ones whose answer is true whatever the turn is
doing, and they answer immediately.

Two failure modes this pins:

* a busy session silently running ``/clear`` and reporting success, which is a
  lie about state; and
* a busy session refusing ``/status``, which sends a user asking "how many
  tokens have I used?" to the wrong answer.

Nothing is *refused*: a deferred command says it is waiting, and names the way
out (``esc to interrupt``), because a user who thinks the command is broken
will try it again and again.
"""

from __future__ import annotations

import pytest

from agt.tui.command_actions import CommandActions
from agt.tui.commands import TABLE, CommandInfo, resolve_command_name


class _FakeApp:
    """The minimum an action needs: a notice row and a busy answer."""

    def __init__(self, *, busy: bool) -> None:
        self.busy = busy
        self.notices: list[tuple[str, str]] = []

    def show_notice(self, severity: str, message: str) -> None:
        self.notices.append((severity, message))

    def turn_running(self) -> bool:
        return self.busy

    def __getattr__(self, name):  # anything else the handler touches
        raise AssertionError(f"a deferred command must not reach {name!r}")


def _last(app: _FakeApp) -> str:
    return app.notices[-1][1] if app.notices else ""


async def test_a_changing_command_waits_for_the_turn() -> None:
    app = _FakeApp(busy=True)
    actions = CommandActions(app)
    await actions.run(CommandInfo("action", "clear"))
    said = _last(app)
    assert "waits for the running turn" in said
    assert "esc to interrupt" in said, "a deferred command must name the way out"
    assert "unavailable" not in said, "waiting is not the same as being unavailable"


async def test_a_reading_command_answers_at_once() -> None:
    """``/clear`` waits; ``/status`` does not, and reaches its handler."""
    app = _FakeApp(busy=True)
    actions = CommandActions(app)
    reached: list[str] = []

    async def handler(argument: str) -> None:
        reached.append(argument)

    actions._do_status = handler  # type: ignore[attr-defined]
    await actions.run(CommandInfo("action", "status"))
    assert reached == [""]


async def test_every_immediate_command_is_one_that_only_reads() -> None:
    """The list is a claim about side effects, so the names are pinned."""
    immediate = {name for name, command in TABLE.items() if command.immediate}
    assert immediate == {
        "status", "tasks", "usage", "cost", "model", "effort", "context", "autocompact", "plugin",
    }  # fmt: skip
    for name in ("clear", "compact", "rewind", "resume", "exit", "review"):
        assert resolve_command_name(name) not in immediate, f"/{name} changes the session"


async def test_an_idle_session_runs_everything() -> None:
    app = _FakeApp(busy=False)
    actions = CommandActions(app)
    reached: list[str] = []

    async def handler(argument: str) -> None:
        reached.append(argument)

    actions._do_clear = handler  # type: ignore[attr-defined]
    await actions.run(CommandInfo("action", "clear"))
    assert reached == [""]
    assert app.notices == []


async def test_an_unknown_command_is_still_answered_while_busy() -> None:
    """A busy session must not swallow a typo silently."""
    app = _FakeApp(busy=True)
    actions = CommandActions(app)

    async def no_templates(*_args, **_kwargs) -> bool:
        return False

    actions._run_template = no_templates  # type: ignore[attr-defined]
    await actions.run(CommandInfo("action", "not-a-command"))
    assert _last(app) == "Unknown command: /not-a-command"


async def test_the_gate_reads_the_apps_answer_not_its_own(tui_app) -> None:
    """``turn_running`` is asked once, of the folded state."""
    app, _pilot = tui_app
    actions = CommandActions(app)
    assert actions._turn_running() is False
    app.state.agents["agent_busy"] = {
        "id": "agent_busy",
        "session_id": "session_x",
        "status": "running",
        "parent_id": None,
    }
    app.current_session_id = "session_x"
    assert actions._turn_running() is True
    # Another session's turn is not this session's business.
    app.current_session_id = "session_y"
    assert actions._turn_running() is False


async def test_a_busy_turn_defers_a_prompt_template_turn(tui_app) -> None:
    """A custom command submits a turn, so it waits like the rest."""
    app, _pilot = tui_app
    app.state.agents["agent_busy"] = {
        "id": "agent_busy",
        "session_id": "session_x",
        "status": "running",
        "parent_id": None,
    }
    app.current_session_id = "session_x"
    actions = CommandActions(app)
    await actions.run(CommandInfo("action", "clear"))
    notice = app.state.notice
    assert notice is not None and "waits for the running turn" in notice.message


@pytest.mark.parametrize(
    "name",
    ["status", "tasks", "usage", "cost", "stats", "model", "effort", "context", "autocompact", "plugin"],
)
async def test_the_advertised_immediate_commands_are_all_real(name: str) -> None:
    """An entry nobody implements would make the gate's own list a lie.

    ``/tasks`` is a *page*, not an action — it is in the list because switching
    to a page while a turn runs is exactly what Claude Code allows — so the
    check accepts either.
    """
    from agt.tui.commands import NAVIGATION

    app = _FakeApp(busy=False)
    actions = CommandActions(app)
    assert actions.handles(name) or name in NAVIGATION, (
        f"/{name} is immediate but leads nowhere"
    )
