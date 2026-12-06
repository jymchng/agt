"""The Wasmer Edge deployment files must keep matching the code.

`experiments/wasmer-edge/` ships the app a deployment actually consists of, and
`verify_deploy.py` checks it. This module runs that verifier in the suite, so a
config key that is removed, a start command pointed at a file that is renamed,
or a transport WASIX cannot bind fails a test rather than a rollout.

The verifier is deliberately a script rather than only a test: an operator who
is about to deploy can run it without pytest, on the platform, and read the same
checks. This test is the reason it stays honest.
"""

from __future__ import annotations

import importlib.util
import pathlib
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
VERIFIER = ROOT / "experiments" / "wasmer-edge" / "verify_deploy.py"


def test_the_verifier_ships() -> None:
    assert VERIFIER.exists(), f"{VERIFIER} is missing"


def test_every_deployment_check_passes() -> None:
    """The whole point: the manifest, config and entry point agree with the code."""
    result = subprocess.run(
        [sys.executable, str(VERIFIER)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "deployment checks passed" in result.stdout
    # A verifier that reported zero checks would also "pass"; the count is the
    # guard against a refactor that quietly stops checking anything.
    summary = [ln for ln in result.stdout.splitlines() if "deployment checks passed" in ln]
    passed, total = summary[-1].split()[0].split("/")
    assert passed == total, summary[-1]
    assert int(total) >= 25, summary[-1]


def test_the_config_the_app_ships_is_the_one_validated() -> None:
    """`config.toml` beside the manifest is what the daemon reads on Edge."""
    from agt.config.loader import load_config

    config = load_config(ROOT / "experiments" / "wasmer-edge" / "config.toml")
    assert config.runtime.transport == "tcp"
    assert config.runtime.tcp_port > 0
    assert str(config.runtime.database_path).startswith("/app/")


def test_the_entry_point_prepares_before_importing_agt() -> None:
    """`prepare()` sets `sys.path`; importing agt at module scope would race it."""
    spec = importlib.util.spec_from_file_location(
        "_deploy_main", ROOT / "experiments" / "wasmer-edge" / "main.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert callable(module.prepare)
    assert callable(module.main)


@pytest.mark.parametrize(
    "variable",
    ["AGT_CHATGPT_SESSION", "XDG_DATA_HOME", "XDG_RUNTIME_DIR", "AGT_PROCESS_BACKEND"],
)
def test_the_entry_point_names_each_wasix_difference(variable: str) -> None:
    """Each variable answers one measured WASIX difference; a rename breaks a deploy."""
    text = (ROOT / "experiments" / "wasmer-edge" / "main.py").read_text()
    assert variable in text, f"{variable} is no longer set by the entry point"
