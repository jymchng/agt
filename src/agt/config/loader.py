"""Configuration discovery, loading and validation."""

from __future__ import annotations

import logging
import tomllib
from pathlib import Path

from agt.config.models import AgtConfig
from agt.exceptions import ConfigurationError
from agt.utils import expand_path

logger = logging.getLogger(__name__)


def load_config(path: str | Path | None = None) -> AgtConfig:
    """Load, validate and return the effective configuration.

    Raises :class:`ConfigurationError` with an actionable message when the
    file is unparseable or fails schema validation. A missing file at the
    default location yields defaults.
    """
    file_path = Path(path) if path else Path.home() / ".config" / "agt" / "config.toml"
    if not file_path.exists():
        if path is not None:
            raise ConfigurationError(
                f"configuration file not found: {file_path}",
                details="provide a valid --config path or create the file",
            )
        return AgtConfig()

    try:
        raw = tomllib.loads(file_path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigurationError(
            f"invalid TOML in {file_path}: {exc}",
            details="fix the syntax error and restart agt",
        ) from exc

    try:
        config = AgtConfig.model_validate(raw)
    except Exception as exc:
        raise ConfigurationError(
            f"invalid configuration in {file_path}: {exc}",
            details="correct the offending keys and restart agt",
        ) from exc

    logger.debug("configuration loaded from %s", file_path)
    return config


def ensure_directories(config: AgtConfig) -> None:
    """Create the directories backing the configured paths."""
    config.runtime.socket_path.parent.mkdir(parents=True, exist_ok=True)
    config.runtime.database_path.parent.mkdir(parents=True, exist_ok=True)
    if config.runtime.log_file is not None:
        config.runtime.log_file.parent.mkdir(parents=True, exist_ok=True)
    logger.debug("runtime directories ensured under %s", config.runtime.database_path.parent)


_ = expand_path  # re-exported for compatibility
