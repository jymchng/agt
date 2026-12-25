"""docs/plugins/reference.md is what the code says, and the other pages name what exists.

The seams come from a new process: this one may have built parts, read limits or
loaded plugins in other tests.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import agt
from agt import cli
from agt.plugins.reference import COMMAND, markdown

_DOCS = Path(__file__).parents[2] / "docs" / "plugins"
_REFERENCE = _DOCS / "reference.md"

#: A backticked name with a dot in it. Not a module, a file or an attribute.
_NAME = re.compile(r"`(?!agt\.)([a-z_]+(?:\.[a-z_]+)+)`")


@cache
def _found() -> dict[str, Any]:
    env = os.environ | {"PYTHONPATH": str(Path(agt.__file__).parents[1])}
    argv = [sys.executable, "-m", "agt", "--no-plugins", "plugins", "points", "--json"]
    done = subprocess.run(argv, capture_output=True, text=True, timeout=120, env=env)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def _first_columns() -> Iterator[tuple[str, str, str]]:
    """``(page, name, second column)`` of each name in the tables of the pages people write."""
    for page in sorted(_DOCS.glob("*.md")):
        if page == _REFERENCE:
            continue
        for row in re.findall(r"^\|(.*)\|\s*$", page.read_text(encoding="utf-8"), re.MULTILINE):
            cells = re.split(r"(?<!\\)\|", row)
            for name in _NAME.findall(cells[0]):
                yield page.name, name, cells[1].strip() if len(cells) > 1 else ""


def test_the_reference_is_what_the_code_says():
    found = _found()
    assert not found["skipped"], "these modules could not be imported, so their seams are unknown"
    current = _REFERENCE.read_text(encoding="utf-8") if _REFERENCE.exists() else ""
    # Not an assert on the two texts: a diff of the whole page hides the command.
    if current != markdown(found):
        raise AssertionError(f"docs/plugins/reference.md is stale. In this checkout, run\n\n    {COMMAND}\n")


def test_every_seam_says_what_it_is_and_where():
    found = _found()
    silent = [row["name"] for row in (*found["registries"], *found["points"]) if not row["doc"].strip()]
    assert not silent, f"give each a doc where it is declared: {silent}"
    rows = (*found["registries"], *found["points"], *found["components"])
    lost = [row["name"] for row in rows if not row["modules"]]
    assert not lost, f"declare each with its name written out, so that agt.plugins.reference finds it: {lost}"


def test_the_pages_name_seams_that_exist():
    found = _found()
    kinds = defaultdict(set)
    for point in found["points"]:
        kinds[point["name"]].add(point["kind"])
    names = {row["name"] for row in (*found["registries"], *found["components"])} | set(kinds)
    names |= {key for table in found["registries"] for key in table["keys"]}
    wrong = []
    for page, name, second in _first_columns():
        if name not in names:
            wrong.append(f"{page}: there is no table, point, component or entry {name}")
        elif second in {"event", "filter", "around"} and second not in kinds[name]:
            wrong.append(f"{page}: {name} is not of kind {second}, but {sorted(kinds[name])}")
    assert not wrong, "\n".join(wrong)


def test_components_are_listed_before_they_are_built():
    found = _found()
    built = next(table["keys"] for table in found["registries"] if table["name"] == "components")
    listed = {part["name"]: part for part in found["components"]}
    assert "workspace.git" not in built and listed["workspace.git"]["default"] == "GitAdapter"
    # Built by a helper on top of build(), and in a package without an __init__.
    assert listed["tui.status_bar"]["owners"] == ["agt"] and "tui.composer" in listed


def test_the_command_writes_the_page_and_shows_who_wraps_a_component(plugin, capsys):
    assert COMMAND.startswith("agt --no-plugins plugins points --markdown >")
    assert cli.main(["plugins", "points", "--markdown"]) == 0
    page = capsys.readouterr().out
    assert page.startswith("# Every seam, by name\n") and COMMAND in page and str(Path.home()) not in page

    plugin(lambda api: api.wrap_component("workspace.git", lambda own: own))
    assert cli.main(["plugins", "points"]) == 0
    assert "workspace.git (test-plugin)  GitAdapter" in capsys.readouterr().out
