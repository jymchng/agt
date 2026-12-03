"""Notification helpers: the one place runtime events become user-visible news.

Visual contract
---------------
* A notification is a Toast raised by Textual, but its wording and its severity
  are decided here, once, so the same event reads the same however it arrives.
* ``agent.completed`` → information, ``agent completed``; ``agent.failed`` →
  error, ``agent failed``; ``permission.requested`` → warning,
  ``approval requested: <operation>`` with a six-second timeout, long enough to
  read and short enough not to nag.
* Every notification kind can be switched off in the user's preferences; a
  missing key means enabled.
* :class:`StatusBar` now lives in :mod:`agt.tui.components.status_bar` and is
  re-exported here for backward compatibility, so both import paths give the
  same class.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agt.tui.components.status_bar import StatusBar

__all__ = [
    "StatusBar",  # re-exported for backward compatibility
    "notice_for",
    "notify_runtime_event",
]

#: Preference key guarding each notifiable event type.
_PREFERENCE_KEYS: dict[str, str] = {
    "agent.completed": "agent_completed",
    "agent.failed": "agent_failed",
    "permission.requested": "permission_requested",
}

#: How long the approval prompt stays on screen, in seconds.
_APPROVAL_TIMEOUT = 6


def _as_mapping(value: Any) -> Mapping:
    """*value* if it is a mapping, else an empty one, so lookups never raise."""
    return value if isinstance(value, Mapping) else {}


def notice_for(envelope: dict, preferences: dict) -> tuple[str, str, str] | None:
    """The notice an event deserves, or ``None`` when it deserves none.

    Returns ``(severity, message, actions)`` where *severity* is one of
    ``information``, ``error``, ``warning`` or ``success``, *message* is the
    finished sentence shown to the user and *actions* is a short free-form hint
    (empty when the notice carries none). Unknown event types, disabled
    preferences and malformed envelopes all give ``None``, so a caller can
    dispatch every envelope through here without guarding.
    """
    data = _as_mapping(envelope)
    prefs = _as_mapping(preferences)
    event_type = data.get("event_type", "")
    agent_id = data.get("agent_id", "")
    payload = _as_mapping(data.get("payload"))

    key = _PREFERENCE_KEYS.get(str(event_type))
    if key is None or not prefs.get(key, True):
        return None

    if event_type == "agent.completed":
        return ("information", f"agent {agent_id} completed", "")
    if event_type == "agent.failed":
        return ("error", f"agent {agent_id} failed", "")
    return ("warning", f"approval requested: {payload.get('operation', '?')}", "review")


def notify_runtime_event(app, envelope: dict, preferences: dict) -> None:
    """Raise a Textual notification for a notable runtime event.

    The message, the severity and the timeout are taken from
    :func:`notice_for`, so dispatch and wording never drift apart. A quiet
    event, an app that cannot notify or a ``notify`` signature that differs
    from Textual's is swallowed: event dispatch must never fail because a toast
    could not be drawn.
    """
    outcome = notice_for(envelope, preferences)
    if outcome is None:
        return
    severity, message, _actions = outcome
    keywords: dict[str, Any] = {"severity": severity}
    if _as_mapping(envelope).get("event_type") == "permission.requested":
        keywords["timeout"] = _APPROVAL_TIMEOUT
    try:
        app.notify(message, **keywords)
    except Exception:
        return
