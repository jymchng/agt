"""The question about instruction files outside the project."""

from __future__ import annotations

import logging
from typing import Any, ClassVar

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from agt.tui.components.dialog_keys import UnaskedDialog
from agt.tui.parts import construct

__all__ = ["ExternalImportsDialog", "ask_external_imports", "plain_name"]

logger = logging.getLogger(__name__)

#: Projects being asked about, so that two pages opening do not ask twice.
_asking: set[str] = set()


def plain_name(value: object) -> str:
    """A name out of the repository, unable to disguise itself on screen."""
    return "".join(char if char.isprintable() else "\N{REPLACEMENT CHARACTER}" for char in str(value))


class ExternalImportsDialog(UnaskedDialog, ModalScreen[bool]):
    component_name = "tui.external_imports_dialog"
    BINDINGS: ClassVar[list] = [("escape", "decline", "Do not load them")]
    #: It opens by itself, perhaps under an Enter meant for the prompt.
    AUTO_FOCUS = "#decline"
    DEFAULT_CSS = """
    ExternalImportsDialog { align: center middle; background: ansi_default 40%; }
    #external-imports-box { width: 90; max-width: 100%; height: auto; padding: 1 2; border: round $warning; background: ansi_default; }
    #external-imports-files { height: auto; max-height: 12; margin: 1 0; }
    """

    def __init__(self, path: str, files: list[dict]) -> None:
        super().__init__()
        self.path = path
        self.files = files

    def compose(self) -> ComposeResult:
        listing = Text()
        for index, item in enumerate(self.files):
            listing.append("\n" if index else "")
            listing.append(f"{plain_name(item.get('written'))}\n  → {plain_name(item.get('target'))}")
            listing.append(f"\n  in {plain_name(item.get('source'))}", style="dim")
        with Vertical(id="external-imports-box"):
            yield Static(
                Text(
                    f"Load instructions from outside this project?\n{plain_name(self.path)}\n\n"
                    f"Its instruction and memory files lead to {len(self.files)} outside it. Their text would be sent to the"
                    " model. Do not allow this for a project you did not write or do not trust. The answer holds"
                    " for this project, also for files it names later; /memory external changes it."
                )
            )
            with VerticalScroll(id="external-imports-files", can_focus=False):
                yield Static(listing)
            yield Button("Load external files", id="approve", variant="primary")
            yield Button("Do not load them", id="decline")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.answer(event.button.id == "approve", event.button)

    def action_decline(self) -> None:
        self.answer(False)


async def ask_external_imports(app: Any, client: Any, *, again: bool = False, **project: str) -> dict | None:
    """Ask about *project* (``session_id`` or ``workspace_path``) unless it was answered.

    *again* asks whatever the answer was. Returns the daemon's report, or None
    when it has none to give (an older daemon, a session without a workspace).
    """
    try:
        report = await client.request("instructions.external", project)
        path, files = str(report["workspace_path"]), report["files"]
        if not files or path in _asking or not (again or report["decision"] == "pending"):
            return report
        _asking.add(path)
        try:
            approve = await app.push_screen_wait(
                construct("tui.external_imports_dialog", ExternalImportsDialog, path, files)
            )
            if approve is None:  # closed without an answer
                return report
            return await client.request(
                "instructions.external.decide", {"workspace_path": path, "approve": bool(approve)}
            )
        finally:
            _asking.discard(path)
    except Exception as exc:
        logger.debug("external imports not settled: %s", exc)
        return None
