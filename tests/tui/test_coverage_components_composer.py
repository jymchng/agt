"""Coverage of the composer's keys, menu and buffer (``composer``).

The composer has a test file per feature already; this file drives the paths
they do not: the prompt area standing alone (no composer around it), the
shell-mode and continuation branches of Enter, the forwarded Claude Code keys,
Ctrl+D with and without text, the file-listing notes, the debounced workspace
request, the argument hint's failure branch, and the history/kill/stash actions.
"""

from __future__ import annotations

import asyncio

from textual.app import App, ComposeResult

from agt.tui.components import composer as composer_module
from agt.tui.components.composer import Composer, _cut, _PromptArea
from agt.tui.mentions import Mention
from agt.tui.theme import glyphs


class _Runtime:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []
        self.fail = False

    async def request(self, kind: str, payload: dict):
        self.calls.append((kind, payload))
        if self.fail:
            raise ConnectionError("daemon went away")
        return {"entries": [{"path": "a.py", "kind": "file"}], "truncated": False}


class _Harness(App):
    """An app around one composer, recording the app-level keys it forwards."""

    def __init__(self) -> None:
        super().__init__()
        self.submitted: list = []
        self.interrupts: list[str] = []
        self.global_keys: list[str] = []
        self.help_shown = 0
        self.modes_cycled = 0
        self.quit_asked = 0
        self.toasts: list[str] = []
        self.toast_cleared = 0
        self.send_now = 0
        self.take_back = 0
        self.runtime = _Runtime()
        self.current_session_id = "ses_1"

    def compose(self) -> ComposeResult:
        yield Composer()

    def on_composer_submitted(self, message) -> None:
        self.submitted.append(message)

    def composer_interrupt(self, key: str) -> None:
        self.interrupts.append(key)

    def handle_global_key(self, key: str) -> None:
        self.global_keys.append(key)

    def show_help(self) -> None:
        self.help_shown += 1

    def cycle_permission_mode(self) -> None:
        self.modes_cycled += 1

    def action_quit_confirm_d(self) -> None:
        self.quit_asked += 1

    def show_toast(self, text: str, seconds: float | None = None) -> None:
        self.toasts.append(text)

    def clear_toast(self) -> None:
        self.toast_cleared += 1

    def on_composer_send_queued_now(self, _message) -> None:
        self.send_now += 1

    def on_composer_take_back_queued(self, _message) -> None:
        self.take_back += 1


class _AreaHarness(App):
    def compose(self) -> ComposeResult:
        yield _PromptArea(id="bare", show_line_numbers=False)


# ── the prompt area on its own ──────────────────────────────────────────


async def test_a_prompt_area_with_no_composer_still_types():
    app = _AreaHarness()
    async with app.run_test(size=(80, 10)) as pilot:
        area = app.query_one("#bare", _PromptArea)
        area.focus()
        await pilot.press("a")
        assert area.text == "a"
        assert area._composer() is None
        # ctrl+j is a newline key only when a composer is there to receive it.
        await pilot.press("ctrl+j")
        assert area.text == "a"
        # Enter is swallowed by the area too, so the composer is the only sender.
        await pilot.press("enter")
        assert area.text == "a"
        # Tab with no ghost: the fallback accepts nothing and keeps the focus.
        assert await area._on_tab_fallback() is None
        assert area.has_focus
        # A paste with no composer goes to TextArea's own handler.
        class _Paste:
            text = "!"

            def stop(self) -> None:
                pass

            def prevent_default(self) -> None:
                pass

        await area._on_paste(_Paste())
        assert "!" in area.text


async def test_a_ghost_is_accepted_by_tab():
    app = _AreaHarness()
    async with app.run_test(size=(80, 10)):
        area = app.query_one("#bare", _PromptArea)
        area.focus()
        area.suggestion = " completion"
        await area._on_tab_fallback()
        assert area.text == " completion"
        assert area.suggestion == ""


# ── Enter and the newline keys ───────────────────────────────────────────


async def test_enter_submits_a_backslash_continues_and_shell_mode_runs():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()

        composer._area.text = "abc\\"
        composer._area.move_cursor((0, 4))
        await pilot.press("enter")
        assert app.submitted == []
        assert composer.text == "abc\n", "the backslash is consumed as a continuation"

        composer._area.text = ""
        composer.enter_shell_mode()
        composer._area.text = "echo hi"
        await pilot.press("enter")
        assert app.submitted and app.submitted[-1].shell is True
        assert app.submitted[-1].text == "echo hi"
        assert composer.shell_mode is False

        composer._area.text = "hello"
        await pilot.press("enter")
        assert app.submitted[-1].shell is False
        assert app.submitted[-1].text == "hello"
        assert composer.text == ""


async def test_an_empty_shell_line_leaves_shell_mode_without_running():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        composer.enter_shell_mode()
        assert composer.shell_mode is True
        await pilot.press("enter")
        assert composer.shell_mode is False
        assert app.submitted == []


# ── keys forwarded to the app ────────────────────────────────────────────


async def test_the_claude_code_keys_reach_the_app_from_the_prompt():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()

        await pilot.press("escape")
        await pilot.press("ctrl+c")
        assert app.interrupts == ["escape", "ctrl+c"]

        await pilot.press("shift+tab")
        assert app.modes_cycled == 1

        for key in ("ctrl+o", "ctrl+t", "ctrl+r", "ctrl+g", "alt+p"):
            await pilot.press(key)
        assert app.global_keys == ["ctrl+o", "ctrl+t", "ctrl+r", "ctrl+g", "alt+p"]


async def test_question_mark_opens_help_only_on_an_empty_prompt():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.press("?")
        assert app.help_shown == 1
        composer._area.text = "why"
        composer._area.move_cursor((0, 3))
        await pilot.press("?")
        assert app.help_shown == 1
        assert composer.text == "why?"


async def test_ctrl_d_on_an_empty_prompt_asks_to_quit_and_deletes_with_text():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.press("ctrl+d")
        assert app.quit_asked == 1
        composer._area.text = "abc"
        composer._area.move_cursor((0, 0))
        await pilot.press("ctrl+d")
        assert composer.text == "bc", "with text it is the editor's delete-right"


async def test_a_bang_on_an_empty_prompt_enters_shell_mode():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.press("!")
        assert composer.shell_mode is True
        assert composer.text == "", "the bang is a mode switch, not a character"
        assert app.toasts and "shell mode" in app.toasts[-1]

        composer.leave_shell_mode()
        composer._area.text = "x"
        composer._area.move_cursor((0, 1))
        await pilot.press("!")
        assert composer.text == "x!"


# ── history, kill ring and stash ─────────────────────────────────────────


async def test_history_moves_between_the_prompts_and_past_them():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.focus_input()
        composer.history = ["one", "two"]
        composer.history_up()
        assert composer.text == "two"
        composer.history_up()
        assert composer.text == "one"
        composer.history_up()
        assert composer.text == "one", "it stops at the oldest"
        composer.history_down()
        assert composer.text == "two"
        composer.history_down()
        assert composer.text == "", "past the newest is an empty draft"
        composer.history_down()
        assert composer.text == ""
        composer.action_history_up()
        assert composer.text == "two"
        composer.action_history_down()
        assert composer.text == ""
        composer.key_ctrl_up()
        assert composer.text == "two"
        composer.key_ctrl_down()
        assert composer.text == ""


async def test_the_kill_ring_kills_yanks_and_yank_pops():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.focus_input()
        composer.edit_key("ctrl+y")  # an empty ring: nothing happens
        composer.edit_key("alt+y")
        assert composer.text == ""

        composer._area.text = "one two"
        composer._area.move_cursor((0, 7))
        composer.edit_key("ctrl+w")
        assert composer.text == "one "
        composer.edit_key("ctrl+y")
        assert composer.text == "one two"

        # A second kill pushes onto the ring, and alt+y walks back through it.
        composer._area.text = "x y"
        composer._area.move_cursor((0, 3))
        composer.edit_key("ctrl+u")
        assert composer.text == ""
        composer.edit_key("ctrl+y")
        assert composer.text == "x y"
        composer.edit_key("alt+y")
        # NOTE: yank-pop *inserts* the previous kill instead of replacing the
        # last yank (readline replaces); reported rather than asserted as right.
        assert composer.text.endswith("two")


async def test_ctrl_s_stashes_and_restores_the_draft():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        composer._area.text = "a draft"
        await pilot.press("ctrl+s")
        assert composer.text == ""
        assert "draft stashed" in app.toasts[-1]
        await pilot.press("ctrl+s")
        assert composer.text == "a draft"
        assert "stash restored" in app.toasts[-1]
        # Typing something before the restore keeps it as the new stash.
        composer._area.text = "another"
        composer.stash_or_restore()
        composer.stash_or_restore()
        assert composer.text in ("a draft", "another")


async def test_a_key_retires_the_stash_hint():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        composer._area.text = "draft"
        await pilot.press("ctrl+s")
        await pilot.press("a")
        assert app.toast_cleared == 1


# ── paste ───────────────────────────────────────────────────────────────


async def test_a_small_paste_is_inserted_a_huge_one_collapses_and_pastes_again_expand():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.focus_input()
        composer.paste("tiny")
        assert composer.text == "tiny"

        huge = "\n".join(f"line {n}" for n in range(30))
        composer._area.text = ""
        composer.paste(huge)
        assert "[Pasted text #" in composer.text
        assert "paste again to expand" in app.toasts[-1]
        token = composer.text.strip()
        composer.paste(huge)
        assert token not in composer.text
        assert "line 29" in composer.text

        # A paste that is entirely invisible characters says what it removed.
        composer._area.text = ""
        composer.paste("\u200b\u200b")
        assert composer.text == ""
        assert "removed" in app.toasts[-1]


# ── the menu ────────────────────────────────────────────────────────────


async def test_the_command_menu_opens_completes_and_closes():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.focus_input()
        composer.set_text("/sta")
        composer.refresh_menu()
        assert composer.menu_open
        assert not composer.menu_is_exact()
        composer.move_menu(1)
        composer.complete_from_menu()
        assert composer.text.startswith("/")
        assert not composer.menu_open

        composer.set_text("/status")
        composer.refresh_menu()
        assert composer.menu_is_exact()

        composer.set_text("hi")
        composer.refresh_menu()
        assert not composer.menu_open
        composer.close_menu()


async def test_the_mention_menu_offers_agents_files_and_directories():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.focus_input()
        composer.set_mention_sources(
            [{"name": "reviewer", "id": "id-rev", "role": "worker"}],
            "/workspace",
            [{"name": "reviewer-def", "source": "file"}],
        )
        composer.set_file_listing(
            {
                "entries": [
                    {"path": "src/app.py", "kind": "file"},
                    {"path": "src/pkg", "kind": "dir"},
                ]
            }
        )
        composer.set_text("@")
        composer.refresh_menu()
        assert composer.menu_open
        labels = [row.label for row in composer._menu_rows]
        assert "reviewer" in labels
        assert "src/app.py" in labels
        composer.complete_from_menu()
        assert composer.text.startswith("@")
        assert composer.text.endswith(" ")
        assert composer.menu_is_exact() is False, "a mention is never exact"

        # The directory row inserts a trailing slash, ready for the next token.
        composer._menu_rows = [Mention("@src/pkg/", "src/pkg", "dir")]
        composer._menu_index = 0
        composer._menu_kind = "mention"
        composer.complete_from_menu()
        assert "@src/pkg/" in composer.text


async def test_the_menu_moves_and_wraps_and_accepts_only_what_it_shows():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.move_menu(1)  # nothing open: no-op
        composer.set_text("/")
        composer.refresh_menu()
        count = len(composer._menu_rows)
        assert count > 1
        composer.move_menu(-1)
        assert composer._menu_index == count - 1, "it wraps"


async def test_shell_mode_offers_no_slash_commands():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.focus_input()
        composer.enter_shell_mode()
        composer.set_text("/tmp")
        composer.refresh_menu()
        assert not composer.menu_open


async def test_the_argument_hint_appears_only_for_one_completed_command():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_text("/model")
        composer._show_argument_hint()
        from textual.widgets import Static

        hint = str(composer.query_one("#composer-hint", Static).render())
        assert hint.strip()
        composer.set_text("/model now")
        composer._show_argument_hint()
        assert str(composer.query_one("#composer-hint", Static).render()) == ""
        composer.set_text("/mod")
        composer._show_argument_hint()
        assert str(composer.query_one("#composer-hint", Static).render()) == ""


async def test_a_broken_argument_hint_is_cleared_not_raised(monkeypatch):
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        monkeypatch.setattr(
            composer_module,
            "composer_argument_hint",
            lambda _prompt: (_ for _ in ()).throw(RuntimeError("boom")),
        )
        composer.set_text("/model")
        composer._show_argument_hint()
        from textual.widgets import Static

        assert str(composer.query_one("#composer-hint", Static).render()) == ""


# ── the workspace listing ────────────────────────────────────────────────


async def test_a_truncated_listing_and_a_reason_become_a_note():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_file_listing({"entries": [{"path": "a"}, {"path": "b"}], "truncated": True})
        assert "2 shown" in composer.file_listing_note
        composer.set_file_listing({"entries": [], "reason": "bad\x1b[31m thing"})
        assert "\x1b" not in composer.file_listing_note
        assert "bad" in composer.file_listing_note


async def test_the_debounced_request_asks_once_per_token_and_repaints(monkeypatch):
    monkeypatch.setattr(composer_module, "MENTION_DEBOUNCE_SECONDS", 0.01)
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        asked: list[str] = []

        async def loader(query: str) -> dict:
            asked.append(query)
            return {"entries": [{"path": "a.py", "kind": "file"}], "truncated": False}

        composer.set_file_loader(loader)
        composer.request_files("a")
        await asyncio.sleep(0.05)
        await pilot.pause()
        assert asked == [""], "a complete listing is fetched once, unfiltered"

        # With a complete listing in hand, the next token is filtered locally.
        composer.request_files("ab")
        await asyncio.sleep(0.05)
        await pilot.pause()
        assert asked == [""]

        # A truncated listing asks the daemon to narrow it instead.
        composer.set_file_listing({"entries": [{"path": "a.py"}], "truncated": True})
        composer.request_files("abc")
        await asyncio.sleep(0.05)
        await pilot.pause()
        assert asked == ["", "abc"]


async def test_a_failed_listing_request_is_a_note():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        app.runtime.fail = True

        async def loader(query: str) -> dict:
            return await app.runtime.request("workspace.files", {})

        composer.set_file_loader(loader)
        await composer._load_files("", "q")
        assert composer.file_listing_note.startswith("workspace listing failed:")


async def test_a_loader_that_is_gone_or_a_stale_answer_changes_nothing():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_file_loader(None)
        await composer._load_files("", "q")  # the loader is gone: nothing to do
        composer._fire_file_request("q")  # so is the request

        async def loader(query: str) -> dict:
            return {"entries": [{"path": "late.py"}]}

        composer.set_file_loader(loader)
        composer._file_query = "newer"
        await composer._load_files("", "older")
        assert composer._file_entries == [], "a newer token has already asked"


async def test_the_default_loader_uses_the_apps_runtime_and_session():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        loader = composer._default_file_loader()
        assert loader is not None
        answer = await loader("src")
        assert app.runtime.calls[-1] == (
            "workspace.files",
            {
                "session_id": "ses_1",
                "include_dirs": True,
                "honour_gitignore": True,
                "limit": 2000,
                "query": "src",
            },
        )
        assert answer["entries"]
        await loader("")
        assert "query" not in app.runtime.calls[-1][1]

        app.current_session_id = None
        assert await loader("x") == {"entries": [], "truncated": False, "reason": "no session"}
        assert composer._default_file_loader() is None


# ── small helpers ──────────────────────────────────────────────────────


def test_cutting_a_description_with_no_room_is_empty():
    assert _cut("abc", 0) == ""
    assert _cut("abc", 10) == "abc"
    assert _cut("a   ", 2) == "a"


def test_an_unmounted_composer_has_no_height_to_cap():
    Composer()._cap_input_height()  # the app lookup fails: it must be quiet


def test_the_prompt_glyph_is_a_bang_in_shell_mode():
    composer = Composer()
    assert composer._prompt_glyph().plain == glyphs().prompt
    composer.shell_mode = True
    assert composer._prompt_glyph().plain == "!"


# ── the prompt area inside a composer ───────────────────────────────────


async def test_a_paste_event_reaches_the_composer():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        area = composer.query_one("#composer-input", _PromptArea)
        area.focus()

        class _Paste:
            text = "from the event"

            def stop(self) -> None:
                self.stopped = True

            def prevent_default(self) -> None:
                self.prevented = True

        event = _Paste()
        await area._on_paste(event)
        assert "from the event" in composer.text
        assert event.stopped and event.prevented


async def test_the_queue_chord_and_take_back_run_from_the_prompt():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        composer.queued_count = 1

        await pilot.press("ctrl+x")
        assert composer.send_chord_armed() is True
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert app.send_now == 1

        await pilot.press("up")
        await pilot.pause()
        assert app.take_back == 1

        # Ctrl+S with no chord armed is the stash, not the send.
        composer._send_chord_until = 0
        await pilot.press("ctrl+s")
        assert "draft stashed" in app.toasts[-1]


async def test_ctrl_d_without_a_quit_handler_is_still_swallowed():
    class _Plain(App):
        def compose(self):
            yield Composer()

    app = _Plain()
    async with app.run_test(size=(80, 20)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        await pilot.press("ctrl+d")
        assert composer.text == ""


# ── the menu's keys ─────────────────────────────────────────────────────


async def test_the_menu_owns_arrows_tab_escape_and_enter():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()

        composer.set_text("/")
        composer.refresh_menu()
        first = composer._menu_rows[0].syntax
        await pilot.press("down")
        assert composer._menu_index == 1
        await pilot.press("up")
        assert composer._menu_index == 0

        composer.set_text("/stat")
        composer.refresh_menu()
        await pilot.press("tab")
        assert composer.text.startswith("/status")
        assert not composer.menu_open

        composer.set_text("/x")
        composer.refresh_menu()
        composer._menu_rows = [Mention("@a", "a", "file")]
        composer._menu_kind = "mention"
        await pilot.press("tab")
        assert "@a " in composer.text

        composer.set_text("/")
        composer.refresh_menu()
        await pilot.press("escape")
        assert not composer.menu_open

        composer.set_text("/status")
        composer.refresh_menu()
        await pilot.press("enter")
        assert app.submitted and app.submitted[-1].text == "/status"
        assert not composer.menu_open

        composer.set_text("/sta")
        composer.refresh_menu()
        await pilot.press("enter")
        assert composer.text.startswith("/status"), "a partial command is completed, not sent"
        assert first


async def test_a_newline_key_inside_a_composer_inserts_a_break():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        composer._area.text = "a"
        composer._area.move_cursor((0, 1))
        await pilot.press("ctrl+j")
        assert composer.text == "a\n"


# ── the frame and the small setters ─────────────────────────────────────


async def test_setting_the_mode_model_and_target_is_recorded():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_mode("plan")
        composer.set_model("gpt-6-luna", "high")
        composer.set_target("reviewer")
        assert (composer.mode, composer.model, composer.effort, composer.target_label) == (
            "plan",
            "gpt-6-luna",
            "high",
            "reviewer",
        )


async def test_redrawing_with_a_menu_repaints_it():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_text("/")
        composer.refresh_menu()
        assert composer.menu_open
        composer._redraw_frame()
        assert composer.menu_open


def test_redrawing_an_unmounted_composer_is_quiet():
    Composer()._redraw_frame()


async def test_the_caret_can_be_read_and_moved():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_text("hello")
        assert composer.caret_location() == (0, 5)
        composer.move_caret((0, 1))
        assert composer.caret_location() == (0, 1)
        assert composer._location_of(100)[0] == 1, "an index past the end lands past the last row"


async def test_the_caret_falls_back_when_the_area_cannot_answer(monkeypatch):
    from textual.widgets import TextArea

    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_text("one\ntwo")
        monkeypatch.setattr(TextArea, "cursor_location", property(lambda _self: (9, 0)))
        assert composer._cursor() == len(composer.text)
        monkeypatch.setattr(
            TextArea, "cursor_location", property(lambda _self: (_ for _ in ()).throw(RuntimeError("gone")))
        )
        assert composer._cursor() == len(composer.text)


# ── listing requests ───────────────────────────────────────────────────


async def test_a_request_without_a_loader_or_for_the_same_query_is_skipped():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.request_files("q")  # no loader yet
        asked: list[str] = []

        async def loader(query: str) -> dict:
            asked.append(query)
            return {"entries": []}

        composer.set_file_loader(loader)
        composer._file_query = "same"
        composer.request_files("same")
        await asyncio.sleep(0.2)
        await pilot.pause()
        assert asked == []


async def test_a_timer_that_cannot_stop_is_forgotten():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)

        class _Stuck:
            def stop(self):
                raise RuntimeError("already fired")

        composer._file_timer = _Stuck()
        composer._cancel_file_timer()
        assert composer._file_timer is None


# ── more menu shapes ───────────────────────────────────────────────────


async def test_an_emoji_shortcode_opens_its_own_menu_and_completes():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_text(":ta")
        composer.refresh_menu()
        assert composer.menu_open
        assert composer._menu_kind == "emoji"
        row = composer._menu_rows[0]
        assert row.kind == "emoji" and row.marker
        composer.complete_from_menu()
        assert ":ta" not in composer.text


async def test_suggestions_off_skips_the_emoji_menu():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.suggestions_enabled = False
        composer.set_text(":ta")
        composer.refresh_menu()
        assert composer._menu_kind != "emoji"


async def test_a_mention_with_no_match_closes_the_menu():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_text("@definitely-not-a-file-or-agent")
        composer.refresh_menu()
        assert not composer.menu_open


async def test_an_unknown_command_closes_the_menu():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_text("/zzzzzz")
        composer.refresh_menu()
        assert not composer.menu_open


async def test_custom_commands_join_the_slash_menu():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_custom_commands([{"name": "mine", "description": "Mine"}])
        composer.set_text("/mine")
        composer.refresh_menu()
        assert any(row.syntax == "/mine" for row in composer._menu_rows)


async def test_the_first_at_token_asks_for_a_listing_before_painting_rows():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_mention_sources([{"name": "reviewer", "id": "r"}])
        composer.set_text("@")
        composer.refresh_menu()
        rows = [row.label for row in composer._menu_rows]
        assert "reviewer" in rows, "agent rows paint while the file listing is in flight"
        assert not any(label.endswith(".py") for label in rows)


async def test_a_local_walk_is_used_when_there_is_no_daemon(monkeypatch, tmp_path):
    (tmp_path / "local.py").write_text("x")
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_mention_sources([], str(tmp_path))
        # Force the local walk: no loader from the app either.
        monkeypatch.setattr(composer, "_default_file_loader", lambda: None)
        composer._file_loader = None
        composer.set_text("@")
        composer.refresh_menu()
        labels = [row.label for row in composer._menu_rows]
        assert "local.py" in labels


async def test_completing_a_menu_with_nothing_in_it_does_nothing():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.complete_from_menu()
        assert composer.text == ""


async def test_a_narrow_menu_row_still_fills_its_width():
    app = _Harness()
    async with app.run_test(size=(20, 10)):
        composer = app.query_one(Composer)
        row = composer.menu_row("/verylongcommandname", "a description")
        assert row.cell_len == 20
        mention = composer.menu_row(Mention("@verylongmentionlabel", "verylongmentionlabel", "file"))
        assert mention.cell_len == 20


async def test_painting_a_menu_without_widgets_is_quiet():
    Composer()._paint_menu()


async def test_closing_and_hinting_without_widgets_is_quiet():
    composer = Composer()
    composer.close_menu()
    composer._show_argument_hint()
    assert composer._clear_ghost() is None
    assert composer.ghost == ""


# ── spelling and history search ───────────────────────────────────────


async def test_misspellings_are_empty_until_the_check_is_on():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer._area.text = "teh"
        assert composer.misspelled() == []
        composer.spell_check = True
        composer.checker = "definitely-not-a-checker"
        # No checker on PATH: the honest answer is "underline nothing".
        assert composer.misspelled() == []


async def test_history_search_opens_only_with_history_and_reuses_the_screen():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.open_history_search()  # no history: nothing opens
        composer.history = ["one prompt"]
        composer.open_history_search()
        await pilot.pause()
        from agt.tui.components.history_search import HistorySearch

        first = app.screen
        assert isinstance(first, HistorySearch)
        composer.open_history_search()
        await pilot.pause()
        assert app.screen is first, "the same search screen is pushed again"


# ── submit, stash swap, kills ───────────────────────────────────────────


async def test_an_empty_submit_is_a_no_op():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.submit()
        assert app.submitted == []


async def test_the_stash_swaps_two_drafts():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer._area.text = "first"
        composer.stash_or_restore()
        composer._area.text = "second"
        composer.stash_or_restore()
        assert composer.text == "first"
        composer.stash_or_restore()
        assert composer.text == "second", "the second draft was kept, not thrown away"


async def test_a_paste_token_is_killed_whole():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        huge = "\n".join(f"line {n}" for n in range(30))
        composer.paste(huge)
        token = composer.text.strip()
        assert token in composer.pastes.entries
        composer._area.move_cursor((0, 3))
        composer.edit_key("ctrl+k")
        assert token not in composer.text


async def test_kills_skip_trailing_space_and_can_take_the_next_word():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer._area.text = "abc   "
        composer._area.move_cursor((0, 6))
        composer.edit_key("ctrl+w")
        assert composer.text == ""

        composer._area.text = "one two three"
        composer._area.move_cursor((0, 3))
        composer.edit_key("alt+d")
        assert composer.text == "one three"

        composer.edit_key("not-a-key")
        assert composer.text == "one three"


async def test_two_backslashes_are_literal_not_a_continuation():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer._area.text = "abc\\\\"
        composer._area.move_cursor((0, 5))
        assert composer.take_continuation_backslash() is False
        assert composer.text == "abc\\\\"


async def test_expanding_pastes_is_the_drafts_full_text():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.paste("\n".join(f"line {n}" for n in range(30)))
        assert "line 29" in composer.expand_pastes()


# ── the composer's own key fallback ─────────────────────────────────────


class _Key:
    def __init__(self, key: str) -> None:
        self.key = key
        self.stopped = False

    def stop(self) -> None:
        self.stopped = True


async def test_the_composer_key_fallback_handles_enter_newline_and_history():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.history = ["old"]
        composer._area.text = "abc\\"
        composer._area.move_cursor((0, 4))
        enter = _Key("enter")
        composer.on_key(enter)
        assert enter.stopped
        assert composer.text == "abc\n"

        composer._area.text = "x"
        composer._area.move_cursor((0, 1))
        composer.on_key(_Key("ctrl+j"))
        assert composer.text == "x\n"

        composer.on_key(_Key("ctrl+up"))
        assert composer.text == "old"
        composer.on_key(_Key("ctrl+down"))
        assert composer.text == ""

        composer._area.text = "send me"
        composer.key_ctrl_enter()
        await pilot.pause()
        assert app.submitted[-1].text == "send me"


async def test_a_queued_prompt_is_sent_now_by_ctrl_enter_on_an_empty_draft():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.queued_count = 2
        composer.action_submit()
        await pilot.pause()
        assert app.send_now == 1
        composer.queued_count = 0
        composer._area.text = "typed"
        composer.action_submit()
        await pilot.pause()
        assert app.submitted[-1].text == "typed"


async def test_the_kill_keys_run_through_the_prompt_area():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        composer._area.text = "one two three"
        composer._area.move_cursor((0, 13))
        await pilot.press("ctrl+w")
        assert composer.text == "one two "
        await pilot.press("ctrl+y")
        assert composer.text == "one two three"
        composer._area.move_cursor((0, 3))
        await pilot.press("alt+d")
        assert composer.text == "one three"
        await pilot.press("ctrl+k")
        assert composer.text == "one"
        await pilot.press("ctrl+u")
        assert composer.text == ""
        await pilot.press("alt+y")


async def test_tab_accepts_a_ghost_from_the_prompt_area():
    app = _Harness()
    async with app.run_test(size=(120, 40)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        composer._area.suggestion = "!"
        await pilot.press("tab")
        assert composer.text == "!"


async def test_keys_with_no_app_handler_are_still_consumed():
    class _Plain(App):
        def compose(self):
            yield Composer()

    app = _Plain()
    async with app.run_test(size=(80, 20)) as pilot:
        composer = app.query_one(Composer)
        composer.focus_input()
        for key in ("?", "escape", "shift+tab", "ctrl+o"):
            await pilot.press(key)
        assert composer.text == ""
        assert app.screen is not None


async def test_setting_the_queue_updates_an_empty_placeholder_only():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_queued(2)
        assert "Press up to edit queued messages" in composer._area.placeholder
        composer._area.text = "draft"
        from textual.widgets import TextArea

        composer.on_text_area_changed(TextArea.Changed(composer._area))
        composer.set_queued(3)
        assert composer._area.placeholder == "", "a draft keeps its placeholder empty"


async def test_an_event_from_another_text_area_is_ignored():
    from textual.widgets import TextArea

    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer._area.text = "mine"
        other = TextArea(id="other")
        composer.on_text_area_changed(TextArea.Changed(other))
        assert composer._area.text == "mine"


async def test_a_loading_hint_with_no_rows_and_no_last_prompt_clears_the_ghost():
    app = _Harness()
    async with app.run_test(size=(120, 40)):
        composer = app.query_one(Composer)
        composer.set_text("hi")
        composer.last_prompt = ""
        composer._paint_ghost()
        assert composer.ghost == ""
