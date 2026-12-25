"""The composer: Claude Code's prompt, fenced by two full-width rules.

There is no box and no gutter. A full-width rule sits above the prompt, the
prompt is one ``❯``-marked line between them, and a second rule closes the
frame::

    ────────────────────────────────────────────────────────────
    ❯ Ask anything… "Fix broken tests"
    ────────────────────────────────────────────────────────────
      ⏵⏵ accept edits on (shift+tab to cycle) · ? for shortcuts

The rows are drawn as text in the composer's own statics rather than as a
Textual border, so the rules run gutter to gutter and every character stays
inside the theme's glyph set (``glyphs = "ascii"`` swaps them too).

The slash menu opens above the prompt, one row per command, as the name and one
space and the description — ragged, not aligned into a column, because the
longest name would push every short row far right::

    /btw Ask a side question
    /clear Start a new session with empty context

It is not tied to the start of the prompt (COMP-15): typing ``hi /st`` offers
``/status``, and accepting it rewrites only ``/st``. A slash that does not open a
word — ``src/agt``, ``a/b``, the ``//`` of a URL — is a path, not a command, and
opens nothing. When exactly one command matches, the rest of it is drawn after
the caret as dim ghost text that Enter, Tab or Right accepts.

Every colour is a theme token and every character a theme glyph.

Keystrokes: Enter submits. Shift+Enter, Alt+Enter, Ctrl+J and backslash+Enter
insert a line break instead (COMP-01, TERM-19), so a multi-line prompt is
possible without leaving the composer. Ctrl+↑/Ctrl+↓ walk the history, and
``ctrl+p``/``ctrl+n`` do the same. Ctrl+S stashes the draft and Ctrl+S again
restores it; Ctrl+K/Ctrl+U/Ctrl+W/Alt+D kill into a ring and Ctrl+Y/Alt+Y yank
and yank-pop; a large paste collapses to one ``[Pasted text …]`` token. All of
these are Claude Code's own bindings (``tui-design.md`` §5.2), and all of them
are decided in :mod:`agt.tui.composer_text` and drawn on the footer, never in
the composer itself. Submissions are allowed while agents run; the runtime
defines the queuing semantics.
"""

from __future__ import annotations

import time
from inspect import isawaitable
from typing import ClassVar

from rich.cells import cell_len
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal
from textual.message import Message
from textual.widget import Widget
from textual.widgets import Static, TextArea

from agt.plugins import PluginVeto, points, registry
from agt.tui.commands import argument_hint, suggestions
from agt.tui.composer_text import (
    KillRing,
    PasteCache,
    Stash,
    StashedDraft,
    accept_command_token,
    collapse_pasted,
    command_ghost,
    command_token,
    sanitize_pasted,
    stripped_note,
)
from agt.tui.emoji import complete, expand_token, opens_menu, substitute, token_at
from agt.tui.mentions import (
    COMPLETION_SOURCES,
    Mention,
    MentionContext,
    collect_completions,
    collect_mentions,
    file_entries_mention,
    files_mention,
    mention_token,
)
from agt.tui.menu_window import MENU_VISIBLE_ROWS, more_rows, window_rows
from agt.tui.parts import (
    a_string,
    construct,
    declare_limit,
    filtered,
    limit,
    list_of,
    report,
    report_point,
    say,
)
from agt.tui.prompt_suggestions import (
    DEFAULT_PLACEHOLDER,
    ghost_for,
    placeholder_for,
)
from agt.tui.sanitize import sanitize
from agt.tui.shell import Outlives
from agt.tui.theme import glyphs, style

__all__ = ["Composer", "ComposerBar"]

#: How long the kill-ring hint stays up, in seconds (Claude Code: 5 s).
KILL_HINT_SECONDS = 5.0
#: The hint ``Ctrl+U`` shows, verbatim from Claude Code (``tui-design.md`` §2.1).
KILL_HINT = "ctrl+y to paste deleted text"
#: How long a notice about paste hygiene stays up, in seconds.
TOAST_SECONDS = 5.0
#: The hint a collapsed paste shows, verbatim (``ux-research.md`` §11.6).
PASTE_HINT = "paste again to expand"
#: The hint ``Ctrl+S`` shows, verbatim (``ux-research.md`` §11.3).
STASH_HINT = "draft stashed"
#: How long a change to the ``@`` token waits before the workspace listing is
#: asked for it, in seconds (COMP-17: "debounced"). Typing ``@src/agt/tui`` is
#: eleven keystrokes; without this each one would be a ``workspace.files`` round
#: trip. 150 ms is under the threshold where a person notices a delay and over
#: the fastest typing interval, so a fast typist produces one request for the
#: token rather than one per character.
MENTION_DEBOUNCE_SECONDS = declare_limit("composer.mention_seconds", 0.15)

#: Claude Code's newline keys (COMP-01, TERM-19). Enter submits; these four
#: insert a line break instead. ``enter`` is excluded on purpose.
NEWLINE_KEYS = ("shift+enter", "alt+enter", "ctrl+j")

#: The placeholder, as the reference draws it.
#: The empty prompt's example, from :mod:`agt.tui.prompt_suggestions` (COMP-24),
#: so the wording lives in one place and a session can rotate it.
PLACEHOLDER = DEFAULT_PLACEHOLDER
#: The placeholder while prompts are queued behind a running turn (COMP-28).
QUEUE_PLACEHOLDER = "Press up to edit queued messages"
#: How long Ctrl+X stays armed for the Ctrl+S half of the send-now chord.
SEND_CHORD_SECONDS = declare_limit("composer.chord_seconds", 2.0)
#: The gap between a command name and its description. Claude Code does not
#: align the descriptions into a column — the longest names
#: (``/fewer-permission-prompts``, 24 cells) would push every short row far
#: right — it puts one space after the name
#: (``captures/claude-code/07-slash-menu-builtin.txt``). Rows therefore start
#: their description at a ragged column, exactly as the reference does.
MENU_NAME_GAP = 1
#: How far the ``↑ N more`` / ``↓ N more`` rows are indented. The reference
#: indents its menu rows two cells (``  ❯ /…``, ``    /add-dir …``), so the
#: overhang count lines up under the names it counts.
MENU_MORE_INDENT = 2


KEYS = registry(
    "tui.composer.keys",
    {},
    "Key, or *, → fn(composer, event), before agt sees it. Return False to let agt handle it as usual.",
)
SUBMIT = points.declare(
    "tui.composer.submit",
    "filter",
    "The text about to be sent (context: composer, shell). NONE sends nothing; raise PluginVeto to keep the draft.",
)
PASTE = points.declare("tui.composer.paste", "filter", "Pasted text, before it is cleaned and collapsed (composer).")
HISTORY = points.declare("tui.composer.history", "filter", "The prompts Up and Ctrl+R offer, oldest first (composer).")
EMPTY = points.declare("tui.composer.placeholder", "filter", "What the empty prompt says (composer, shell).")
GHOST = points.declare("tui.composer.ghost", "filter", "The dim continuation after the caret (composer, draft).")


def _cut(text: str, width: int) -> str:
    """*text* cut to *width* cells, without an ellipsis (a description being cropped)."""
    if width <= 0:
        return ""
    out: list[str] = []
    used = 0
    for character in text:
        size = cell_len(character)
        if used + size > width:
            break
        out.append(character)
        used += size
    return "".join(out).rstrip()


class _PromptArea(TextArea):
    """The one-row prompt buffer.

    ``TextArea`` consumes ``enter`` in its own ``_on_key`` and inserts a newline
    before the event can bubble, so the composer never saw the key and pressing
    Enter could not submit. This subclass takes the key first and asks the
    composer to submit; ``ctrl+enter`` (bound on the composer, and reaching it
    because ``TextArea`` does not consume modified enter) inserts the newline.

    The cursor does not blink: a stop-start caret in the middle of a terminal
    reading flow pulls the eye away from the transcript, so it sits still.
    """

    def __init__(self, *args, **kwargs) -> None:
        super().__init__(*args, **kwargs)
        self.cursor_blink = False

    async def _on_paste(self, event) -> None:
        """Paste: clean, collapse, or expand a placeholder.

        Claude Code's rule (``ux-research.md`` §11.6, COMP-09/COMP-11): pasted
        text is stripped of invisible characters, a large paste becomes one
        atomic ``[Pasted text #N +L lines]`` token with the hint ``paste again
        to expand``, and pasting again while the whole draft is that token
        expands it in place. A small paste goes in verbatim, newlines included.
        """
        composer = self._composer()
        if composer is None:
            await super()._on_paste(event)
            return
        event.stop()
        event.prevent_default()
        composer.paste(event.text)

    async def _on_key(self, event) -> None:
        key = getattr(event, "key", None)
        composer = self._composer()
        if composer is not None:
            if KEYS.layered() and await composer.plugin_key(event):
                event.stop()
                event.prevent_default()
                return
            # The queued-prompt keys (COMP-28): Ctrl+X then Ctrl+S sends the
            # queue into the running turn now, and Up on an empty prompt takes
            # the newest queued message back for editing. Both are handled
            # here because TextArea owns the arrow keys and the printable keys.
            if key == "ctrl+x":
                event.stop()
                event.prevent_default()
                composer.arm_send_chord()
                return
            if key == "ctrl+s" and composer.send_chord_armed():
                event.stop()
                event.prevent_default()
                composer.post_message(Composer.SendQueuedNow())
                return
            if (
                key == "up"
                and composer.queued_count
                and not composer.menu_open
                and self.cursor_location[0] == 0
            ):
                event.stop()
                event.prevent_default()
                composer.post_message(Composer.TakeBackQueued())
                return
            # The kill ring, the yank and the stash are Claude Code's own
            # bindings (``tui-design.md`` §5.2). They are intercepted here
            # because TextArea binds Ctrl+U/Ctrl+K/Ctrl+W itself and would
            # otherwise perform an unnamed edit that the ring never sees.
            if key in ("ctrl+k", "ctrl+u", "ctrl+w", "alt+d", "ctrl+y", "alt+y"):
                event.stop()
                event.prevent_default()
                composer.edit_key(key)
                return
            if key == "ctrl+s":
                event.stop()
                event.prevent_default()
                composer.stash_or_restore()
                return
            if key == "ctrl+d":
                # COMP-33: with text, Ctrl+D is the editor's delete-right (what
                # TextArea binds it to); on an empty prompt it is the exit key.
                # TextArea would swallow it in both cases, so the empty case is
                # forwarded here or the footer's "twice to exit" would be false
                # whenever the composer had focus.
                if self.text:
                    await super()._on_key(event)
                    return
                event.stop()
                event.prevent_default()
                quit_handler = getattr(self.app, "action_quit_confirm_d", None)
                if quit_handler is not None:
                    quit_handler()
                return
            composer.clear_toast_on_key(key)
        if (
            composer is not None
            and key == "exclamation_mark"
            and not composer.text
        ):
            # Claude Code's shell mode (COMP-19): ``!`` on an *empty* prompt
            # switches the composer into shell mode, where the text is a command
            # for this machine rather than a message for the model. It is not a
            # printable character in that position — nothing is typed — and the
            # frame changes so the user can see which mode they are in. A ``!``
            # anywhere else is ordinary punctuation.
            event.stop()
            event.prevent_default()
            composer.enter_shell_mode()
            return
        if composer is not None and composer.menu_open:
            # The menu only owns the keys it advertises; everything else edits
            # the prompt and refreshes the list.
            if key in ("up", "down"):
                event.stop()
                event.prevent_default()
                composer.move_menu(1 if key == "down" else -1)
                return
            if key == "tab" or (key == "right" and composer.ghost):
                # Tab always accepts the highlighted row. Right accepts the ghost
                # — Claude Code's ghost text is taken with Enter, Tab *or* Right —
                # and is otherwise ordinary cursor movement, because stealing
                # Right from a prompt that is merely browsing would make the
                # arrow keys unusable while a list is open.
                event.stop()
                event.prevent_default()
                composer.complete_from_menu()
                return
            if key == "escape":
                event.stop()
                event.prevent_default()
                composer.close_menu()
                return
        if key in ("enter", "ctrl+j") and composer is not None and composer.menu_open:
            # Enter accepts the highlighted row rather than sending a
            # half-typed prompt (``captures/codex/28-at-mention-popup``:
            # ``enter/tab insert``). A half-typed ``@rev`` must never reach the
            # agent as prose. The exception is a prompt that *is* the
            # highlighted row — ``/status`` with the menu open on ``/status`` —
            # because there is nothing left to complete and Claude Code runs it
            # on that first Enter; requiring a second one is a keystroke the
            # reference does not charge (COMP-14).
            event.stop()
            event.prevent_default()
            if composer.menu_is_exact():
                composer.close_menu()
                composer.submit()
            else:
                composer.complete_from_menu()
            return
        if key in NEWLINE_KEYS:
            # Claude Code's newline keys (COMP-01, TERM-19): Shift+Enter,
            # Alt+Enter and Ctrl+J insert a line break instead of submitting.
            # ``ctrl+j`` is the newline byte ``\n``, so a terminal or
            # multiplexer that sends ``\n`` for Enter reaches this branch too —
            # and a user who *meant* to submit presses Enter again.
            event.stop()
            event.prevent_default()
            if composer is not None:
                composer.newline()
            return
        if key == "enter":
            # Enter submits, unless the line ends in an unescaped backslash:
            # Claude Code reads ``\``+Enter as "I want a newline here", so the
            # backslash is consumed rather than sent to the model.
            event.stop()
            event.prevent_default()
            if composer is not None:
                if composer.take_continuation_backslash():
                    composer.newline()
                elif composer.shell_mode:
                    # Shell mode: Enter runs the command, it does not send a
                    # message. The prompt keeps its text until the daemon
                    # answers, so a failed send does not lose what was typed.
                    composer.submit_shell()
                else:
                    composer.submit()
            return
        if key == "question_mark" and not self.text:
            # The footer advertises "? for shortcuts", but a focused TextArea
            # consumes printable keys before app bindings are consulted, so the
            # app-level binding never fires here. Only an *empty* prompt opens
            # the help modal: mid-sentence, "?" is punctuation the user meant.
            event.stop()
            event.prevent_default()
            show_help = getattr(self.app, "show_help", None)
            if show_help is not None:
                show_help()
            return
        if key in ("escape", "ctrl+c"):
            # Claude Code: Esc interrupts the running turn; Ctrl+C clears the
            # draft first and only exits on a second press. Both reach the app,
            # which owns the arm-then-quit state.
            event.stop()
            event.prevent_default()
            handler = getattr(self.app, "composer_interrupt", None)
            if handler is not None:
                handler("escape" if key == "escape" else "ctrl+c")
                return
        if key == "shift+tab":
            # Claude Code: Shift+Tab cycles permission modes from the composer.
            event.stop()
            event.prevent_default()
            handler = getattr(self.app, "cycle_permission_mode", None)
            if handler is not None:
                handler()
                return
        if key == "tab" and composer is not None:
            # Tab never moves focus (KEY-06) and it accepts a ghost suggestion
            # (COMP-24). Handled here because the screen's own ``tab`` binding
            # (``app.focus_next``) runs *after* the widget's key handler, and a
            # ``_on_tab_fallback`` hook — the obvious-looking seam — is not a
            # thing Textual calls at all.
            event.stop()
            event.prevent_default()
            await self._accept_suggestion()
            return
        if key in ("ctrl+o", "ctrl+t", "ctrl+r", "ctrl+g", "alt+p"):
            # Claude Code's global keys must work while the prompt has focus,
            # so the composer forwards them to the app rather than swallowing
            # them. The app ignores any it has no action for.
            event.stop()
            event.prevent_default()
            forward = getattr(self.app, "handle_global_key", None)
            if forward is not None:
                forward(key)
                return
        await super()._on_key(event)
        if composer is not None:
            composer.refresh_menu()

    async def _accept_suggestion(self) -> bool:
        """Adopt the ghost into the prompt; ``True`` when there was one.

        Textual inserts ``suggestion`` on Right; Claude Code also accepts it on
        Tab, and its ghost text is taken with Enter, Tab *or* Right. Doing it
        here — one method, called from both key paths — keeps the two keys from
        disagreeing about what a ghost is.
        """
        try:
            ghost = self.suggestion
        except Exception:  # pragma: no cover - not mounted yet
            return False
        if not ghost:
            return False
        # ``insert`` puts the text at the caret, which is where the ghost is
        # drawn; ``suggestion`` is then cleared by the reactive that follows the
        # changed text anyway, and doing it here makes the intent explicit.
        self.insert(ghost)
        self.suggestion = ""
        return True

    async def _on_tab_fallback(self) -> None:
        """Tab at the prompt is *not* a focus change (KEY-06, found in tmux).

        Before anything else Tab *accepts* a ghost suggestion (COMP-24), which is
        Claude Code's own binding for it; with no ghost there is nothing to
        accept and the key is swallowed (see below).

        Claude Code's prompt is the only thing that takes typing, and Tab there
        accepts a completion (``@`` maps the arrow behaviour onto Tab because
        terminals are inconsistent about it; the mention popup's own
        ``enter/tab insert`` is the same rule). With no popup open there is
        still nothing to move to: Textual's default is ``app.action_focus_next``,
        which handed the keyboard to the transcript's scroll container and left
        the composer unable to receive a character for the rest of the session —
        one stray Tab and the prompt was dead. So the fallback stays here.
        """
        # A ghost is accepted by Tab as well as Right (COMP-24). With none
        # offered, the key does nothing at all — which is the point below.
        await self._accept_suggestion()

    def _composer(self) -> Composer | None:
        """The enclosing composer, when this widget is mounted inside one."""
        node = self.parent
        while node is not None:
            if isinstance(node, Composer):
                return node
            node = node.parent
        return None


class Composer(Outlives, Widget):
    """Multiline input with history, explicit @agent addressing and slash commands."""

    DEFAULT_CSS = """
    Composer {
        height: auto;
        max-height: 60%;
        background: ansi_default;
        padding: 0;
    }
    Composer #composer-menu {
        height: auto;
        /* Eight candidate rows plus the two overhang rows (`↑ N more` above,
           `↓ N more` below), so the selected row is never drawn outside the
           popup and a truncated list says so (COMP-12). */
        max-height: 10;
        background: ansi_default;
        display: none;
    }
    Composer #composer-menu.visible { display: block; }
    Composer #composer-rule-top, Composer #composer-rule-bottom {
        height: 1;
        background: ansi_default;
    }
    Composer #composer-line {
        height: auto;
        background: ansi_default;
    }
    Composer #composer-lead {
        width: 2;
        height: 1;
        background: ansi_default;
    }
    Composer #composer-input {
        width: 1fr;
        height: 1;
        max-height: 8;
        border: none;
        background: ansi_default;
        padding: 0;
    }
    Composer #composer-hint {
        width: auto;
        height: 1;
        background: ansi_default;
    }
    Composer #composer-input .text-area--cursor { background: ansi_default; }
    """

    BINDINGS: ClassVar[list] = [
        ("ctrl+enter", "submit", "Send"),
        ("ctrl+p", "history_up", "Older prompt"),
        ("ctrl+n", "history_down", "Newer prompt"),
    ]

    class Submitted(Message):
        """Posted when the user submits input.

        ``files`` is the structured half of an ``@`` mention (COMP-17): the
        workspace paths the prompt references, as ``{"path", "kind"}`` rows, so
        the turn carries a reference the daemon can validate and read rather
        than only the words ``@src/…``. It is empty for a prompt with no file
        mention, and for a composer that was never given a listing to match
        against — the words alone are still a valid prompt.
        """

        def __init__(
            self, text: str, files: list[dict] | None = None, *, shell: bool = False
        ) -> None:
            super().__init__()
            self.text = text
            self.files = list(files or [])
            #: ``True`` for a ``!command`` shell-mode line (COMP-19): the page
            #: runs it through ``session.shell`` instead of submitting a turn.
            self.shell = shell

    class TakeBackQueued(Message):
        """Up on an empty prompt with queued messages: take the newest back."""

    class SendQueuedNow(Message):
        """Ctrl+X Ctrl+S: deliver the queued prompts to the running turn now."""

    def __init__(
        self,
        target_label: str = "session",
        *,
        mode: str = "Safe",
        model: str = "",
        effort: str = "",
        **kwargs,
    ) -> None:
        super().__init__(**kwargs)
        self.target_label = target_label
        self.mode = mode
        self.model = model
        self.effort = effort
        #: Shell mode (COMP-19): ``!`` at an empty prompt makes the text a
        #: command for this machine rather than a message for the model.
        self.shell_mode = False
        self.history: list[str] = []
        self.history_index: int | None = None
        #: The rows the popup is currently showing (empty = hidden).
        self._menu_rows: list = []
        self._menu_index = 0
        #: What an ``@`` can name: the session's agents and the workspace root.
        #: Set by the page, which is the only thing that knows them.
        self._agents: list[dict] = []
        self._workspace: str = ""
        #: Agent *definitions* the session could spawn from (``.agt/agents``).
        self._definitions: list[dict] = []
        #: The project's own slash commands, which join the ``/`` menu last.
        self._custom_commands: list[dict] = []
        #: Where the popup's token starts, and which popup it is.
        self._menu_start = 0
        #: Where the command token under the caret ends (the whole token, so an
        #: accept can replace the part typed *after* the caret too).
        self._menu_end = 0
        self._menu_kind = "command"
        #: The session's workspace listing, as ``workspace.files`` returned it
        #: (``entries``, ``truncated``, …). Empty until a fetch lands.
        self._file_entries: list[dict] = []
        self._file_listing_note: str = ""
        #: The query the cached listing was fetched for, and the pending
        #: debounce timer. Keyed by query so switching between two half-typed
        #: tokens does not refetch what is already in hand.
        self._file_query: str | None = None
        self._file_timer = None
        #: Fetches ``query -> listing``; set by the page, which owns the client.
        #: ``index`` is the page's own, never the composer's: the composer is
        #: layout, and a debounce timer that talks to the daemon would make a
        #: widget a network client.
        self._file_loader = None
        #: Whether the cached listing was truncated by the daemon's cap (a
        #: truncated listing is narrowed by a new request, a complete one is
        #: filtered locally).
        self._file_truncated = False
        #: The collapsed pastes the draft's ``[Pasted text …]`` tokens stand for.
        self.pastes = PasteCache()
        #: Every kill, so ``Ctrl+Y``/``Alt+Y`` can yank and yank-pop.
        self.kill_ring = KillRing()
        #: Where the last yank landed (start, end, text), so Alt+Y can replace
        #: it instead of appending a second copy.
        self._yank_span: tuple[tuple[int, int], tuple[int, int], str] | None = None
        #: The one draft ``Ctrl+S`` is holding.
        self.stash = Stash()
        #: ``True`` between ``Ctrl+S`` and the next key: the stash hint is up.
        self._stash_pending = False
        #: Whether prompt suggestions are on at all (``ui.prompt_suggestions``,
        #: COMP-24). The *command* ghost (COMP-15) is not affected: a user who
        #: turns suggestions off still wants `/mode` completed.
        self.suggestions_enabled = True
        #: The previous prompt, which is what a ghost continuation continues. A
        #: ghost needs a turn behind it: with no history there is nothing to
        #: continue, and the placeholder does the suggesting instead.
        self.last_prompt = ""
        #: Whether the system checker underlines misspellings (``ui.spell_check``,
        #: COMP-25). Off by default, as in the reference: the check costs a
        #: subprocess per new word, and nobody who has not asked for underlines
        #: should pay for them.
        self.spell_check = False
        #: The checker program (``ui.checker``); empty picks the first of aspell,
        #: hunspell and ispell on ``PATH``.
        self.checker = ""
        #: How many prompts the user has queued behind the running turn
        #: (COMP-28). The page owns the number -- it comes from ``turn.queue``
        #: -- and the composer only draws the hint and routes the two keys.
        self.queued_count = 0
        #: When the Ctrl+X of the send-now chord stops being armed.
        self._send_chord_until = 0.0

    # ── layout ───────────────────────────────────────────────────────────────

    def compose(self) -> ComposeResult:
        yield Static(Text(""), id="composer-menu", markup=False)
        yield Static(self._rule(), id="composer-rule-top")
        with Horizontal(id="composer-line"):
            yield Static(self._prompt_glyph(), id="composer-lead")
            yield construct(
                "tui.composer_input",
                _PromptArea,
                id="composer-input",
                placeholder=PLACEHOLDER,
                show_line_numbers=False,
                compact=True,
            )
            # The argument hint (COMP-16): after `/model` is completed, `[name]`
            # sits dim at the end of the prompt line so the user knows the
            # command wants something. Empty (and zero-width) otherwise, so it
            # never eats the typing area.
            yield Static(Text(""), id="composer-hint", markup=False)
        yield Static(self._rule(), id="composer-rule-bottom")

    def on_mount(self) -> None:
        self._redraw_frame()
        self._cap_input_height()
        # COMP-24: the empty prompt's example rotates by session seed, so two
        # sessions do not copy the same sentence at each other.
        self._area.placeholder = self.placeholder()

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        """Keep the hint explicitly tied to whether the prompt has a draft.

        The placeholder is an empty-state hint, not persistent composer chrome.
        Clearing it while text exists also keeps it from reappearing over a
        populated buffer if the TextArea is repainted after other state changes.
        """
        if event.text_area.id != "composer-input":
            return
        event.text_area.placeholder = "" if event.text_area.text else self.placeholder()

    def placeholder(self) -> str:
        """The placeholder for this composer right now.

        Shell mode gets a command prompt; message mode gets the rotating example
        when suggestions are on and the bare ``Ask anything…`` when they are not.
        """
        if self.queued_count and not self.shell_mode:
            # Claude Code: an empty prompt with a queue says what Up will do
            # (COMP-28), instead of suggesting a new prompt.
            return self._empty_words(QUEUE_PLACEHOLDER)
        seed = abs(hash(getattr(self.app, "current_session_id", "") or ""))
        return self._empty_words(
            placeholder_for(
                self.shell_mode,
                index=seed,
                enabled=self.suggestions_enabled,
            )
        )

    def _empty_words(self, text: str) -> str:
        return filtered(EMPTY, text, a_string, composer=self, shell=self.shell_mode)

    async def plugin_key(self, event) -> bool:
        """Offer a key to ``tui.composer.keys``; ``True`` when a plugin took it."""
        for name in (event.key, "*"):
            if not KEYS.layered(name):
                continue
            try:
                result = KEYS.resolve(name)(self, event)
                if isawaitable(result):
                    result = await result
                if result is not False:
                    return True
            except Exception as exc:
                report(KEYS, name, exc)
        return False

    def set_queued(self, count: int) -> None:
        """Draw *count* queued prompts' hint, without touching the queue."""
        self.queued_count = max(0, int(count))
        if not self._area.text:
            self._area.placeholder = self.placeholder()

    def arm_send_chord(self) -> None:
        """Ctrl+X was pressed: Ctrl+S within a moment sends the queue."""
        self._send_chord_until = time.monotonic() + limit("composer.chord_seconds", SEND_CHORD_SECONDS)

    def send_chord_armed(self) -> bool:
        return time.monotonic() < self._send_chord_until

    def on_resize(self) -> None:
        self._redraw_frame()
        self._cap_input_height()

    def _cap_input_height(self) -> None:
        """Grow the prompt to ``max(3, rows/3)`` rows, then scroll inside it.

        COMP-04/D16: the cap is a share of the terminal, not a constant. Eight
        rows was the old fixed cap: correct on a 24-row terminal and far too
        small on a tall one, where a long prompt started scrolling while half
        the screen was empty. Three rows is the floor, so the prompt never
        collapses to a single line on a short terminal.
        """
        try:
            rows = self.app.size.height
            self.query_one("#composer-input").styles.max_height = max(3, rows // 3)
        except Exception:  # not mounted yet, or tearing down
            return

    # ── the frame ────────────────────────────────────────────────────────────

    @property
    def _cols(self) -> int:
        return max(8, self.size.width or self.app.size.width)

    def _rule(self) -> Text:
        """A full-width rule: one ``─`` per column, gutter to gutter.

        The composer is fenced by two of these, not by the one-sided heavy bar
        of an older design: Claude Code draws a rule above the prompt and a rule
        below it, each spanning the whole frame
        (``captures/tui/06-first-exchange.txt``).
        """
        rule = Text(no_wrap=True, overflow="crop")
        rule.append(glyphs().rule * self._cols, style=style("frame"))
        return rule

    def _prompt_glyph(self) -> Text:
        """``❯``: the prompt caret in the accent.

        It always fits: ``_cols`` floors at 8, and the caret is one cell.
        """
        mark = "!" if self.shell_mode else glyphs().prompt
        return Text(mark, style=style("accent"), no_wrap=True, overflow="crop")

    def _redraw_frame(self) -> None:
        """Repaint the rows that depend on the frame's width."""
        try:
            self.query_one("#composer-rule-top", Static).update(self._rule())
            self.query_one("#composer-rule-bottom", Static).update(self._rule())
            self.query_one("#composer-lead", Static).update(self._prompt_glyph())
        except Exception:  # not mounted yet, or tearing down
            return
        if self._menu_rows:
            self._paint_menu()

    def set_mode(self, mode: str) -> None:
        """Record the session's mode.

        The composer no longer *draws* it: Claude Code's composer is a rule, a
        ``❯`` prompt and a rule, with the permission state in the footer pill
        (``captures/tui/03-welcome-120x40.txt``). The value is kept because
        callers and tests ask for it, and an unused attribute is cheaper than a
        second row that is not in the reference.
        """
        self.mode = mode

    def set_model(self, model: str, effort: str = "") -> None:
        """Record the model and its effort; the footer, not the composer, shows them."""
        self.model = model
        self.effort = effort

    def set_target(self, label: str) -> None:
        """Keep the addressing label for the submit path."""
        self.target_label = label

    # ── the slash menu ───────────────────────────────────────────────────────

    @property
    def menu_open(self) -> bool:
        """Whether the slash menu is showing rows."""
        return bool(self._menu_rows)

    def menu_is_exact(self) -> bool:
        """Whether the prompt already *is* the highlighted row.

        ``/status`` with the menu highlighting ``/status`` has nothing left to
        complete, so Enter runs it instead of inserting what is already there
        and waiting for a second press (COMP-14). A mention needs an argument
        after it, so only a ``/`` command can be exact — and the wording must
        match character for character, because ``/sta`` is a prefix the user is
        still choosing among.
        """
        if not self._menu_rows or self._menu_kind != "command":
            return False
        chosen = self._menu_rows[self._menu_index]
        return self.text.strip() == getattr(chosen, "syntax", "").strip()

    def _cursor(self) -> int:
        """The caret's index into :attr:`text` (the end when it cannot be read)."""
        try:
            row, column = self._area.cursor_location
            lines = self.text.split("\n")
            if row >= len(lines):
                return len(self.text)
            return sum(len(line) + 1 for line in lines[:row]) + column
        except Exception:
            return len(self.text)

    def _location_of(self, index: int) -> tuple[int, int]:
        """*index* into :attr:`text` as a TextArea ``(row, column)`` location."""
        index = max(0, index)
        row = 0
        remaining = index
        for line in self.text.split("\n"):
            if remaining <= len(line):
                return (row, remaining)
            remaining -= len(line) + 1
            row += 1
        return (row, remaining)

    def set_mention_sources(
        self,
        agents: list[dict],
        workspace: str = "",
        definitions: list[dict] | None = None,
    ) -> None:
        """Say what an ``@`` may name: live agents, definitions, workspace files.

        ``workspace`` is still accepted — a caller with only a local path gets
        the local walk — but the real source is
        :meth:`set_file_loader`'s daemon listing (COMP-17: the listing comes
        from the daemon, bounded and ``.gitignore``-aware, not from wherever the
        client happens to be running).
        """
        self._agents = agents or []
        self._workspace = workspace or ""
        self._definitions = definitions or []

    def set_file_loader(self, loader) -> None:
        """Give the composer a way to ask the daemon for the workspace listing.

        *loader* is ``async (query: str) -> dict`` returning
        ``workspace.files``'s answer. The composer debounces the calls
        (:data:`MENTION_DEBOUNCE_SECONDS`) and caches the last one where the
        query has not changed, so a re-render (a resize, an arrow key) never
        re-asks the daemon.
        """
        self._file_loader = loader
        self._file_query = None
        self._file_entries = []
        self._file_listing_note = ""

    def _default_file_loader(self):
        """A loader built from the app's runtime client, when there is one.

        :meth:`set_file_loader` is the explicit path and the one a page should
        take, but the composer already reaches the app for the footer's toasts
        and the Claude Code keys (`show_toast`, `composer_interrupt`,
        `handle_global_key`) — and the workspace listing is one more daemon
        fact with no other owner. Without this fallback a page that has not
        been taught about mentions silently shows the *client's* local walk
        instead of the daemon's listing, which is the difference COMP-17 is
        about. ``None`` when the app has no client or no session, in which case
        the local walk stays the answer.
        """
        app = getattr(self, "app", None)
        runtime = getattr(app, "runtime", None)
        request = getattr(runtime, "request", None)
        if request is None or not getattr(app, "current_session_id", None):
            return None

        async def load(query: str) -> dict:
            session_id = getattr(app, "current_session_id", None)
            if not session_id:
                return {"entries": [], "truncated": False, "reason": "no session"}
            payload = {
                "session_id": session_id,
                "include_dirs": True,
                "honour_gitignore": True,
                "limit": 2000,
            }
            if query:
                payload["query"] = query
            return await request("workspace.files", payload)

        return load

    def set_file_listing(self, listing: dict | None) -> None:
        """Hand the composer a listing that the page already fetched.

        Used by tests and by a page whose client is synchronous to it; the
        debounced path (:meth:`request_files`) fills the same slot.
        """
        data = listing or {}
        self._file_entries = list(data.get("entries") or [])
        self._file_truncated = bool(data.get("truncated"))
        note = ""
        if data.get("truncated"):
            note = f"{len(self._file_entries)} shown, more in the workspace"
        elif data.get("reason"):
            # The reason is the daemon's words, so it is sanitised like any
            # other daemon-sourced string before it can reach the footer.
            note = sanitize(str(data["reason"]))
        self._file_listing_note = note
        # ``""`` means "a listing is in hand" (the query it was fetched for);
        # ``None`` means "nothing has been fetched yet", which is what keeps
        # the popup from claiming an empty workspace before the first answer.
        self._file_query = str(data.get("query") or "")

    @property
    def file_listing_note(self) -> str:
        """A one-line note about the listing (truncated, or why it is empty)."""
        return self._file_listing_note

    def request_files(self, query: str) -> None:
        """Ask the page to fetch the workspace listing for *query*, debounced.

        Called on every keystroke that changes an ``@`` token. The timer is
        cancelled and replaced, so only the last query in a burst reaches the
        daemon — typing ``@src/agt/tui`` is eleven keystrokes and must not be
        eleven round trips.

        A *complete* listing (the daemon did not truncate it) is fetched once
        and then filtered locally by the matcher, so the common case is a
        single request per popup. A truncated one is re-asked per token, which
        is how a huge tree narrows without shipping all of it: the daemon's
        pre-filter does the pruning and the client still ranks.
        """
        if self._file_loader is None:
            return
        if self._file_entries and not self._file_truncated:
            return
        if query == self._file_query:
            return
        self._cancel_file_timer()
        try:
            self._file_timer = self.set_timer(
                limit("composer.mention_seconds", MENTION_DEBOUNCE_SECONDS), lambda: self._fire_file_request(query)
            )
        except Exception:  # pragma: no cover - not mounted
            self._file_timer = None
            self._fire_file_request(query)

    def _cancel_file_timer(self) -> None:
        timer = self._file_timer
        self._file_timer = None
        if timer is None:
            return
        try:
            timer.stop()
        except Exception:  # pragma: no cover - already fired
            pass

    def _fire_file_request(self, query: str) -> None:
        """Run the loader for *query* and re-render when the answer lands."""
        self._file_timer = None
        if self._file_loader is None or query == self._file_query:
            return
        self._file_query = query
        # A complete listing answers every token locally; only a truncated one
        # needs the daemon to narrow it.
        sent = query if self._file_truncated else ""
        self.run_worker(
            self._load_files(sent, query), exclusive=True, group="mention-files"
        )

    async def _load_files(self, sent_query: str, query: str) -> None:
        """Fetch the listing *sent_query* describes and repaint the popup."""
        loader = self._file_loader
        if loader is None:
            return
        try:
            listing = await loader(sent_query)
        except Exception as exc:  # the daemon refused; say so rather than blink
            self._file_entries = []
            self._file_truncated = False
            self._file_listing_note = f"workspace listing failed: {sanitize(str(exc))}"
            self.refresh_menu()
            return
        if query != self._file_query:
            return  # a newer token has already asked; this answer is stale
        self.set_file_listing({**(listing or {}), "query": query})
        self.refresh_menu()

    def set_custom_commands(self, commands: list[dict] | None) -> None:
        """Say which project commands ``/`` may offer (``.agt/commands/*.md``)."""
        self._custom_commands = commands or []

    def refresh_menu(self) -> None:
        """Show the popup matching what is typed, or hide it.

        Two prefixes open it, with the same keys, and neither is tied to the
        start of the prompt:

        * ``/`` that *opens a word* — the start of the draft or just after
          whitespace — lists slash commands (COMP-15). The caret must be inside
          that token, so a slash mid-word (``src/agt``, ``a/b``) or one followed
          by a space (``a / b``) is prose and opens nothing: popping a command
          menu while someone types a path is the bug this rule prevents.

          Shell mode is the same case in another form: after ``!`` the draft is a
          command *for this machine*, where ``/tmp`` is the first thing anyone
          types, so agt's own commands are not offered there.
        * ``@`` anywhere in the line lists agent names and workspace files —
          Claude Code's mention popup (``captures/codex/28-at-mention-popup``:
          ``enter/tab insert · esc close · ↑/↓ select``).

        Either way the completed token is remembered with its bounds, because
        accepting a row replaces only that token, not the whole prompt: mid-prompt
        completion that wiped the sentence around it would be worse than none.
        """
        # A plugin's completion source has a trigger of its own, and goes first.
        offered = collect_completions(self.text, self._cursor(), self) if COMPLETION_SOURCES else None
        if offered is not None:
            self._menu_start, self._menu_rows = offered
            self._menu_kind = "mention"
            self._menu_index = min(self._menu_index, len(self._menu_rows) - 1)
            self._paint_menu()
            self._paint_ghost()
            return
        # An emoji shortcode (COMP-21) is checked first: a prompt may mention a
        # file *and* then type ``:ta``, and the colon under the caret is what the
        # user is filtering.
        if self.suggestions_enabled:
            shortcode = token_at(self.text, self._cursor())
            if shortcode is not None and opens_menu(self.text, self._cursor()):
                start, query = shortcode
                rows = complete(query)
                if rows:
                    self._menu_start = start
                    self._menu_end = self._cursor()
                    self._menu_kind = "emoji"
                    self._menu_rows = [
                        Mention(insert=char, label=name, kind="emoji", marker=char)
                        for name, char in rows
                    ]
                    self._menu_index = 0
                    self._paint_menu()
                    self._paint_ghost()
                    return
        token = mention_token(self.text, self._cursor())
        if token is not None:
            query, start = token
            if self._file_loader is None:
                self._file_loader = self._default_file_loader()
            if self._file_query is not None:
                # COMP-17: the daemon owns the listing. Rank the rows it gave us
                # for this token, and ask for a fresh listing behind the popup so
                # a truncated one narrows; the answer repaints when it lands, so
                # the menu never blinks empty mid-round-trip.
                file_rows = file_entries_mention(self._file_entries, query)
                if self._file_loader is not None:
                    self.request_files(query)
            elif self._file_loader is not None:
                # First ``@`` of the session: nothing is cached, so ask now and
                # let the answer paint the popup.
                self.request_files(query)
                file_rows = []
            else:
                file_rows = files_mention(self._workspace or None, query)
            rows = collect_mentions(
                query, MentionContext(self._agents, self._definitions, file_rows, composer=self)
            )
            self._menu_start = start
            self._menu_kind = "mention"
            if not rows:
                self.close_menu()
                return
        else:
            if self.shell_mode:
                # Shell mode writes a command *for this machine* (COMP-19), where
                # ``/tmp`` and ``/usr/bin/env`` are paths. Offering agt's own
                # commands there would be the same mistake as offering them over
                # ``src/agt``.
                self.close_menu()
                return
            command = command_token(self.text, self._cursor())
            if command is None:
                self.close_menu()
                return
            # ``/`` alone lists every command (the ``/`` menu *is* the palette),
            # and each further letter filters it.
            rows = suggestions(command.query, self._custom_commands)
            self._menu_start = command.start
            self._menu_end = command.end
            self._menu_kind = "command"
            if not rows:
                self.close_menu()
                return
        self._menu_rows = rows
        self._menu_index = min(self._menu_index, len(rows) - 1)
        self._paint_menu()
        self._paint_ghost()

    def _show_argument_hint(self) -> None:
        """Draw ``/model [name]``'s ``[name]`` dim after the prompt (COMP-16).

        Only when the prompt is exactly one completed command name — the hint
        describes what comes *next*, so it must not appear while the user is
        still filtering (``/mo``) or has already typed an argument.
        """
        try:
            widget = self.query_one("#composer-hint", Static)
        except Exception:
            return  # not mounted yet
        try:
            hint = composer_argument_hint(self.text)
            if not hint:
                widget.update(Text(""))
                return
            painted = Text(no_wrap=True, overflow="crop")
            painted.append(f" {hint}", style=style("subtle"))
            widget.update(painted)
        except Exception:
            # A *hint* is decoration, and this runs from the key handler: a
            # theme token or a torn-down widget must never turn a keystroke into
            # a traceback over the whole UI. Clear it and carry on.
            widget.update(Text(""))

    def close_menu(self) -> None:
        """Hide the popup and forget its rows (the argument hint follows)."""
        self._menu_rows = []
        self._menu_index = 0
        self._menu_start = 0
        self._menu_end = 0
        try:
            menu = self.query_one("#composer-menu", Static)
            menu.update(Text(""))
            menu.remove_class("visible")
        except Exception:
            return
        self._show_argument_hint()
        # No popup does not mean no ghost: the prompt-suggestion ghost (COMP-24)
        # is *only* offered with the list closed, so closing has to repaint it
        # rather than clear the suggestion slot.
        self._paint_ghost()

    def _paint_ghost(self) -> None:
        """Paint the rest of an unambiguous command after the caret (COMP-15).

        The rule itself is :func:`agt.tui.composer_text.command_ghost`; this only
        hands the answer to ``TextArea.suggestion``, which draws it dim and
        inserts it on Right — so the ghost, the key that accepts it and the
        command list all come from one candidate set and cannot disagree.
        """
        candidates = (
            [row.syntax for row in self._menu_rows] if self._menu_kind == "command" else []
        )
        ghost = command_ghost(self.text, self._cursor(), candidates)
        # With no command to finish, the prompt-suggestion ghost (COMP-24): the
        # continuation of what has been typed, offered only after a turn and only
        # when the draft is ordinary prose. One suggestion slot, so the two can
        # never draw over each other.
        if not ghost:
            ghost = ghost_for(
                self.text,
                last_prompt=self.last_prompt,
                enabled=self.suggestions_enabled,
            )
        ghost = filtered(GHOST, ghost, a_string, composer=self, draft=self.text)
        try:
            self._area.suggestion = ghost
        except Exception:  # pragma: no cover - not mounted yet, or tearing down
            return

    def _clear_ghost(self) -> None:
        """Drop the ghost; used whenever the popup closes or the draft changes."""
        try:
            self._area.suggestion = ""
        except Exception:  # pragma: no cover - not mounted yet
            return

    @property
    def ghost(self) -> str:
        """The ghost text currently drawn after the caret (``""`` when none)."""
        try:
            return self._area.suggestion
        except Exception:  # pragma: no cover - not mounted yet
            return ""

    def move_menu(self, delta: int) -> None:
        """Move the menu's highlight by *delta*, wrapping at both ends."""
        if not self._menu_rows:
            return
        self._menu_index = (self._menu_index + delta) % len(self._menu_rows)
        self._paint_menu()

    def complete_from_menu(self) -> None:
        """Accept the highlighted row, replacing only the token under the caret.

        Claude Code completes in the middle of a prompt (COMP-15), so neither
        kind of row may replace the draft: a command replaces the ``/token`` the
        caret is in, a mention replaces the ``@token``, and everything typed
        before or after survives byte for byte. ``please /com| more words``
        becomes ``please /compact more words``.

        A command accepted at the *end* of the draft keeps one space after it, so
        what is typed next is the command's argument rather than a longer name.
        """
        if not self._menu_rows:
            return
        chosen = self._menu_rows[self._menu_index]
        if self._menu_kind == "command":
            text, caret = accept_command_token(
                self.text,
                chosen.syntax,
                start=self._menu_start,
                end=self._menu_end,
            )
            self._area.text = text
            self._area.move_cursor(self._location_of(caret))
            self.close_menu()
            self._show_argument_hint()
            return
        if self._menu_kind == "emoji":
            # The column holds the character; the row's label is the fold name.
            text, caret = expand_token(self.text, self._cursor(), chosen.label)
            self._area.text = text
            self._area.move_cursor(self._location_of(caret))
            self.close_menu()
            return
        text = self.text
        cursor = self._cursor()
        head, _, tail = text[: self._menu_start], text[self._menu_start : cursor], text[cursor:]
        self._area.text = f"{head}{chosen.insert} {tail}"
        self._area.move_cursor(self._location_of(len(head) + len(chosen.insert) + 1))
        self.close_menu()

    def menu_row(
        self,
        syntax: str | Mention,
        description: str = "",
        *,
        selected: bool = False,
    ) -> Text:
        """One popup row, padded to the frame width.

        A ``/`` command row is ``/name description``; a mention row is
        ``@name   kind`` with the kind right-aligned, which is how a file and an
        agent in the same list stay tellable apart at a glance.

        There is no box and no column alignment — Claude Code puts one space
        between the name and its description and lets the column go ragged
        (``captures/claude-code/07-slash-menu-builtin.txt``). The description is
        cropped rather than wrapped, because a wrapped row would break the
        one-line-per-command list.
        """
        cols = self._cols
        if isinstance(syntax, Mention):
            return self._mention_row(syntax, selected=selected)
        # Claude Code's menu has no box: each row is a selection marker, the
        # name, one space, the description, padded to the frame width
        # (``captures/tui/05-slash-suggestions.txt``: ``  ❯ /skill …`` for the
        # selected row, ``    /add-dir …`` for the rest). The marker is two
        # cells of gutter on *every* row, so selecting a row never shifts the
        # names sideways. A name longer than the budget
        # (``/fewer-permission-prompts`` in a narrow frame) and a description
        # that runs past it are both cropped, so a row is exactly ``cols`` cells
        # wide at every terminal size.
        g = glyphs()
        marker = f"{g.prompt} " if selected else "  "
        budget = max(1, cols - cell_len(marker))
        name = _cut(syntax, budget)
        room = budget - cell_len(name) - MENU_NAME_GAP
        line = Text(no_wrap=True, overflow="crop")
        line.append(marker, style=style("accent") if selected else style("muted"))
        line.append(name, style=style("accent", bold=True) if selected else style("text"))
        if room > 0:
            line.append(" " * MENU_NAME_GAP, style=style("muted"))
            line.append(_cut(description, room), style=style("muted"))
        pad = cols - cell_len(marker) - cell_len(name) - (MENU_NAME_GAP if room > 0 else 0) - (
            cell_len(_cut(description, room)) if room > 0 else 0
        )
        line.append(" " * max(0, pad))
        return line

    def _mention_row(self, mention: Mention, *, selected: bool = False) -> Text:
        """``@name`` then the kind, right-aligned, cropped to the frame.

        A workspace path carries its ``+`` mark before the path
        (``tui-design.md`` §5.4: "workspace paths marked ``+``"), which is what
        separates a file row from an agent row at a glance even at 60 columns
        where the right-hand kind may be the first thing cropped.
        """
        cols = max(1, self._cols)
        line = Text(no_wrap=True, overflow="crop")
        tail = f" {mention.detail}" if mention.detail else ""
        kind = mention.kind
        label = mention.insert
        mark = mention.marker
        # The same two-cell gutter a command row uses, so a mixed list (agents
        # and paths in one ``@`` popup) keeps one left edge and selecting a row
        # never shifts it.
        g = glyphs()
        gutter = f"{g.prompt} " if selected else "  "
        inner = cols - cell_len(gutter)
        # ``kind`` sits at the right edge; the label gets whatever is left.
        room = inner - cell_len(kind) - 1 - cell_len(tail) - (cell_len(mark) + 1 if mark else 0)
        label = _cut(label, max(1, room))
        line.append(gutter, style=style("accent") if selected else style("muted"))
        if mark:
            line.append(f"{mark} ", style=style("muted"))
        line.append(label, style=style("accent", bold=True) if selected else style("text"))
        if tail and cell_len(label) + cell_len(tail) < inner:
            line.append(tail, style=style("muted"))
        filled = cell_len(line.plain)
        if kind and filled + cell_len(kind) < cols:
            line.append(" " * (cols - filled - cell_len(kind)), style=style("muted"))
            line.append(kind, style=style("subtle"))
        pad = cols - cell_len(line.plain)
        if pad > 0:
            line.append(" " * pad)
        return line

    def _paint_menu(self) -> None:
        """Draw the visible window of rows, the highlighted one in the accent.

        The candidate list is longer than the popup, so what is drawn is a
        *window* over it (:func:`agt.tui.menu_window.window_rows`) that always
        contains the highlight — otherwise ↓ walks the selection off the bottom
        and Enter runs a row nobody can see (COMP-12, found live in tmux). Rows
        hidden above and below are counted by ``↑ N more`` / ``↓ N more``, the
        reference's own overhang row.
        """
        try:
            menu = self.query_one("#composer-menu", Static)
        except Exception:
            return
        body = Text()
        rows = self._menu_rows
        visible = max(1, limit("menu.rows", MENU_VISIBLE_ROWS))
        # The stylesheet fits agt's own number of rows and the two that count.
        menu.styles.max_height = None if visible == MENU_VISIBLE_ROWS else visible + 2
        window = window_rows(len(rows), self._menu_index, visible)
        labels = more_rows(window.above, window.below)
        lines: list[Text] = []
        if labels and window.above:
            lines.append(self._more_row(labels[0]))
        for index in range(window.first, window.last):
            row = rows[index]
            selected = index == self._menu_index
            if isinstance(row, Mention):
                lines.append(self._mention_row(row, selected=selected))
            else:
                lines.append(self.menu_row(row.syntax, row.description, selected=selected))
        if labels and window.below:
            lines.append(self._more_row(labels[-1]))
        for position, line in enumerate(lines):
            if position:
                body.append("\n")
            body.append_text(line)
        menu.update(body)
        menu.add_class("visible")

    def _more_row(self, label: str) -> Text:
        """One ``↑ N more`` / ``↓ N more`` row, indented under the entries.

        Dim, because it is a count of what is *not* there rather than an
        entry — and indented by the two cells the reference indents its rows by,
        so it reads as part of the same list.
        """
        line = Text(no_wrap=True, overflow="crop")
        line.append(" " * MENU_MORE_INDENT)
        line.append(label, style=style("subtle"))
        return line

    # ── the buffer ───────────────────────────────────────────────────────────

    def focus_input(self) -> None:
        """Put the keyboard cursor in the prompt, ready to type."""
        self._area.focus()

    def caret_location(self) -> tuple[int, int]:
        """The prompt's caret as ``(row, column)``."""
        return self._area.cursor_location

    def move_caret(self, location: tuple[int, int]) -> None:
        """Put the caret at ``(row, column)`` of the prompt."""
        self._area.move_cursor(location)

    @property
    def _area(self) -> TextArea:
        return self.query_one("#composer-input", TextArea)

    @property
    def text(self) -> str:
        return self._area.text

    def misspelled(self) -> list[tuple[int, int]]:
        """The ``(start, end)`` spans of the draft's misspellings (COMP-25).

        Empty when the feature is off or the machine has no checker — the two
        cases are deliberately indistinguishable to a caller, because in both
        the honest answer is "underline nothing" rather than a guess.
        """
        if not self.spell_check:
            return []
        from agt.tui.spellcheck import underline_spans

        return underline_spans(self.text, preferred=self.checker)

    def set_text(self, value: str) -> None:
        """Replace the prompt text and put the cursor at the end.

        The caret goes to the *end of the whole draft*, which is where a draft
        typed by a person leaves it — and where completion looks, since COMP-15
        decides from the token under the caret. A caller that set the buffer with
        the caret left at ``(0, 0)`` would be describing a different situation
        from the one on screen. Callers that want the caret elsewhere (a test of
        mid-token completion) move it themselves.
        """
        self._area.text = value
        try:
            self._area.move_cursor(self._location_of(len(value)))
        except Exception:  # pragma: no cover - cursor position is best effort
            pass

    def open_history_search(self) -> None:
        """Ctrl+R: search this session's prompt history.

        Claude Code's history search is a reverse incremental search over the
        prompts already used. The composer keeps that history locally, so the
        search opens as a small overlay listing matching prompts; picking one
        replaces the draft.
        """
        if not self.recalled():
            return
        search = getattr(self, "_history_search", None)
        if search is None:
            from agt.tui.components.history_search import HistorySearch

            self._history_search = construct("tui.history_search", HistorySearch, self, self.recalled())
            self.app.push_screen(self._history_search)
            return
        self.app.push_screen(search)

    def enter_shell_mode(self) -> None:
        """``!`` on an empty prompt: the next Enter runs a command (COMP-19).

        Claude Code's shell mode is a mode of the *prompt*, not a command: the
        frame's prompt caret becomes ``!`` so the mode is visible while typing,
        and the text is a command for this machine rather than a message for the
        model. Esc leaves it without running anything.
        """
        self.shell_mode = True
        self._area.placeholder = self._empty_words("Run a shell command…")
        self._redraw_frame()
        self._notify_toast("shell mode · Enter runs the command")

    def leave_shell_mode(self) -> None:
        """Leave shell mode and restore the message placeholder."""
        self.shell_mode = False
        self._area.placeholder = self._empty_words(PLACEHOLDER)
        self._redraw_frame()

    def submit_shell(self) -> None:
        """Post a ``!command`` line and clear the prompt (COMP-19)."""
        text = self.pastes.expand_all(self.text).strip()
        if not text:
            # An empty Enter leaves shell mode rather than running nothing: the
            # user changed their mind, and staying in the mode would surprise
            # the *next* Enter.
            self.leave_shell_mode()
            return
        outgoing = self._outgoing(text, shell=True)
        if outgoing is None:
            return
        self.history.append(text)
        self.history_index = None
        self.close_menu()
        self.pastes.clear()
        self._area.text = ""
        self.leave_shell_mode()
        if outgoing:
            self.post_message(self.Submitted(outgoing, [], shell=True))

    def _outgoing(self, text: str, *, shell: bool) -> str | None:
        """What is sent for *text*: ``""`` for nothing, ``None`` to keep the draft."""
        if not points.has("filter", SUBMIT):
            return text
        try:
            return a_string(points.apply(SUBMIT, text, composer=self, shell=shell)).strip()
        except PluginVeto as veto:
            self._notify_toast(str(veto) or "not sent")
            return None
        except Exception as exc:
            report_point(SUBMIT, exc)
            return text

    def submit(self) -> None:
        """Post the current text and clear the buffer (empty input is a no-op)."""
        text = self.text.strip()
        if not text:
            return
        # A collapsed paste is a chip in the draft and its text here: what the
        # turn receives is the pasted words, not ``[Pasted text #1 +30 lines]``
        # (COMP-09, "tokens expand to the full text on submit").
        # Shortcodes are rewritten at submit, not while typing (COMP-21): the
        # user must be able to type ``:ta``, pick from the popup or finish the
        # name by hand, and see the colon they typed until they send it.
        expanded = substitute(self.pastes.expand_all(self.text)).strip()
        outgoing = self._outgoing(expanded or text, shell=False)
        if outgoing is None:
            return
        self.history.append(expanded)
        self.history_index = None
        self.close_menu()
        self.pastes.clear()
        files = self.mentioned_files(outgoing)
        self._area.text = ""
        # The buffer is empty now, so the hint for the command just run must go
        # with it: ``/scroll-speed`` is submitted and its ``[1-10|…]`` would
        # otherwise sit under an empty composer describing nothing (COMP-16).
        self._show_argument_hint()
        if outgoing:
            self.post_message(self.Submitted(outgoing, files))

    def mentioned_files(self, text: str | None = None) -> list[dict]:
        """The workspace paths *text* mentions, as structured references.

        Only paths the daemon listing actually contains count, so a mistyped
        ``@mentions.py`` is not sent as a reference to a file that does not
        exist — the words stay as prose and the model reads them as such. An
        agent name wins over a path of the same name, because the mention is
        routed to that agent.
        """
        from agt.tui.mentions import file_references

        body = self.text if text is None else text
        return file_references(body, self._file_entries, agents=self._agents)

    # ── paste, kill ring and stash ───────────────────────────────────────────

    def _notify_toast(self, text: str, seconds: float | None = None) -> None:
        """Put *text* on the footer; silently a no-op in a bare widget."""
        shower = getattr(self.app, "show_toast", None)
        if shower is not None:
            include = {} if seconds is None else {"seconds": seconds}
            shower(say(text, "toast"), **include)

    def clear_toast_on_key(self, key: str | None) -> None:
        """Retire "until the next key" hints (``draft stashed``, the paste hint)."""
        if key in (None, "ctrl+s"):
            return
        clearer = getattr(self.app, "clear_toast", None)
        if clearer is not None and (self._stash_pending or self._toast_is_paste()):
            self._stash_pending = False
            self._paste_hint = False
            clearer()

    #: Whether the current toast is the paste hint (retired on the next key).
    _paste_hint = False

    def _toast_is_paste(self) -> bool:
        return self._paste_hint

    def paste(self, text: str) -> None:
        """Insert a paste, cleaning it and collapsing it when it is large.

        Three rules, in this order (COMP-09/COMP-11): invisible and bidi
        characters are removed with a one-line notice; a paste over the
        threshold becomes one ``[Pasted text #N +L lines]`` token with the hint
        ``paste again to expand``; and a paste that *is* the whole draft while a
        token already stands there expands that token in place.
        """
        clean, removed = sanitize_pasted(filtered(PASTE, text, a_string, composer=self))
        if not clean:
            if removed:
                self._notify_toast(stripped_note(removed), seconds=TOAST_SECONDS)
            return
        if removed:
            self._notify_toast(stripped_note(removed), seconds=TOAST_SECONDS)
        whole_draft = self.text.strip()
        if (
            len(self.pastes)
            and whole_draft in self.pastes.entries
            and self.pastes.entries[whole_draft].text == clean.rstrip("\n")
        ):
            # "Paste again to expand": the same text pasted while its own token
            # is the draft means the user wants to see it.
            expanded = self.pastes.expand(whole_draft)
            self._area.text = expanded
            self._area.move_cursor(self._location_of(len(expanded)))
            self._paste_hint = False
            return
        collapsed = collapse_pasted(clean, self.pastes.next_number())
        if collapsed is None:
            self._area.insert(clean)
            self._area.move_cursor(self._location_of(len(self.text)))
            self.refresh_menu()
            return
        token = self.pastes.add(collapsed)
        self._area.insert(token + " ")
        self._area.move_cursor(self._location_of(len(self.text)))
        self._paste_hint = True
        self._notify_toast(PASTE_HINT)
        self.refresh_menu()

    def expand_pastes(self) -> str:
        """The draft with every paste token replaced by its text."""
        return self.pastes.expand_all(self.text)

    # ── newlines ─────────────────────────────────────────────────────────────

    def newline(self) -> None:
        """Insert a line break at the caret, expanding the composer to fit.

        Claude Code's newline keys (COMP-01, TERM-19: Shift+Enter, Alt+Enter,
        Ctrl+J and ``\\``+Enter) put a ``\\n`` in the buffer and keep the draft
        unsent. The cap is ``#composer-input``'s ``max-height: 8``: past eight
        rows the interior scrolls rather than pushing the footer off screen.
        """
        self._area.insert("\n")
        self.refresh_menu()

    def take_continuation_backslash(self) -> bool:
        """Remove the ``\\`` before the caret and report whether it was there.

        ``coreutils``-style line continuation: a draft ending in an unescaped
        backslash means "the newline is part of what I am writing". The
        backslash is dropped from the draft (it is punctuation for the editor,
        not for the model) and the caller inserts the newline.
        """
        try:
            row, column = self._area.cursor_location
            line = self._area.document.get_line(row)
        except Exception:
            return False
        if column == 0 or column > len(line) or line[column - 1] != "\\":
            return False
        # An escaped backslash (``\\\\``) is a literal one, not a continuation.
        trailing = len(line[:column]) - len(line[:column].rstrip("\\"))
        if trailing % 2 == 0:
            return False
        self._area.delete((row, column - 1), (row, column))
        return True

    def edit_key(self, key: str) -> None:
        """The kill ring's own keys: kill, yank, yank-pop.

        Claude Code (``tui-design.md`` §5.2): ``Ctrl+K`` kills to the end of the
        line, ``Ctrl+U`` to the start, ``Ctrl+W``/``Alt+Backspace`` the previous
        word, ``Alt+D`` the next one, ``Ctrl+Y`` yanks and ``Alt+Y`` walks back
        through older kills. A ``[Pasted text …]`` token is killed whole.
        """
        area = self._area
        if key in ("ctrl+y", "alt+y"):
            text = self.kill_ring.yank() if key == "ctrl+y" else self.kill_ring.yank_pop()
            if not text:
                return
            if key == "alt+y" and self._yank_span is not None:
                start, end, previous = self._yank_span
                # Emacs' yank-pop replaces the text just yanked. Only when it
                # is still there untouched: any other edit since makes the
                # span meaningless, and deleting it would lose the user's text.
                if area.get_text_range(start, end) == previous:
                    area.delete(start, end)
                    area.move_cursor(start)
                self._yank_span = None
            start = area.cursor_location
            area.insert(text)
            self._yank_span = (start, area.cursor_location, text)
            area.move_cursor(self._location_of(len(self.text)))
            self.refresh_menu()
            return
        start, end = self._kill_range(key)
        if start is None or end is None or start == end:
            self._yank_span = None
            self.kill_ring.end_yank()
            return
        killed = area.get_text_range(start, end)
        area.delete(start, end)
        area.move_cursor(start)
        self._yank_span = None
        self.kill_ring.push(killed)
        if key == "ctrl+u" and killed:
            # Claude Code's own hint: the killed text is on the ring.
            self._notify_toast(KILL_HINT, seconds=KILL_HINT_SECONDS)
        self.refresh_menu()

    def _kill_range(self, key: str) -> tuple[tuple[int, int] | None, tuple[int, int] | None]:
        """The ``(start, end)`` a kill key removes, in TextArea locations."""
        area = self._area
        row, column = area.cursor_location
        line = area.document.get_line(row)
        if key == "ctrl+k":
            # A paste token dies whole, which keeps the draft from carrying
            # half a chip that no longer resolves to anything.
            for token in self.pastes.entries:
                found = line.find(token)
                if found != -1 and found <= column < found + len(token):
                    return (row, found), (row, found + len(token))
            return (row, column), (row, len(line))
        if key == "ctrl+u":
            return (row, 0), (row, column)
        if key in ("ctrl+w", "alt+backspace"):
            text = self.text
            index = self._cursor()
            start = index
            while start > 0 and text[start - 1].isspace():
                start -= 1
            while start > 0 and not text[start - 1].isspace():
                start -= 1
            return self._location_of(start), (row, column)
        if key == "alt+d":
            text = self.text
            index = self._cursor()
            end = index
            while end < len(text) and text[end].isspace():
                end += 1
            while end < len(text) and not text[end].isspace():
                end += 1
            return (row, column), self._location_of(end)
        return None, None

    def stash_or_restore(self) -> None:
        """``Ctrl+S``: put the draft aside, or bring the stashed one back.

        Claude Code's stash keeps the draft *with its cursor* and its pastes
        (COMP-07). Pressing again restores it; a second stash while the first
        is held swaps the two, which is what ``draft stashed · stash restored``
        in the reference notes describes.
        """
        held = self.stash.take()
        if held is None:
            self.stash.put(
                StashedDraft(
                    text=self.text,
                    cursor=self._area.cursor_location,
                    pastes=dict(self.pastes.entries),
                )
            )
            self._area.text = ""
            self.pastes.clear()
            self._stash_pending = True
            self._notify_toast(STASH_HINT)
            return
        current = StashedDraft(
            text=self.text,
            cursor=self._area.cursor_location,
            pastes=dict(self.pastes.entries),
        )
        self._area.text = held.text
        self.pastes.entries = dict(held.pastes)
        try:
            self._area.move_cursor(held.cursor)
        except Exception:  # a shorter draft than the old cursor assumed
            self._area.move_cursor(self._location_of(len(held.text)))
        if current.text.strip():
            # New text was typed before the restore: keep it, so a second
            # Ctrl+S swaps the two drafts rather than throwing work away
            # (``draft stashed · stash restored`` in the reference notes).
            self.stash.put(current)
        self._notify_toast(f"{STASH_HINT} {glyphs().sep} stash restored")
        self._stash_pending = True
        self.refresh_menu()

    def action_submit(self) -> None:
        """Ctrl+Enter: send the queue now when the draft is empty (COMP-30).

        With queued prompts waiting and nothing typed, the key means "deliver
        them" rather than "submit nothing"; with a draft it stays the ordinary
        submit, because that is what the user wrote.
        """
        if self.queued_count and not self.text.strip():
            self.post_message(self.SendQueuedNow())
            return
        self.submit()

    # ── history ──────────────────────────────────────────────────────────────

    def recalled(self) -> list[str]:
        """The prompts history offers, oldest first."""
        return filtered(HISTORY, list(self.history), list_of(str), composer=self)

    def history_up(self) -> None:
        history = self.recalled()
        if not history:
            return
        if self.history_index is None:
            self.history_index = len(history) - 1
        else:
            self.history_index = max(0, min(self.history_index, len(history)) - 1)
        self._area.text = history[self.history_index]

    def history_down(self) -> None:
        if self.history_index is None:
            return
        history = self.recalled()
        self.history_index += 1
        if self.history_index >= len(history):
            self.history_index = None
            self._area.text = ""
        else:
            self._area.text = history[self.history_index]

    def action_history_up(self) -> None:
        self.history_up()

    def action_history_down(self) -> None:
        self.history_down()

    # ── keys ─────────────────────────────────────────────────────────────────

    def on_key(self, event) -> None:
        """Enter submits: the composer is one prompt, not a file.

        This is the fallback for when the focus sits on the composer rather
        than its buffer (``_PromptArea._on_key`` handles the normal case). The
        rules are the same: Enter submits unless the line ends in ``\\``, and
        the newline keys never submit.
        """
        if event.key == "enter":
            event.stop()
            if self.take_continuation_backslash():
                self.newline()
            else:
                self.submit()
        elif event.key in NEWLINE_KEYS:
            event.stop()
            self.newline()
        elif event.key == "ctrl+up":
            event.stop()
            self.history_up()
        elif event.key == "ctrl+down":
            event.stop()
            self.history_down()

    def key_ctrl_enter(self) -> None:
        self.submit()

    def key_ctrl_up(self) -> None:
        self.history_up()

    def key_ctrl_down(self) -> None:
        self.history_down()


class ComposerBar(Horizontal):
    """Convenience wrapper composing target label + composer in one row."""

    DEFAULT_CSS = """
    ComposerBar { height: auto; background: ansi_default; }
    """


def composer_argument_hint(prompt: str) -> str:
    """The hint to draw for *prompt* — the rule :meth:`Composer._show_argument_hint` applies.

    Pulled out as a function so the rule can be tested without a running app:
    a hint appears only when the prompt is exactly one command name, because it
    describes what comes *next*. While the user is still typing the name
    (``/mod``) the menu is deciding; once an argument is in (``/model so``) the
    hint would be noise.
    """
    text = prompt.strip()
    if not text.startswith("/") or " " in text or text == "/":
        return ""
    return argument_hint(text[1:])
