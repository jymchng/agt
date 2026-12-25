"""Estimates tokens for text that is not English, where four characters a token is too many.

    [plugins.settings.token_estimate]
    characters = 2                      # per token; about 1.5 for Chinese, 3 for German

Shows: patching symbols by name, for what has no seam of its own.
"""

version = "1.0"


def activate(api):
    characters = float(api.config.get("characters", 3))
    if characters <= 0:
        raise ValueError("characters must be more than 0")
    for module in ("agt.runtime.usage", "agt.turns.engine"):  # /usage, and the count while an answer streams
        api.patch(f"{module}:CHARS_PER_TOKEN", characters)

    # /context has a point for it, and a point is the better choice where there is one.
    @api.around("usage.estimate")
    def estimate(call_next, text):
        return int(-(-len(text) // characters))
