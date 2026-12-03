"""Path resolution helpers shared by the config models and the loader."""

from __future__ import annotations

import os
from pathlib import Path

from agt.utils import expand_path


def config_file_path() -> Path:
    """Default configuration file path (``~/.config/agt/config.toml``)."""
    return Path.home() / ".config" / "agt" / "config.toml"


def data_dir() -> Path:
    """Runtime data directory (``~/.local/share/agt``)."""
    xdg_data = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg_data) if xdg_data else Path.home() / ".local" / "share"
    return base / "agt"


def runtime_dir() -> Path:
    """Sockets directory, honouring ``XDG_RUNTIME_DIR`` with a documented fallback."""
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        return Path(xdg_runtime) / "agt"
    return data_dir() / "runtime"


__all__ = ["config_file_path", "data_dir", "expand_path", "runtime_dir"]
