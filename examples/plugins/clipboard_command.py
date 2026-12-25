"""`/copy` through a command of yours, for a clipboard agt cannot reach, such as your laptop's over ssh.

    [plugins.settings.clipboard_command]
    command = ["ssh", "laptop", "pbcopy"]

Shows: overlaying a module, that is, replacing several of its names together.
What is not named here stays agt's own.
"""

import subprocess

version = "1.0"


def activate(api):
    command = api.config.get("command")
    if not command:
        raise ValueError("set command in [plugins.settings.clipboard_command]")

    def copy_to_clipboard(text, *, timeout=10.0):
        try:
            done = subprocess.run(command, input=text.encode(), capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.SubprocessError) as exc:
            return False, f"{command[0]} failed: {exc}"
        return done.returncode == 0, f"copied via {command[0]}" if done.returncode == 0 else f"{command[0]} failed"

    # The module is not loaded here: in the daemon it never is, and there this does nothing.
    api.overlay(
        "agt.tui.clipboard",
        {"copy_to_clipboard": copy_to_clipboard, "find_clipboard_tool": lambda: (command[0], tuple(command[1:]))},
    )
