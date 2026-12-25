"""The daemon's skill registry: the last scan, and a request to repeat it.

Discovery reads the filesystem, so the *same* directories can answer differently
a minute later: a user adds ``.agt/skills/pdf/SKILL.md`` while the TUI is open
and expects ``/reload-skills`` to pick it up without restarting the daemon.
:class:`SkillRegistry` is the one place that caches the result and the one place
that forces a re-scan, so ``skills.list`` and ``skills.reload`` cannot disagree
about what is on disk.

The cache is keyed by workspace, because a skill belongs to a directory: two
sessions in two projects really do have different skill sets, and a single
global cache would show one project's skills in the other's session.
"""

from __future__ import annotations

import logging

from agt.skills.discovery import Skill, SkillSet, scan_skills, with_plugins

__all__ = ["SkillRegistry"]

logger = logging.getLogger(__name__)


class SkillRegistry:
    """Per-workspace skill discovery with an explicit reload."""

    def __init__(self, runtime=None) -> None:
        self.runtime = runtime
        #: ``workspace or ""`` → the last scan of that directory. The key is the
        #: string because ``None`` (no workspace) is a real case with its own
        #: answer: the user-level skills and nothing else.
        self._cache: dict[str, SkillSet] = {}
        #: How many scans have been run, which is what makes ``skills.reload``
        #: observably different from ``skills.list`` even when nothing changed.
        self.scans = 0

    def cached(self, workspace: str | None) -> SkillSet:
        """The last scan of *workspace*, scanning it if this is the first ask."""
        key = workspace or ""
        found = self._cache.get(key)
        if found is None:
            return self.reload(workspace)
        return with_plugins(found, workspace)

    def reload(self, workspace: str | None) -> SkillSet:
        """Re-read *workspace*'s skill directories, replacing the cached scan."""
        scanned = scan_skills(workspace)
        self._cache[workspace or ""] = scanned
        found = with_plugins(scanned, workspace)
        self.scans += 1
        logger.debug(
            "scanned %s: %d skill(s), %d diagnostic(s)",
            workspace or "<no workspace>",
            len(found),
            len(found.diagnostics),
        )
        return found

    def forget(self, workspace: str | None = None) -> None:
        """Drop the cache for *workspace*, or for every workspace."""
        if workspace is None:
            self._cache.clear()
        else:
            self._cache.pop(workspace or "", None)

    def skills(self, workspace: str | None) -> list[Skill]:
        found = self.cached(workspace)
        return [found.skills[name] for name in found.names()]

    def index(self, workspace: str | None) -> list[dict]:
        """The ``# Skills`` index the system prompt would carry, as rows.

        This is what makes :meth:`agt.instructions.InstructionLoader.system_prompt`
        take real ``skills``: only model-invocable skills are listed to the model,
        because a skill the user marked ``disable-model-invocation: true`` is one
        the model must not choose on its own.
        """
        return [
            {"name": skill.name, "description": skill.description}
            for skill in self.skills(workspace)
            if skill.model_invocable
        ]
