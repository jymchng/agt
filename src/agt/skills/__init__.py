"""Skills: ``SKILL.md`` packages the user lists, reloads and (later) invokes.

A skill is a directory with a ``SKILL.md`` in it: the frontmatter declares the
``name`` and the ``description``, and the body is what the skill does. Claude
Code discovers skills in a project and a user directory, lists them with
``/skills`` and re-reads them with ``/reload-skills`` (the spec's EXT-04,
EXT-05 and CMD-37), which is what :mod:`agt.skills.discovery` implements here.

The scan is filesystem-only: the daemon reads the directories, the TUI asks the
daemon through ``skills.list`` / ``skills.reload``. Nothing in agt's own process
decides what a skill is, so every client sees the same set.
"""

from agt.skills.discovery import (
    MANIFEST,
    SKILL_DIRS,
    Skill,
    SkillSet,
    load_skill,
    load_skills,
)
from agt.skills.registry import SkillRegistry

__all__ = [
    "MANIFEST",
    "SKILL_DIRS",
    "Skill",
    "SkillRegistry",
    "SkillSet",
    "load_skill",
    "load_skills",
]
