"""Daemon entry point: runs the runtime standalone, independent of any TUI."""

from __future__ import annotations

import asyncio
import logging
import os
import signal
from pathlib import Path

from agt import __version__
from agt.config import ensure_directories, load_config
from agt.runtime.lifecycle import Runtime
from agt.utils import setup_logging

logger = logging.getLogger(__name__)


def _pid_file(socket_path: Path) -> Path:
    return socket_path.parent / "agt.pid"


async def run_daemon(config_path: str | None = None, *, monitor_enabled: bool = True) -> int:
    """Run the agt daemon until SIGTERM/SIGINT or an explicit shutdown request."""
    logger.info("agt daemon %s starting (pid=%d)", __version__, os.getpid())
    runtime: Runtime | None = None
    stop_signal = asyncio.Event()
    pid_file: Path | None = None
    grace = 5.0
    exit_code = 0
    try:
        config = load_config(config_path)
        ensure_directories(config)
        setup_logging(config.runtime.log_level, config.runtime.log_file)
        grace = config.runtime.shutdown_grace_seconds
        runtime = Runtime(config, monitor_enabled=monitor_enabled, config_path=config_path)

        def _handle_signal(sig_name: str) -> None:
            logger.info("received %s; initiating graceful shutdown", sig_name)
            stop_signal.set()

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, _handle_signal, sig.name)
            except (NotImplementedError, RuntimeError):
                pass

        pid_file = _pid_file(config.runtime.socket_path)
        pid_file.parent.mkdir(parents=True, exist_ok=True)
        pid_file.write_text(str(os.getpid()))

        await runtime.start()
        # Exit when signalled OR when the runtime was stopped through the API.
        while not stop_signal.is_set() and runtime._running:
            await asyncio.sleep(0.2)
    except Exception as exc:
        logger.error("daemon failed: %s", exc)
        if not isinstance(exc, KeyboardInterrupt):
            exit_code = 1
    finally:
        if runtime is not None:
            await runtime.shutdown(grace)
        if pid_file is not None:
            pid_file.unlink(missing_ok=True)
    return exit_code


def main_daemon(config_path: str | None = None) -> int:
    """Synchronous wrapper used by the CLI ``agt daemon`` command."""
    try:
        return asyncio.run(run_daemon(config_path))
    except KeyboardInterrupt:
        return 0
