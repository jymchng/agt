"""Coverage of the skills package's public surface (``agt.skills``).

``agt.skills`` is the re-export layer: the discovery types and the registry, so
a caller imports one name rather than the two modules behind it. The test pins
that every exported name resolves to the implementation's own object -- a
re-export that drifts from its source is the only way this file can be wrong.
"""

from __future__ import annotations

import agt.skills as skills
from agt.skills import discovery, registry


def test_the_package_re_exports_the_discovery_types_and_the_registry():
    assert skills.Skill is discovery.Skill
    assert skills.SkillSet is discovery.SkillSet
    assert skills.load_skill is discovery.load_skill
    assert skills.load_skills is discovery.load_skills
    assert skills.SkillRegistry is registry.SkillRegistry
    assert skills.MANIFEST == discovery.MANIFEST
    assert skills.SKILL_DIRS == discovery.SKILL_DIRS
    for name in skills.__all__:
        assert getattr(skills, name) is not None
