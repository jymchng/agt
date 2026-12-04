"""Scheduled prompts (``/loop``): run a prompt again later or repeatedly.

A schedule is a durable row with a 5-field cron expression, an interval or a
one-shot ISO timestamp, plus the prompt to enqueue. The daemon ticks once a
minute and submits every due schedule as an ordinary turn, so a scheduled
prompt is indistinguishable from a typed one in the transcript.

Schedules are stored locally by this daemon and only fire while the daemon is
running; a schedule that came due while agt was stopped fires once on the next
tick and says so.
"""

from agt.schedules.service import ScheduleService, describe, next_run_after, parse_cron

__all__ = ["ScheduleService", "describe", "next_run_after", "parse_cron"]
