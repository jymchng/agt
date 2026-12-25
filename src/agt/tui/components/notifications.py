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

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from agt.plugins import registry
from agt.tui.components.status_bar import StatusBar
from agt.tui.parts import lookup, report

__all__ = [
    "StatusBar",  # re-exported for backward compatibility
    "notice_for",
    "notify_runtime_event",
]

#: How long the approval prompt stays on screen, in seconds.
_APPROVAL_TIMEOUT = 6


@dataclass(frozen=True)
class Notification:
    """The news one kind of runtime event makes.

    *build* gets the event's envelope and returns ``(severity, message, actions)``,
    or ``None`` for an event that is not worth a line after all.
    """

    build: Callable[[Mapping[str, Any]], tuple[str, str, str] | None]
    #: The user preference that switches it off; empty means it is always shown.
    preference: str = ""
    timeout: float | None = None


def _approval(envelope: Mapping[str, Any]) -> tuple[str, str, str]:
    payload = _as_mapping(envelope.get("payload"))
    return ("warning", f"approval requested: {payload.get('operation', '?')}", "review")


_OWN_NEWS: dict[str, Notification] = {
    "agent.completed": Notification(
        lambda envelope: ("information", f"agent {envelope.get('agent_id', '')} completed", ""),
        "agent_completed",
    ),
    "agent.failed": Notification(
        lambda envelope: ("error", f"agent {envelope.get('agent_id', '')} failed", ""), "agent_failed"
    ),
    "permission.requested": Notification(_approval, "permission_requested", _APPROVAL_TIMEOUT),
}
NEWS = registry(
    "tui.notifications", _OWN_NEWS, "Runtime event type → Notification(build, preference, timeout)."
)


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
    event_type = str(data.get("event_type", ""))
    news = lookup(NEWS, event_type, None, Notification)
    if news is None or (news.preference and not prefs.get(news.preference, True)):
        return None
    try:
        outcome = news.build(data)
        if outcome is None:
            return None
        severity, message, actions = outcome
        return str(severity), str(message), str(actions)
    except Exception as exc:
        own = _OWN_NEWS.get(event_type)
        if news is own:
            raise
        report(NEWS, event_type, exc)
        return own.build(data) if own is not None else None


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
    news = lookup(NEWS, str(_as_mapping(envelope).get("event_type", "")), None, Notification)
    if news is not None and news.timeout is not None:
        keywords["timeout"] = news.timeout
    try:
        app.notify(message, **keywords)
    except Exception:
        return
