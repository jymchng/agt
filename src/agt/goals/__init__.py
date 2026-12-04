"""Session goals: a condition the runtime keeps working towards.

A goal is a one-line condition (``/goal tests pass``). After every turn the
runtime asks the *same* model whether the condition now holds; if not, it
queues another turn saying what is still missing. The loop is bounded so a
goal cannot spin forever, and it stops as soon as the user takes over.
"""

from agt.goals.service import GoalService

__all__ = ["GoalService"]
