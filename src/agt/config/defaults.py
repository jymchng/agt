"""Default configuration values documented in the PRD (section 18)."""

from __future__ import annotations

from agt.config.models import AgtConfig
from agt.plugins import points

SAMPLE = points.declare("config.default_toml", "filter", "The sample config.toml that ``agt config`` prints.")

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
# anthropic (Messages API), openai (chat completions), chatgpt (a signed-in
# subscription over the Responses API) or fake (a scripted provider).
# `chatgpt` needs `agt login chatgpt` first, not an api_key; see
# docs/chatgpt-signin.md.
protocol = "anthropic"
# For the ChatGPT subscription, address the Responses endpoint instead:
# base_url = "https://chatgpt.com/backend-api/codex"
timeout = 120
temperature = 0.0
max_tokens = 8192
context_window = 200000
# thinking_budget = 4096
# effort = "high"
# Prices are USD per million tokens; set them or usage is reported "unpriced".
# input_price = 3.0
# output_price = 15.0
# cache_read_price = 0.3
# cache_write_price = 3.75

[workspaces]
default_isolated_worktrees = true
cleanup_completed_worktrees = false

[ui]
theme = "dark"
default_page = "home"
show_timestamps = true
tool_output_verbosity = "compact"
progress = true
# The closing `✻ Worked for 2s · done 4:18 PM` line under a finished answer
# (Claude Code's `showTurnDuration`). Off hides the whole line.
show_turn_duration = true
# Colour keywords, strings, numbers and comments in a fenced code block.
syntax_highlighting = true
# A rotating example in the empty prompt and a ghost continuation afterwards.
prompt_suggestions = true

[notifications]
agent_completed = true
agent_failed = true
permission_requested = true

# Lifecycle hooks (EXT-01). The shape is Claude Code's, so a hook written for
# Claude Code runs here unchanged. Events: PreToolUse, PostToolUse,
# UserPromptSubmit, Stop, SubagentStop, SessionStart, SessionEnd, PreCompact,
# PostCompact, Notification. Exit 0 succeeds (stdout becomes model context),
# exit 2 blocks and hands its message to the model.
# [hooks.PreToolUse]
# matcher = "Bash"
# hooks = [ { type = "command", command = "my-lint-check.sh" } ]

# Plugins: Python files in ~/.config/agt/plugins load by themselves; see
# docs/plugins.md. Start with `agt --no-plugins` to run without any of them.
[plugins]
enabled = true
# paths = ["~/src/my-plugin"]
# disabled = ["noisy-plugin"]
# [plugins.settings.my-plugin]
# colour = "teal"
"""


def default_config() -> AgtConfig:
    """Return the built-in default configuration."""
    return AgtConfig()


def default_config_toml() -> str:
    """The sample file, with what plugins add to it."""
    return points.apply(SAMPLE, DEFAULT_CONFIG_TOML)
