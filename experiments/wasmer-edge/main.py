"""The Wasmer Edge entry point: run agt's daemon as the app's only process.

An Edge app is a long-lived process, which is exactly what ``agt daemon`` is, so
the app's start command is this module and its work is to make the daemon's
prerequisites true on a host that has no ``HOME``, no ``git`` and no Unix
sockets:

1. **Make agt importable.** The image carries the repository at ``/app`` and its
   WASIX wheels in a ``--target`` directory; neither is on ``sys.path`` for a
   plain ``python main.py``. The dependency directory goes *before* ``/app/src``
   so a vendored wheel wins over anything the runtime ships.
2. **Say where the data lives.** No ``HOME`` means ``XDG_DATA_HOME`` has to be
   set explicitly, and it has to be a mounted volume if sessions are to survive
   the instance. Everything the daemon writes — the database, the log, the IPC
   token — sits under it.
3. **Say where the account is**, as a *path*: ``AGT_CHATGPT_SESSION`` names the
   credential file. A token in an environment variable would leak into
   ``/proc``, into every child's environment and into any log that dumps one.
4. **Start the daemon** and let it own the process until the platform stops it.

Nothing here is Edge-specific: ``wasmer run`` locally with the same volume
mount runs the identical code, which is what makes a local WASIX run evidence
for the deploy and not a separate path.
"""

from __future__ import annotations

import os
import pathlib
import sys

#: Where the repository is mounted in the image.
ROOT = pathlib.Path(os.environ.get("AGT_WASIX_ROOT", "/app"))
#: Where ``pip --target`` installed the WASIX wheels (see requirements.txt).
SITE = pathlib.Path(os.environ.get("AGT_WASIX_SITE", str(ROOT / ".wasix" / "site")))
#: Writable state: the database, the log and the IPC token all live under here.
DATA = pathlib.Path(os.environ.get("AGT_DATA_DIR", str(ROOT / ".wasix" / "data")))


def prepare() -> None:
    """Make the daemon startable on WASIX. Idempotent, and safe on a host.

    Every step is a *setdefault*: a value the caller supplied wins, so the same
    module runs locally with a different volume layout without being edited.
    """
    for entry in (SITE, ROOT / "src"):
        resolved = str(entry)
        if resolved not in sys.path:
            # Dependencies first: a vendored wasip1 wheel must beat whatever
            # the runtime image happens to ship for the same import name.
            sys.path.insert(0, resolved)

    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / "workspaces").mkdir(parents=True, exist_ok=True)

    # A WASIX app has no home directory, so the XDG fallbacks resolve to a temp
    # directory that does not outlive the instance. Naming the volume is what
    # turns "the daemon starts" into "the sessions are still there tomorrow".
    os.environ.setdefault("XDG_DATA_HOME", str(DATA))
    os.environ.setdefault("XDG_RUNTIME_DIR", str(DATA / "run"))
    # The account is a file path, never a token in the environment.
    os.environ.setdefault("AGT_CHATGPT_SESSION", str(DATA / "chatgpt.json"))
    # WASIX has no process groups; the backend is chosen automatically, but
    # naming it keeps a failure readable in the log instead of a silent switch.
    os.environ.setdefault("AGT_PROCESS_BACKEND", "thread")


def _health() -> None:
    """Print what the process believes about itself before the daemon starts.

    An Edge app whose only output is a daemon log is hard to diagnose: a
    platform difference shows up as "the app is up but nothing works". These
    lines are the first thing to read, and they are measured, not claimed.
    """
    import importlib.util

    def found(module: str) -> str:
        spec = importlib.util.find_spec(module)
        return "yes" if spec is not None else "NO"

    version = sys.version_info
    print(
        f"agt-wasix platform={sys.platform} "
        f"python={version.major}.{version.minor}.{version.micro}",
        flush=True,
    )
    print(
        f"agt-wasix root={ROOT} site={SITE} data={DATA} "
        f"home={'no' if not os.environ.get('HOME') else 'yes'}",
        flush=True,
    )
    print(
        "agt-wasix modules "
        + " ".join(f"{name}={found(name)}" for name in ("pydantic", "aiosqlite", "rich", "textual")),
        flush=True,
    )
    print(
        f"agt-wasix account={'present' if pathlib.Path(os.environ['AGT_CHATGPT_SESSION']).exists() else 'MISSING'} "
        f"path={os.environ['AGT_CHATGPT_SESSION']}",
        flush=True,
    )


def main(argv: list[str] | None = None) -> int:
    prepare()
    _health()
    from agt.runtime.daemon import main_daemon

    config = (argv or sys.argv[1:] or [None])[0] or os.environ.get("AGT_CONFIG")
    return main_daemon(config)


if __name__ == "__main__":
    raise SystemExit(main())
