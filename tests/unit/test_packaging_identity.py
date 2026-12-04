"""The project's own entry points must resolve to *this* package.

`uvx agt` looks up a package by name on PyPI, and `agt` there is an unrelated
project ("Modular composable chatbot development"), so it cannot run this repo.
`uv run agt` resolves the console script from this checkout's environment
instead, and these tests pin the two things that make that true: the script is
declared, and importing ``agt`` from the repo root finds ``src/agt``.
"""

from __future__ import annotations

import subprocess
import sys
import tomllib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent.parent


def _pyproject() -> dict:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())


def test_the_console_script_is_declared() -> None:
    """`agt` must be a real entry point, or `uv run agt` has nothing to run."""
    scripts = _pyproject()["project"]["scripts"]
    assert scripts["agt"] == "agt.cli:main"


def test_the_distribution_is_named_agt() -> None:
    assert _pyproject()["project"]["name"] == "agt"


def test_the_declared_entry_point_is_importable_and_callable() -> None:
    from importlib import import_module

    module_name, attribute = _pyproject()["project"]["scripts"]["agt"].split(":")
    target = getattr(import_module(module_name), attribute)
    assert callable(target)


def test_importing_agt_from_the_repo_root_finds_this_checkout() -> None:
    """The trap `uv run agt` avoids: an installed copy shadowing `src/agt`."""
    result = subprocess.run(
        [sys.executable, "-c", "import agt; print(agt.__file__)"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    resolved = Path(result.stdout.strip()).resolve()
    assert resolved.is_relative_to(REPO_ROOT / "src"), resolved
    assert resolved != REPO_ROOT / "src", "that is the package directory, not a module"


def test_the_version_the_cli_reports_matches_the_package() -> None:
    """`agt version` and `packaging.version` must not drift apart."""
    from agt import __version__

    assert _pyproject()["project"]["version"] == __version__
