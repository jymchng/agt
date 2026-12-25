"""The ``?`` shortcut panel, generated from one registry (COMP-22).

Claude Code's ``?`` on an empty composer opens a panel listing the keys that
work, in the order a reader needs them, and single-column below 80 columns. The
row names Claude Code's own content and requires that the panel list *only keys
that work in this build*. That requirement is the interesting one: a key that is
advertised and does nothing is worse than a key nobody mentions, because the
user blames themselves for it.

So the registry is a claim with a test behind it (:mod:`tests.tui.test_shortcuts`):
every entry either names a real binding action, names a slash command the TUI
really has, or is a composer keystroke the composer handles itself. Anything else
fails the test rather than reaching the panel.

Claude Code's list is not copied wholesale, because two of its lines would be
lies here and one would be a duplicate:

* ``ctrl+v to paste images`` — agt has no image input (COMP-10), so offering it
  would send the user to a dialog that cannot exist.
* ``ctrl+shift+_ to undo`` — there is no draft-undo stack; Claude Code's undo is
  its rewind (``/rewind``), which agt reaches with ``esc esc``/``/rewind``.
* ``esc esc to clear input`` is listed as ``esc`` in agt, because Esc clears the
  draft and a *second* Esc interrupts a running turn — the same two steps, in
  the state a user is in when they press it.
* ``ctrl+x ctrl+k`` (stop every agent) is not listed: agt cancels a turn with
  Esc and there is no stop-every-worker key yet.
* ``!`` for shell mode is left out for now, because the composer does not send a
  ``!`` line to ``session.shell`` in this build; advertising it would send the
  user to the model instead of a shell (COMP-19 is the row that adds it).
"""

from __future__ import annotations

from dataclasses import dataclass

from agt.plugins import points
from agt.tui.keys import touched

__all__ = [
    "NARROW_WIDTH",
    "SHORTCUTS",
    "Shortcut",
    "key_column",
    "panel_rows",
    "shortcut_lines",
]

#: Below this many columns the panel is one column, as Claude Code's is.
NARROW_WIDTH = 80


@dataclass(frozen=True)
class Shortcut:
    """One line of the panel: the key, and what it does.

    Exactly one of *action*, *command* or *composer* names where the claim comes
    from, and the test insists on it: an entry with none of them is a key nobody
    implemented, and one with two is a claim that cannot be checked.
    """

    key: str
    what: str
    #: A binding action the app really has (``GLOBAL_BINDINGS`` or a page's own).
    action: str = ""
    #: A slash command the TUI really has.
    command: str = ""
    #: ``True`` for a keystroke the composer handles itself (``!``, ``/``, ``@``,
    #: ``\\``): those never reach a binding.
    composer: bool = False


#: The panel's content, in Claude Code's order: the composer's own prefixes
#: first (they are what a new user tries), then the editing keys, then the
#: app-level ones, then the pointer to customisation.
SHORTCUTS: tuple[Shortcut, ...] = (
    Shortcut("/", "for commands", composer=True),
    Shortcut("\\ then enter", "for a newline", composer=True),
    Shortcut("esc", "to clear the draft, again to interrupt", action="interrupt"),
    Shortcut("shift+tab", "to cycle permission modes", action="cycle_mode"),
    Shortcut("ctrl+o", "to see the full transcript", action="toggle_transcript"),
    Shortcut("ctrl+t", "to toggle the todo list", action="toggle_todos"),
    Shortcut("ctrl+r", "to search the history", action="history_search"),
    Shortcut("ctrl+s", "to stash the prompt", composer=True),
    Shortcut("ctrl+g", "to edit in $EDITOR", action="edit_prompt"),
    Shortcut("ctrl+c", "to clear, twice to exit", action="quit_confirm"),
    Shortcut("ctrl+d", "twice to exit", action="quit_confirm"),
    Shortcut("ctrl+z", "to suspend", action="suspend"),
    Shortcut("alt+p", "to switch model", action="model_picker"),
    Shortcut("/btw", "for a side question", command="btw"),
    Shortcut("/keybindings", "to see these keys", command="keybindings"),
)


ROWS = points.declare("tui.shortcuts", "filter", "The ? panel's lines, a tuple of agt.tui.shortcuts.Shortcut.")


def shortcuts() -> tuple[Shortcut, ...]:
    """:data:`SHORTCUTS` with the plugins' key bindings (``tui.keys``) worked in.

    A line whose key a plugin removed goes, one it rebound says what it does
    now, and a new key gets a line of its own, with its scope when that is not
    the whole app.
    """
    changed = {(scope, key): value for scope, keys in touched().items() for key, value in keys.items()}
    rows: list[Shortcut] = []
    for row in SHORTCUTS:
        place = ("composer" if row.composer else "app", "escape" if row.key == "esc" else row.key)
        if place not in changed:
            rows.append(row)
            continue
        value = changed.pop(place)
        if value is not None:
            rows.append(Shortcut(row.key, value.description or row.what, action="plugin_key"))
    for (scope, key), value in changed.items():
        if value is not None and value.show and value.description:
            where = "" if scope in ("app", "composer") else f" ({scope})"
            rows.append(Shortcut(key, f"{value.description}{where}", action="plugin_key"))
    return points.apply(ROWS, tuple(rows))


def key_column() -> int:
    """The width the key column is padded to.

    The longest key plus two spaces: a narrower column makes the "what" column
    ragged, and a wider one wastes the panel's width on a real terminal.
    """
    return max((len(shortcut.key) for shortcut in shortcuts()), default=0) + 2


def shortcut_lines() -> tuple[str, ...]:
    """The panel as plain lines: ``<key><padding><what>``.

    Plain strings rather than Rich text because two callers want them: the panel
    renders them, and the test compares them against what the app binds.
    """
    column = key_column()
    return tuple(f"{shortcut.key:<{column}}{shortcut.what}" for shortcut in shortcuts())


def panel_rows(width: int) -> tuple[list[tuple[str, str]], int]:
    """The panel's rows at *width*, and the width of the left column.

    Two columns halve the height, which is what keeps the panel off the
    scrollbar in a 120x40 terminal; below 80 columns two columns would clip both
    halves, so it becomes the single list the row asks for.
    """
    lines = shortcut_lines()
    if width < NARROW_WIDTH:
        return [(line, "") for line in lines], 0
    half = (len(lines) + 1) // 2
    left, right = lines[:half], lines[half:]
    column = max(len(line) for line in lines) + 4
    return [
        (row, right[index] if index < len(right) else "")
        for index, row in enumerate(left)
    ], column
