"""Pydantic configuration models mirroring the documented config.toml schema."""

from __future__ import annotations

import sys
from enum import StrEnum
from pathlib import Path
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    ValidationError,
    field_validator,
    model_validator,
)

from agt.plugins import registry


class RestartPolicy(StrEnum):
    NEVER = "never"
    ON_FAILURE = "on_failure"
    ALWAYS = "always"
    ON_DISCONNECT = "on_disconnect"


class ToolVerbosity(StrEnum):
    COMPACT = "compact"
    VERBOSE = "verbose"


class Motion(StrEnum):
    """How much decorative animation the TUI draws (A11Y-01).

    ``full`` animates; ``reduced`` freezes every decorative mark but keeps the
    elapsed counters ticking once a second (elapsed time is information, not
    decoration); ``off`` repaints only when something else changes, which is
    what Claude Code's reduced mode does.
    """

    FULL = "full"
    REDUCED = "reduced"
    OFF = "off"


class GlyphsChoice(StrEnum):
    """Which glyph set the chrome draws (A11Y-02).

    ``auto`` reads the terminal: ``TERM=dumb`` or a locale that is not UTF-8
    gets the ASCII set, because box characters on such a terminal are mojibake.
    """

    AUTO = "auto"
    UNICODE = "unicode"
    ASCII = "ascii"


class RuntimeSection(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    socket_path: Path = Path("~/.local/share/agt/agt.sock")
    database_path: Path = Path("~/.local/share/agt/agt.db")
    log_file: Path | None = Path("~/.local/share/agt/agt.log")
    log_level: str = "INFO"
    #: ``unix`` (the default) binds ``socket_path``; ``tcp`` binds a fixed
    #: loopback port for platforms without Unix domain sockets (WASIX). TCP
    #: always requires the credential in ``auth_token_path`` because it has no
    #: kernel peer credentials.
    transport: str = "unix"
    tcp_host: str = "127.0.0.1"
    tcp_port: int = Field(default=0, ge=0, le=65535)
    #: Where the TCP credential lives. Empty means "beside the database", which
    #: is the daemon's private directory.
    auth_token_path: Path | None = None
    heartbeat_interval: float = Field(default=10.0, gt=0, le=3600)
    heartbeat_timeout: float = Field(default=45.0, gt=0)
    reconnect: bool = True
    shutdown_grace_seconds: float = Field(default=10.0, gt=0, le=300)
    attach_timeout: float = Field(default=15.0, gt=0)

    @field_validator("log_level")
    @classmethod
    def _valid_level(cls, value: str) -> str:
        upper = value.upper()
        if upper not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
            raise ValueError(f"log_level must be one of DEBUG/INFO/WARNING/ERROR/CRITICAL, got {value!r}")
        return upper

    @field_validator("transport")
    @classmethod
    def _valid_transport(cls, value: str) -> str:
        lower = value.lower()
        if lower not in {"unix", "tcp", *registry("ipc.transports")}:
            raise ValueError(f"transport must be unix or tcp, got {value!r}")
        return lower

    @field_validator("tcp_host")
    @classmethod
    def _loopback_host(cls, value: str) -> str:
        """Only loopback is allowed: the token is a local boundary, not a network one."""
        host = value.strip()
        if host not in {"127.0.0.1", "::1", "localhost"}:
            raise ValueError(
                f"tcp_host must be loopback (127.0.0.1, ::1 or localhost), got {value!r}"
            )
        return host



class BrokerSection(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    max_message_size: int = Field(default=1_048_576, ge=1024, le=64 * 1024 * 1024)
    default_visibility_timeout: float = Field(default=30.0, gt=0, le=3600)
    max_retries: int = Field(default=5, ge=0, le=100)
    default_queue_capacity: int = Field(default=1000, ge=1, le=1_000_000)
    outbound_buffer: int = Field(default=512, ge=16, le=100_000)
    event_buffer: int = Field(default=2048, ge=16, le=1_000_000)
    sweep_interval: float = Field(default=1.0, gt=0, le=60)


class AgentsSection(BaseModel):
    model_config = ConfigDict(validate_assignment=True, arbitrary_types_allowed=True)

    max_concurrent_agents: int = Field(default=20, ge=1, le=10_000)
    max_hierarchy_depth: int = Field(default=10, ge=1, le=1000)
    default_restart_policy: RestartPolicy = RestartPolicy.ON_FAILURE
    #: Fallback only; the effective model comes from ``[model] name``.
    default_model: str = "agt-reference"
    restart_max_attempts: int = Field(default=5, ge=0, le=100)
    restart_backoff_base: float = Field(default=0.5, gt=0, le=60)
    restart_backoff_max: float = Field(default=30.0, gt=0, le=3600)
    heartbeat_interval: float = Field(default=5.0, gt=0, le=600)
    heartbeat_timeout: float = Field(default=45.0, gt=0, le=3600)
    spawn_timeout: float = Field(default=20.0, gt=0, le=600)
    default_agent_command: list[str] = Field(
        default_factory=lambda: [sys.executable, "-m", "agt.examples.echo_agent"]
    )


class WorkspacesSection(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    default_isolated_worktrees: bool = True
    cleanup_completed_worktrees: bool = False
    git_timeout: float = Field(default=30.0, gt=0, le=600)


URL_SCHEMES = registry(
    "model.url_schemes",
    {"http": True, "https": True, "fake": True},
    "Schemes [model] base_url may use (the values are unused). A provider with its own address form adds one.",
)


class ModelSection(BaseModel):
    """The language model every agent talks to.

    ``base_url`` points at an OpenAI-compatible endpoint; agents receive it as
    ``AGT_MODEL_BASE_URL`` alongside ``AGT_MODEL`` so switching providers is a
    configuration change, never a code change. ``api_key`` is optional because
    a local gateway (the default) usually needs none.
    """

    model_config = ConfigDict(validate_assignment=True)

    base_url: str = "http://localhost:4000"
    name: str = "gpt-6-luna"
    #: Other model names this endpoint serves, for the ``/model`` picker
    #: (CMD-06). An endpoint has no discovery API, so the catalogue is
    #: configured; ``name`` is always in it, and models an agent already uses
    #: are listed too. Empty means "only the configured model is known".
    available: list[str] = Field(default_factory=list)
    api_key: str | None = None
    #: Request timeout in seconds for a single model call.
    timeout: float = Field(default=120.0, gt=0, le=3600)
    #: Sampling temperature forwarded to the endpoint.
    temperature: float = Field(default=0.0, ge=0.0, le=2.0)
    #: The model's context window in tokens, used only to render the fill
    #: percentage ("16.7K (8%)"). No endpoint reports it, so it is configured.
    context_window: int = Field(default=200_000, gt=0)
    #: Wire protocol: ``anthropic`` (Messages API, the default), ``openai``
    #: (chat completions), ``chatgpt`` (a signed-in ChatGPT subscription over the
    #: Responses API — see ``docs/chatgpt-signin.md``, it needs no ``api_key``)
    #: or ``fake`` (a scripted provider, for tests). Any name in the ``providers``
    #: table works, so it is not checked here: plugins add their own.
    protocol: str = "anthropic"
    #: Cap on output tokens per model call.
    max_tokens: int = Field(default=8192, ge=1, le=200_000)
    #: Extended-thinking budget in tokens; ``0`` disables it.
    thinking_budget: int = Field(default=0, ge=0, le=100_000)
    #: Session effort level (``low``…``max``); empty means the model default.
    effort: str = ""
    #: Optional price overrides in USD per million tokens. When unset, usage is
    #: reported as ``unpriced`` rather than guessed (ARCH-04).
    input_price: float | None = None
    output_price: float | None = None
    cache_read_price: float | None = None
    cache_write_price: float | None = None
    #: Automatic compaction threshold as a fraction of the context window.
    autocompact_threshold: float = Field(default=0.9, gt=0.0, le=1.0)

    @field_validator("base_url")
    @classmethod
    def _valid_base_url(cls, value: str) -> str:
        url = value.strip().rstrip("/")
        # ``fake://<script.json>`` is the scripted provider's address
        # (:mod:`agt.providers.fake`): it is a real configuration value, not a
        # URL, and it is how a pty or tmux run points a real daemon at a
        # deterministic model.
        if url.partition("://")[0] not in URL_SCHEMES or "://" not in url:
            *others, last = (f"{scheme}://" for scheme in URL_SCHEMES)
            raise ValueError(f"base_url must start with {', '.join(others)} or {last}, got {value!r}")
        return url

    @field_validator("name")
    @classmethod
    def _valid_name(cls, value: str) -> str:
        name = value.strip()
        if not name:
            raise ValueError("model name must not be empty")
        return name


class UiSection(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    theme: str = "dark"
    default_page: str = "home"
    show_timestamps: bool = True
    timestamp_format: str = "%H:%M:%S"
    tool_output_verbosity: ToolVerbosity = ToolVerbosity.COMPACT
    activity_verbosity: ToolVerbosity = ToolVerbosity.COMPACT
    #: Whether the terminal's own progress indicator (``OSC 9;4``) is driven
    #: while a turn runs (TERM-15). On by default; off for terminals whose tab
    #: bar shows it badly.
    progress: bool = True
    #: How much animation the TUI draws (A11Y-01). ``full`` is everything;
    #: ``reduced`` keeps the elapsed counters ticking once a second but freezes
    #: every decorative mark into a still glyph; ``off`` repaints only when
    #: something else changes, which is Claude Code's own reduced behaviour.
    #: ``AGT_TUI_REDUCED_MOTION`` (any value but ``0``) forces at least
    #: ``reduced`` so a shell profile can set it without editing config.toml.
    motion: Motion = Motion.FULL
    #: Rows one wheel notch scrolls (CMD-42). ``2`` is Textual's own default, so
    #: a user who never opens ``/scroll-speed`` scrolls exactly as before. A
    #: value outside 1..10 is a configuration error like any other invalid key:
    #: the loader reports the offending file, and ``/scroll-speed`` clamps only
    #: what a *user* types at the prompt, where there is someone to tell.
    scroll_speed: int = Field(default=2, ge=1, le=10)
    #: Whether a fast flick scrolls further than its individual notches would
    #: (CMD-42). On by default: without it, crossing a long transcript is a
    #: hundred single notches.
    scroll_acceleration: bool = True
    #: The glyph set: ``unicode`` (default) or ``ascii`` for terminals and
    #: screen readers that cannot show the box-drawing set (A11Y-02). ``auto``
    #: derives it from ``TERM`` and the locale, so a ``dumb`` terminal or a
    #: non-UTF-8 locale gets the ASCII set without being told.
    glyphs: GlyphsChoice = GlyphsChoice.AUTO
    #: Whether a finished turn wears its closing ``✻ Worked for 2s · done 4:18
    #: PM`` line (REND-13). Claude Code's ``showTurnDuration``; on by default,
    #: because the duration is the one thing that tells a reader how much work
    #: an answer took. Turning it off drops the *whole* line, not just the
    #: seconds: a row left with ``✻ · done 4:18 PM`` would be a fragment.
    show_turn_duration: bool = True
    #: Whether a fenced code block in an answer is coloured (REND-04). Claude
    #: Code's own ``syntaxHighlighting``; on by default, because a keyword in
    #: bold and a comment dimmer than its code is the difference between reading
    #: a snippet and decoding grey text. Off for a screen reader or a terminal
    #: whose palette makes the tokens indistinguishable.
    syntax_highlighting: bool = True
    #: Whether the system spell checker underlines misspellings in the composer
    #: (COMP-25). Off by default, as in the reference: the check costs a
    #: subprocess per new word, and a user who has not asked for underlines
    #: should not pay for them. ``checker`` names the program to use; empty
    #: means "the first of aspell, hunspell, ispell on PATH".
    spell_check: bool = False
    checker: str = ""
    #: Whether the prompt suggests what to ask (COMP-24): a rotating example in
    #: the empty prompt, and a ghost continuation after a turn. Claude Code's
    #: ``promptSuggestions``. On by default; off leaves the plain ``Ask
    #: anything…`` placeholder and no ghost, which is what a user who does not
    #: want suggestions copied into their prompt asked for.
    prompt_suggestions: bool = True


class PermissionsSection(BaseModel):
    """Default tool-category decisions (ALLOW/DENY/ASK)."""

    model_config = ConfigDict(validate_assignment=True)

    shell: str = "ask"
    file_write: str = "ask"
    file_delete: str = "deny"
    network: str = "ask"
    git: str = "allow"
    agent_spawn: str = "allow"
    workspace_modify: str = "ask"
    external: str = "ask"

    @field_validator("shell", "file_write", "file_delete", "network", "git", "agent_spawn", "workspace_modify", "external")
    @classmethod
    def _valid_permission_decision(cls, value: str) -> str:
        value = value.lower()
        if value not in {"allow", "deny", "ask"}:
            raise ValueError("permission decisions must be allow, deny, or ask")
        return value


class NotificationsSection(BaseModel):
    model_config = ConfigDict(validate_assignment=True)

    agent_completed: bool = True
    agent_failed: bool = True
    permission_requested: bool = True


class PluginsSection(BaseModel):
    """Which plugins load, and their settings (``docs/plugins.md``)."""

    model_config = ConfigDict(validate_assignment=True)

    enabled: bool = True
    #: Extra plugin files, packages, or directories of either. Naming a path
    #: here is what trusts it: a plugin runs with the user's full authority.
    paths: list[str] = Field(default_factory=list)
    #: Names found but not loaded.
    disabled: list[str] = Field(default_factory=list)
    #: Whether installed packages may provide plugins.
    entry_points: bool = True
    #: ``[plugins.settings.<name>]``, handed to that plugin as ``api.config``.
    settings: dict[str, dict[str, Any]] = Field(default_factory=dict, repr=False)


#: The class each ``[table]`` is validated with. A plugin adds a table of its
#: own, or replaces a core one with a subclass that has more fields.
SECTIONS = registry(
    "config.sections",
    {
        "runtime": RuntimeSection,
        "broker": BrokerSection,
        "agents": AgentsSection,
        "model": ModelSection,
        "workspaces": WorkspacesSection,
        "ui": UiSection,
        "notifications": NotificationsSection,
        "permissions": PermissionsSection,
        "plugins": PluginsSection,
    },
    "Typed settings: config.toml table -> pydantic model. Read yours with ``config.section(name)``.",
)


class AgtConfig(BaseModel):
    """Fully-validated agt configuration.

    Path fields are resolved (``~``/env expansion plus XDG defaults) in a
    model validator so *every* construction path — TOML loading, programmatic
    use, tests — yields concrete absolute paths.
    """

    # An error names the key, never the value: it may be a plugin's token.
    model_config = ConfigDict(validate_assignment=True, hide_input_in_errors=True)

    runtime: RuntimeSection = Field(default_factory=RuntimeSection)
    broker: BrokerSection = Field(default_factory=BrokerSection)
    agents: AgentsSection = Field(default_factory=AgentsSection)
    model: ModelSection = Field(default_factory=ModelSection)
    workspaces: WorkspacesSection = Field(default_factory=WorkspacesSection)
    ui: UiSection = Field(default_factory=UiSection)
    notifications: NotificationsSection = Field(default_factory=NotificationsSection)
    permissions: PermissionsSection = Field(default_factory=PermissionsSection)
    #: Lifecycle hooks (EXT-01): ``event -> [ {matcher, hooks: [...]} ]``.
    #: Kept as the raw table because the hook contract is an external one —
    #: a user copies it from Claude Code's documentation — and a stricter model
    #: would reject a file Claude Code accepts. :mod:`agt.hooks` validates what
    #: it reads and names what it skipped.
    hooks: dict[str, Any] = Field(default_factory=dict)
    plugins: PluginsSection = Field(default_factory=PluginsSection)

    #: Tables agt has no field for, as they were in the file. Kept so that a
    #: plugin loaded later still finds its own.
    _tables: dict[str, Any] = PrivateAttr(default_factory=dict)
    _sections: dict[str, BaseModel] = PrivateAttr(default_factory=dict)

    @model_validator(mode="wrap")
    @classmethod
    def _validate_sections(cls, data: Any, handler: ModelWrapValidatorHandler[AgtConfig]) -> AgtConfig:
        if not isinstance(data, dict):
            return handler(data)
        data = dict(data)
        for name, section in SECTIONS.items():
            field = cls.model_fields.get(name)
            if field is not None and field.annotation is not section and isinstance(data.get(name, {}), dict):
                data[name] = section.model_validate(data.get(name, {}))
        config = handler(data)
        config._tables = {name: value for name, value in data.items() if name not in cls.model_fields}
        # Built now rather than when first read, so that a mistake in a plugin's
        # table is reported with the file, like one in agt's own.
        for name in config.plugin_sections():
            config.section(name)
        return config

    @classmethod
    def plugin_sections(cls) -> list[str]:
        """The tables plugins have declared."""
        return [name for name in SECTIONS if name not in cls.model_fields]

    def section(self, name: str) -> Any:
        """The settings of table *name*, agt's own or one a plugin declared."""
        if name in type(self).model_fields:
            return getattr(self, name)
        model = SECTIONS[name]
        current = self._sections.get(name)
        if type(current) is not model:
            try:
                current = model.model_validate(self._tables.get(name, {}))
            except ValidationError as exc:
                wrong = (f"{'.'.join(map(str, one['loc']))}: {one['msg']}" for one in exc.errors())
                raise ValueError(f"[{name}] " + "; ".join(wrong)) from None
            self._sections[name] = current
        return current

    def adopt(self, name: str, fresh: AgtConfig) -> None:
        """Take table *name* over from a configuration that was just read."""
        if name in type(self).model_fields:
            setattr(self, name, getattr(fresh, name))
            return
        self._sections.pop(name, None)
        self._tables.pop(name, None)
        if name in fresh._tables:
            self._tables[name] = fresh._tables[name]

    def report(self) -> dict[str, Any]:
        """Everything in effect, as JSON: what ``config.get`` answers.

        Agents may ask it too, so what the user configured for a plugin (where
        its tokens go) is named and not shown.
        """
        fields = type(self).model_fields
        extended = [
            name
            for name, section in SECTIONS.items()
            if name not in fields or fields[name].annotation is not section
        ]
        out = {
            **self.model_dump(mode="json"),
            **{name: self.section(name).model_dump(mode="json") for name in extended},
        }
        out["plugins"]["settings"] = {
            plugin: dict.fromkeys(values, "(set)") for plugin, values in self.plugins.settings.items()
        }
        return out

    def model_post_init(self, __context) -> None:
        from agt.config.paths import data_dir, expand_path, runtime_dir

        runtime = self.runtime
        if str(runtime.socket_path) in {"~/.local/share/agt/agt.sock", str(Path("~/.local/share/agt/agt.sock"))}:
            runtime.socket_path = runtime_dir() / "agt.sock"
        else:
            runtime.socket_path = expand_path(runtime.socket_path)
        if str(runtime.database_path) in {"~/.local/share/agt/agt.db", str(Path("~/.local/share/agt/agt.db"))}:
            runtime.database_path = data_dir() / "agt.db"
        else:
            runtime.database_path = expand_path(runtime.database_path)
        if runtime.log_file is not None and str(runtime.log_file).startswith("~"):
            runtime.log_file = expand_path(runtime.log_file)
