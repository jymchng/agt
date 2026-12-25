"""Launch-time choice for a workspace that has not been trusted yet."""

from __future__ import annotations

from typing import ClassVar

from textual.app import ComposeResult
from textual.containers import Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Static

from agt.tui.components.dialog_keys import UnaskedDialog


class WorkspaceTrustDialog(UnaskedDialog, ModalScreen[bool]):
    component_name = "tui.trust_dialog"
    BINDINGS: ClassVar[list] = [("escape", "decline", "Continue without trusting")]
    #: It opens by itself, perhaps under an Enter meant for the prompt.
    AUTO_FOCUS = "#decline"
    DEFAULT_CSS = """
    WorkspaceTrustDialog { align: center middle; background: ansi_default 40%; }
    #workspace-trust-box { width: 72; height: auto; padding: 1 2; border: round $warning; background: ansi_default; }
    #workspace-trust-actions { height: auto; }
    """

    def __init__(self, path: str) -> None:
        super().__init__()
        self.path = path

    def compose(self) -> ComposeResult:
        with Vertical(id="workspace-trust-box"):
            yield Static(f"Trust this workspace?\n{self.path}\n\nTrusting lets agt access files and run tools in this directory.")
            yield Button("Trust workspace", id="trust", variant="primary")
            yield Button("Continue without trusting", id="decline")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        self.answer(event.button.id == "trust", event.button)

    def action_decline(self) -> None:
        self.answer(False)
