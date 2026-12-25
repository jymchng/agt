"""Keys a plugin adds to one of agt's dialogs.

Every dialog mixes :class:`DialogKeys` in and says which component it is, so
``tui.dialog.keys`` can name a dialog and a key together
(``"tui.model_picker:ctrl+t"``). The key is offered to the plugin before the
dialog's own bindings; with none registered it costs one look at a dict.
"""

from __future__ import annotations

import logging
from inspect import isawaitable
from typing import Any, ClassVar

from agt.plugins import registry
from agt.tui.parts import report

__all__ = ["DialogKeys"]

logger = logging.getLogger("agt.tui.dialog_keys")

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
