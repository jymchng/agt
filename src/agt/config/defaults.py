"""Default configuration values documented in the PRD (section 18)."""

from __future__ import annotations

from agt.config.models import AgtConfig

DEFAULT_CONFIG_TOML = """\
# agt configuration (~/.config/agt/config.toml)
[runtime]
socket_path = "~/.local/share/agt/agt.sock"
database_path = "~/.local/share/agt/agt.db"
heartbeat_interval = 10
reconnect = true

[broker]
max_message_size = 1048576
default_visibility_timeout = 30
max_retries = 5
default_queue_capacity = 1000

[agents]
max_concurrent_agents = 20
max_hierarchy_depth = 10
default_restart_policy = "on_failure"

[model]
base_url = "http://localhost:4000"
name = "gpt-6-luna"
# api_key = "..."
timeout = 120
temperature = 0.0

[workspaces]
default_isolated_worktrees = true
cleanup_completed_worktrees = false

[ui]
theme = "dark"
default_page = "home"
show_timestamps = true
tool_output_verbosity = "compact"

[notifications]
agent_completed = true
agent_failed = true
permission_requested = true
"""


def default_config() -> AgtConfig:
    """Return the built-in default configuration."""
    return AgtConfig()
