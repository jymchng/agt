"""`/focus` — Claude Code's focus view: just the prompt and the response (TERM-10).

The value is the *filter*: with tool rows hidden, a long autonomous turn reads
as a conversation ("what did I ask, what did it say") instead of a log. The
filter must be a view only — the same entries render back in full when toggled
off — and it must not be confused with a tool filter that also eats the user's
own prompts.
"""

from __future__ import annotations

from agt.tui.transcript import Transcript


def _transcript() -> Transcript:
    t = Transcript()
    t.add_user("what changed?")
    t.add_tool("bash", "rg foo", ok=True)
    t.add_tool("read", "a.py", ok=True)
    t.add_agent("Two files changed.", agent="main")
    t.add_user("thanks")
    t.add_agent("You're welcome!", agent="main")
    return t


def test_focus_keeps_prompts_and_answers_and_drops_tools() -> None:
    t = _transcript()
    t.collapse_tools = False  # the detail view: one row per tool call
    full = "\n".join(text.plain for text in t.render(80))
    assert "rg foo" in full

    t.focus_view = True
    focused = "\n".join(text.plain for text in t.render(80))
    assert "rg foo" not in focused, "tool rows are hidden"
    assert "a.py" not in focused, "file reads are hidden too"
    assert "what changed?" in focused, "the user's prompts stay"
    assert "Two files changed." in focused, "the answers stay"
    assert "thanks" in focused
    assert "You're welcome!" in focused


def test_focus_also_hides_the_collapsed_run_line() -> None:
    t = Transcript()
    t.add_user("go")
    for _ in range(3):
        t.add_tool("bash", "true", ok=True)
    t.add_agent("done", agent="main")
    t.focus_view = True
    focused = "\n".join(text.plain for text in t.render(80))
    assert "ran" not in focused or "Thought for" not in focused
    assert "done" in focused


def test_toggling_focus_off_restores_every_row() -> None:
    t = _transcript()
    t.collapse_tools = False
    full = [text.plain for text in t.render(80)]
    t.focus_view = True
    t.render(80)
    t.focus_view = False
    assert [text.plain for text in t.render(80)] == full, "a view, not a deletion"


def test_the_command_toggles_and_reports(monkeypatch) -> None:
    import asyncio

    from agt.tui.command_actions import CommandActions

    said: list[str] = []

    class _Screen:
        def toggle_focus_view(self) -> bool:
            return True

    class _App:
        screen = _Screen()

    actions = CommandActions(_App())  # type: ignore[arg-type]
    monkeypatch.setattr(actions, "_say", lambda text, *a, **k: said.append(text))
    asyncio.run(actions._do_focus(""))
    assert said and "focus view on" in said[0]
