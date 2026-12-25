"""Keys a plugin adds to one of agt's dialogs.

Every dialog mixes :class:`DialogKeys` in and says which component it is, so
``tui.dialog.keys`` can name a dialog and a key together
(``"tui.model_picker:ctrl+t"``). The key is offered to the plugin before the
dialog's own bindings; with none registered it costs one look at a dict.
"""

from __future__ import annotations

import logging
import time
from inspect import isawaitable
from typing import Any, ClassVar

from agt.plugins import registry
from agt.tui.parts import declare_limit, limit, report

__all__ = ["DialogKeys", "UnaskedDialog"]

logger = logging.getLogger("agt.tui.dialog_keys")

#: How long a dialog that opens by itself takes no answer.
SETTLE_SECONDS = declare_limit("dialog.settle_seconds", 0.5)

clock = time.monotonic

KEYS = registry(
    "tui.dialog.keys",
    {},
    '"<component>:<key>" → fn(dialog), run when the key is pressed in that dialog. Return False to let agt act too.',
)


class DialogKeys:
    """Mixin of a dialog whose keys plugins may add to."""

    #: The name the dialog is constructed under (``components``).
    component_name: ClassVar[str] = ""

    async def on_key(self, event: Any) -> None:
        if not KEYS.layered():
            return
        name = f"{self.component_name}:{event.key}"
        if not KEYS.layered(name):
            return
        try:
            result = KEYS.resolve(name)(self)
            if isawaitable(result):
                result = await result
        except KeyError:
            return
        except Exception as exc:
            logger.debug("dialog key %s failed", name, exc_info=True)
            report(KEYS, name, exc)
            return
        if result is not False:
            event.stop()
            event.prevent_default()


class UnaskedDialog(DialogKeys):
    """A dialog that opens by itself, so perhaps under the user's typing.

    An answer counts only once the dialog :meth:`settled`: a moment after it was
    first drawn, and after the last character typed at it, so that the Enter
    which ends a sentence answers nothing.
    """

    _quiet_since: float | None = None

    def on_mount(self) -> None:
        self.call_after_refresh(self._restart)  # ty: ignore[missing-attribute]

    async def on_key(self, event: Any) -> None:  # with DialogKeys' own: Textual calls both
        if event.is_printable and event.key != "space":
            self._restart()

    def _restart(self) -> None:
        self._quiet_since = clock()

    def settled(self) -> bool:
        since = self._quiet_since
        return since is not None and clock() - since >= limit("dialog.settle_seconds", SETTLE_SECONDS)

    def answer(self, value: Any, button: Any = None) -> None:
        """Close with *value*, or do nothing while the dialog has not settled."""
        if self.settled():
            self.dismiss(value)  # ty: ignore[missing-attribute]
        elif button is not None:
            # Not pressed after all; Textual would also swallow the next press.
            button.remove_class("-active")
