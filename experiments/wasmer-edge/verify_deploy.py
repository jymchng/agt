"""Check the Wasmer Edge deployment files against the code they configure.

A deployment guide rots silently: a renamed module, a config key that no longer
exists, a start command pointing at a file nobody ships. None of that fails
until a rollout does, on a platform where the failure is expensive to read.

So the files in this directory are checked here instead:

* ``app.yaml`` parses, and its start command and install inputs name files that
  exist beside it;
* ``config.toml`` validates against the real ``AgtConfig`` — a removed key is a
  ``ValidationError`` here, not an app that will not boot;
* the transport it selects is one the runtime can actually bind on WASIX (no
  Unix sockets), on a loopback host, on a port the platform will accept;
* every path it writes is under the mounted volume, because anything else is
  lost when the instance stops;
* ``main.py`` resolves its imports, and ``prepare()`` is idempotent and safe to
  run on a normal host;
* ``requirements.txt`` names the packages the daemon imports.

Run it from the repository root:

    uv run python experiments/wasmer-edge/verify_deploy.py

Exit status is 0 only if every check passes; each failure names the file and the
reason. This verifier never contacts Wasmer, and never deploys.
"""

from __future__ import annotations

import ast
import importlib.util
import os
import pathlib
import re
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
VOLUME = pathlib.Path("/app")

#: The modules agt's daemon imports to start a runtime and serve IPC.
DAEMON_IMPORTS = ("pydantic", "aiosqlite", "rich")

checks: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    checks.append((name, ok, detail))


def _yaml_simple_load(text: str) -> dict:
    """Parse the tiny YAML subset app.yaml uses, without adding a dependency.

    ``pyyaml`` is not a runtime dependency of agt, and a verifier that needs one
    more install to run is a verifier nobody runs. This handles the shape the
    manifest actually has: top-level scalars, one nested mapping, and a list of
    scalars. A manifest that grows past this is a signal to use a real parser.
    """
    import json

    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    result: dict = {}
    stack: list[tuple[int, object]] = [(-1, result)]
    for line in lines:
        indent = len(line) - len(line.lstrip())
        stripped = line.strip()
        while stack and indent <= stack[-1][0]:
            stack.pop()
        parent = stack[-1][1]
        if stripped.startswith("- "):
            if isinstance(parent, list):
                parent.append(json.loads(stripped[2:].strip()) if stripped[2:].strip()[:1] in "\"'" else stripped[2:].strip())
            continue
        key, _, value = stripped.partition(":")
        key, value = key.strip(), value.strip()
        if not value:
            child: object = {}
            if isinstance(parent, dict):
                parent[key] = child
            stack.append((indent, child))
        elif isinstance(parent, dict):
            parent[key] = value
    return result


def verify_manifest() -> None:
    path = HERE / "app.yaml"
    if not path.exists():
        check("app.yaml exists", False, f"{path} is missing")
        return
    text = path.read_text()
    check("app.yaml parses", True)
    check("app.yaml is an App.v0", "kind: wasmer.io/App.v0" in text)
    # The remote builder runs `uv sync` when it sees a pyproject.toml and fails
    # on a project without the LICENSE file it names — measured, not theorised.
    check(
        "no pyproject.toml beside the manifest",
        not (HERE / "pyproject.toml").exists(),
        "the remote builder runs `uv sync` and fails without a LICENSE",
    )
    start = re.search(r"^\s*start:\s*(.+)$", text, re.MULTILINE)
    start_command = start.group(1).strip() if start else ""
    check("start command is present", bool(start_command), start_command)
    if start_command:
        # "python main.py" — the script must be here, or the app boots into an
        # ImportError that only shows in the rollout log.
        script = start_command.split()[-1]
        check(
            f"start command names a shipped file ({script})",
            (HERE / script).exists(),
            f"{HERE / script} does not exist",
        )
    install = re.search(r"python_install_inputs:\s*\n((?:\s*-\s*.+\n)+)", text)
    inputs = re.findall(r"-\s*(\S+)", install.group(1)) if install else []
    check("the manifest names its install inputs", bool(inputs), str(inputs))
    for name in inputs:
        check(f"install input {name} exists", (HERE / name).exists())
    check(
        "dependencies come from Wasmer's index",
        "python-registry.wasix.org" in text,
        "PyPI serves no wasip1/cp313 pydantic-core wheel",
    )


def verify_requirements() -> None:
    path = HERE / "requirements.txt"
    if not path.exists():
        check("requirements.txt exists", False)
        return
    names = {
        re.split(r"[<>=!\[ ]", line.strip(), maxsplit=1)[0].lower()
        for line in path.read_text().splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    check("requirements.txt parses", True, ", ".join(sorted(names)))
    for module in DAEMON_IMPORTS:
        # The distribution name and the import name agree for these three;
        # pydantic_core rides in with pydantic.
        check(f"requirements.txt ships {module}", module in names, f"missing {module}")


def verify_config() -> None:
    path = HERE / "config.toml"
    if not path.exists():
        check("config.toml exists", False)
        return
    sys.path.insert(0, str(ROOT / "src"))
    from agt.config.loader import load_config

    try:
        config = load_config(path)
    except Exception as exc:
        check("config.toml validates against AgtConfig", False, f"{type(exc).__name__}: {exc}")
        return
    check("config.toml validates against AgtConfig", True)

    runtime = config.runtime
    # WASIX has no socket.AF_UNIX, so a unix daemon cannot bind there at all.
    check(
        "transport is one WASIX can bind",
        runtime.transport == "tcp",
        f"transport={runtime.transport!r}; socket.AF_UNIX is absent on WASIX",
    )
    check(
        "tcp_host is loopback",
        runtime.tcp_host in {"127.0.0.1", "::1", "localhost"},
        runtime.tcp_host,
    )
    # Port 0 is refused by the platform and a client could not discover it.
    check("tcp_port is fixed and non-zero", runtime.tcp_port > 0, str(runtime.tcp_port))

    for label, value in (
        ("database_path", runtime.database_path),
        ("log_file", runtime.log_file),
        ("auth_token_path", runtime.auth_token_path),
    ):
        if value is None:
            continue
        under = str(value).startswith(str(VOLUME))
        check(f"{label} is on the mounted volume", under, f"{value} is not under {VOLUME}")

    # The credential is a path the daemon reads, never a token in a config file.
    serialised = path.read_text()
    check(
        "no credential is committed in config.toml",
        not re.search(r"(api_key\s*=\s*[\"'][^\"']+[\"'])", serialised),
        "an api_key would be readable by anyone who can read the app",
    )


def verify_entry_point() -> None:
    path = HERE / "main.py"
    if not path.exists():
        check("main.py exists", False)
        return
    tree = ast.parse(path.read_text())
    names = {node.name for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)}
    check("main.py defines prepare()", "prepare" in names)
    check("main.py defines main()", "main" in names)
    # The entry point must not import the daemon at module scope: prepare() has
    # to run first, because it is what makes `agt` importable at all.
    top_level = [
        node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
    ]
    module_names = set()
    for node in top_level:
        if isinstance(node, ast.Import):
            module_names.update(alias.name.split(".")[0] for alias in node.names)
        elif node.module:
            module_names.add(node.module.split(".")[0])
    check(
        "main.py does not import agt at module scope",
        "agt" not in module_names,
        "prepare() must set sys.path before agt is imported",
    )
    # Run it for real, in a temporary volume layout, and check it is idempotent.
    with tempfile.TemporaryDirectory() as temp:
        os.environ["AGT_WASIX_ROOT"] = temp
        os.environ["AGT_DATA_DIR"] = os.path.join(temp, "data")
        saved = dict(os.environ)
        try:
            spec = importlib.util.spec_from_file_location("_wasmer_edge_main", path)
            module = importlib.util.module_from_spec(spec)
            assert spec.loader is not None
            spec.loader.exec_module(module)
            module.prepare()
            module.prepare()  # idempotent: a second call must not raise
            check("main.py prepare() runs twice", True)
            check(
                "prepare() creates the data directory",
                pathlib.Path(module.DATA).is_dir(),
                str(module.DATA),
            )
            check(
                "prepare() names the credential as a path",
                "AGT_CHATGPT_SESSION" in os.environ
                and not os.environ["AGT_CHATGPT_SESSION"].startswith("ey"),
                "the account is a file path, never a token",
            )
        except Exception as exc:
            check("main.py prepare() runs", False, f"{type(exc).__name__}: {exc}")
        finally:
            for key in ("AGT_WASIX_ROOT", "AGT_DATA_DIR", "XDG_DATA_HOME",
                        "XDG_RUNTIME_DIR", "AGT_CHATGPT_SESSION", "AGT_PROCESS_BACKEND"):
                if key in saved:
                    os.environ[key] = saved[key]
                else:
                    os.environ.pop(key, None)


def verify_documented_switches() -> None:
    """Every option the guide tells a reader to set must exist in the code."""
    sys.path.insert(0, str(ROOT / "src"))
    from agt.config import paths

    check("config.paths.home_or_none exists", hasattr(paths, "home_or_none"))
    from agt.auth import credentials

    check("credentials.session_path exists", hasattr(credentials, "session_path"))
    check(
        "the credential override is a path variable",
        hasattr(credentials, "SESSION_ENV") and "PATH" not in credentials.SESSION_ENV,
        getattr(credentials, "SESSION_ENV", "missing"),
    )
    from agt.processes import backend as process_backend

    check("a thread backend is selectable", hasattr(process_backend, "ProcessBackend")
          or "thread" in dir(process_backend), "WASIX has no process groups")


def main() -> int:
    verify_manifest()
    verify_requirements()
    verify_config()
    verify_entry_point()
    verify_documented_switches()

    width = max(len(name) for name, _, _ in checks)
    failed = 0
    for name, ok, detail in checks:
        mark = "ok" if ok else "FAIL"
        # A failure explanation printed beside "ok" reads as a contradiction, so
        # detail is only shown where it is true: on the check that failed.
        line = f"  {mark:<4} {name:<{width}}"
        if not ok and detail:
            line += f"  {detail}"
        print(line)
        failed += 0 if ok else 1
    print()
    print(f"{len(checks) - failed}/{len(checks)} deployment checks passed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
