"""Runtime package: daemon lifecycle, API routing and supervision assembly."""

from agt.runtime.daemon import main_daemon, run_daemon
from agt.runtime.lifecycle import Runtime

__all__ = ["Runtime", "main_daemon", "run_daemon"]
