"""The command palette: Claude Code's `/` menu, drawn as a list dialog.

Reached with `/` at the start of the prompt (Claude Code has no Ctrl+P palette).

The palette is the index of everything the frame can do, so it is the same
widget as every other OpenCode list (:class:`agt.tui.components.picker.Picker`)
and not a box of its own::

    Search commands                                     esc

    Pages
      ▪ Go to Settings                                  f9
        Go to Approvals                                 f7
    Commands
        Show help                                       ?
        Switch theme                                    f10

                                           ↑↓   ok enter

The key column is read from the app's own bindings, not typed here, so a
shortcut that changes in :data:`agt.tui.app.GLOBAL_BINDINGS` changes in the
palette with it. Rows whose command has no binding simply leave the column
empty rather than inventing a key.

A row whose value is a page name navigates; one that starts with ``/`` runs as
a slash command, exactly as it would from the composer. The vocabulary itself
lives in :mod:`agt.tui.commands`, which is why the palette, the composer's
menu and ``/help`` cannot disagree about what exists.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING, ClassVar, cast

from agt.tui.commands import PALETTE_COMMANDS
from agt.tui.components.picker import Picker, PickerGroup, PickerRow

if TYPE_CHECKING:
    from agt.tui.app import AgtApp

__all__ = ["CommandPalette"]

#: The palette's title, as the reference draws it.
TITLE = "Search commands"
#: The heading over the page rows (the reference's ``Suggested``).
PAGES_GROUP = "Pages"
#: The heading over the ``/`` rows (the reference's ``System``).
COMMANDS_GROUP = "Commands"


def _page_keys(app_ref) -> dict[str, str]:
    """``{"home": "f2", ...}`` from the app's ``goto`` bindings.

    Read from the live binding table because the palette must not be a second
    place where shortcuts are declared: if ``f9`` stops opening settings, the
    palette says so without being touched.
    """
    keys: dict[str, str] = {}
    for binding in getattr(app_ref, "BINDINGS", []) or []:
        key, action = binding[0], binding[1] if len(binding) > 1 else ""
        if action.startswith("goto("):
            page = action[5:].strip("()'\" ")
            keys.setdefault(page, key)
    return keys


def _action_keys(app_ref) -> dict[str, str]:
    """The keys of the app actions the palette can trigger: ``help``, ``theme``…"""
    wanted = {"help": "help", "theme": "toggle_theme", "palette": "palette"}
    found: dict[str, str] = {}
    for binding in getattr(app_ref, "BINDINGS", []) or []:
        key, action = binding[0], binding[1] if len(binding) > 1 else ""
        for name, target in wanted.items():
            if action == target:
                found.setdefault(name, key)
    return found


class CommandPalette(Picker):
    """The palette: page navigation and slash commands, grouped and searchable."""

    component_name = "tui.command_palette"

    #: The palette's vocabulary. Not ``COMMANDS``: ``Screen`` already declares
    #: that name for Textual's command-palette providers, and overriding it with
    #: rows would break the built-in palette's provider loading.
    ENTRIES: ClassVar[Sequence[tuple[str, str]]] = PALETTE_COMMANDS

    def __init__(self, app_ref=None, **kwargs) -> None:
        super().__init__(
            app_ref,
            title=TITLE,
            placeholder="",
            groups=self._build_groups(app_ref),
            input_id="palette-input",
            list_id="palette-list",
            **kwargs,
        )

    def _build_groups(self, app_ref) -> list[PickerGroup]:
        """Split the palette's vocabulary into pages and ``/`` commands."""
        pages = _page_keys(app_ref)
        actions = _action_keys(app_ref)
        page_rows: list[PickerRow] = []
        command_rows: list[PickerRow] = []
        for command, label in self.ENTRIES:
            if command.startswith("/"):
                key = actions.get(command[1:], "")
                command_rows.append(PickerRow(command, label, key))
            else:
                page_rows.append(PickerRow(command, label, pages.get(command, "")))
        groups: list[PickerGroup] = []
        if page_rows:
            groups.append(PickerGroup(PAGES_GROUP, page_rows))
        if command_rows:
            groups.append(PickerGroup(COMMANDS_GROUP, command_rows))
        return groups

    def _activate(self, row: PickerRow) -> None:
        """Run the chosen command, then close — the page underneath may change."""
        # ``agt_app`` is the AgtApp a page handed in (or the mounted app): the
        # cast is at the boundary where Textual only knows it as ``App``.
        app = cast("AgtApp", self.agt_app if self.agt_app is not None else self.app)
        if row.value.startswith("/"):
            app.run_worker(app.run_slash_command(row.value), exclusive=False)
        else:
            navigator = app.navigator
            assert navigator is not None  # the app is mounted when a row runs
            app.run_worker(navigator.navigate(row.value), exclusive=False)
        self.close()

    def _execute_highlighted(self) -> None:
        """Choose the highlighted row (the name this method had before the picker).

        Kept because ``enter`` on the search line and callers of the old
        palette both mean "run what is selected"; :meth:`Picker._activate_highlighted`
        is the shared implementation.
        """
        self._activate_highlighted()
