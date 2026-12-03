"""Retry accounting and dead-lettering."""

from __future__ import annotations

from agt.broker.queues import Message


def should_dead_letter(message: Message) -> bool:
    """True when the message exhausted its delivery budget.

    ``max_retries`` counts *total delivery attempts* (first delivery +
    redeliveries). A value of 0 means a single attempt.
    """
    return message.retries > message.max_retries


def attempts_left(message: Message) -> int:
    return max(0, message.max_retries + 1 - message.retries)


def redelivery_reason(reason: str) -> str:
    """Normalise a reason string for events/logs."""
    return reason or "unknown"
