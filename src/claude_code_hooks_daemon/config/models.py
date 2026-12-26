"""Pydantic configuration models for the hooks daemon.

This module provides strongly-typed configuration models with
validation, serialisation, and sensible defaults.
"""

import logging
import re
import shlex
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, ClassVar, Final, Literal, Self

import yaml
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ModelWrapValidatorHandler,
    PrivateAttr,
    StrictBool,
    ValidationInfo,
    field_validator,
    model_validator,
)

from claude_code_hooks_daemon.config.exception_entries import (
    EXCEPTION_OPTION_KEYS,
    plain_patterns,
    unreasoned_entries,
)
from claude_code_hooks_daemon.config.release_call import (
    RELEASE_CALL_CONFIG_PATH,
    RELEASE_CALL_KEY,
    ReleaseCallConfig,
    project_root_of,
    read_release_call,
)
from claude_code_hooks_daemon.config.yaml_loading import safe_load_yaml
from claude_code_hooks_daemon.constants import ConfigKey, EventKey, Timeout, wired_event_metas
from claude_code_hooks_daemon.constants.claude_md_format import (
    DEFAULT_MAX_BLOCK_TOKENS,
    ClaudeMdRulesFormat,
)
from claude_code_hooks_daemon.constants.events import EventType
from claude_code_hooks_daemon.constants.handlers import HANDLER_KEY_ALIASES
from claude_code_hooks_daemon.core.handler_scope import (
    SCOPE_CONFIG_KEY,
    HandlerScope,
    validate_scope_for_event,
)
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.cron_hosts import effective_hostname, hostname_matches
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.regenerable_paths import (
    DEFAULT_REGENERABLE_STORES,
    NEVER_REGENERABLE,
    never_regenerable_violations,
)
from claude_code_hooks_daemon.utils.relay_host import relay_supported_by_host
from claude_code_hooks_daemon.utils.repo_relative_path import (
    normalise_repo_relative_path as _normalise_repo_relative_path,
)
from claude_code_hooks_daemon.utils.repo_relative_path import (
    validate_repo_root_token_placement as _validate_repo_root_token_placement,
)

logger = logging.getLogger(__name__)

# The ``branches.home_commit`` deprecation is logged once per process: Config.load
# runs at every SessionStart and worktree creation, and repeating it is noise.
_HOME_COMMIT_WARNED = False

#: A ``branches`` key that no longer does anything but is still accepted (with a warning).
_REMOVED_EVACUATION_QUIET_KEY = "evacuation_quiet_minutes"

# Single source of truth for the hook event-type config keys handled by the
# daemon, derived from the WIRED EventID entries (constants/events.py). Used by
# HandlersConfig's dependency-validation loop so the iterated event list cannot
# drift from the declared event-type fields (Finding #30, DRY-SSoT). Deriving
# from wired_event_metas() means a newly-wired event (Plan 00170) is accepted as
# a config section automatically — no edit here.
_EVENT_TYPE_CONFIG_KEYS: tuple[str, ...] = tuple(meta.config_key for meta in wired_event_metas())


class LogLevel(StrEnum):
    """Log level options."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class HandlerConfig(BaseModel):
    """Configuration for an individual handler.

    Attributes:
        enabled: Whether the handler is enabled
        priority: Override priority (None uses handler default)
        scope: Where the handler is active — ALL, MAIN or SUB (None uses the
            handler default, which is ALL for everything not deliberately
            scoped)
        options: Handler-specific options (e.g., track_plans_in_project, plan_workflow_docs)
    """

    model_config = ConfigDict(extra="forbid")  # CRITICAL: No arbitrary fields allowed!

    enabled: bool = Field(default=True, description="Whether handler is enabled")
    priority: int | None = Field(default=None, description="Override priority")
    scope: HandlerScope | None = Field(
        default=None, description="Where the handler is active: ALL, MAIN or SUB"
    )
    options: dict[str, Any] = Field(default_factory=dict, description="Handler-specific options")

    @field_validator("scope", mode="before")
    @classmethod
    def normalise_scope(cls, v: object) -> object:
        """Accept any casing, and keep a bare `scope:` meaning "the default".

        Upper-casing here rather than at the enum keeps the stored value
        canonical, so every later reader sees one spelling. A bare `scope:`
        parses to None, which is the same "use the handler's own default" that
        `priority:` already means -- not a validation error.
        """
        if isinstance(v, str):
            return v.strip().upper()
        return v

    @field_validator("options", mode="before")
    @classmethod
    def normalise_null_options(cls, v: dict[str, Any] | None) -> dict[str, Any]:
        """Treat a null `options:` as empty, not a schema error.

        A comments-only `options:` YAML block (all lines are `#`-comments)
        parses to `None`, not `{}` -- that is legal YAML, not a malformed
        config, so it must not hard-fail startup (Plan 00304).
        """
        if v is None:
            return {}
        if not isinstance(v, dict):
            return v
        reduced = dict(v)
        for key in EXCEPTION_OPTION_KEYS:
            if key in reduced:
                reduced[key] = plain_patterns(reduced[key], where=f"options.{key}")
        return reduced


def handler_options(handler_config: object) -> dict[str, Any]:
    """The ``options`` mapping of one handler block, whichever shape it arrives in.

    A block is a ``HandlerConfig`` once ``Config`` has validated it
    (``coerce_handler_configs`` converts every entry), and a plain dict
    wherever raw YAML is read. A reader written for one shape finds nothing in
    the other and silently falls back to defaults, which is how log and
    payload redaction came to ignore a configured word list (Plan 00466 N14).
    Every read of a block's options goes through here, pinned by
    ``tests/unit/config/test_handler_options_accessor.py``.

    Returns the stored mapping itself, not a copy, so a caller that augments
    it behaves as it did when it read the key directly. Anything without a
    mapping under ``options`` -- ``None``, a bare value, a null ``options:`` --
    reads as empty.
    """
    if isinstance(handler_config, HandlerConfig):
        return handler_config.options
    if isinstance(handler_config, dict):
        options = handler_config.get(ConfigKey.OPTIONS)
        if isinstance(options, dict):
            return options
    return {}


def _bare_exception_entries(data: dict[str, Any]) -> list[tuple[str, str]]:
    """``(location, entry)`` for every config exception in raw ``data`` with no usable reason."""
    bare: list[tuple[str, str]] = []
    daemon = data.get("daemon")
    if isinstance(daemon, dict):
        bare.extend(
            ("daemon.exclude_paths", entry)
            for entry in unreasoned_entries(
                daemon.get("exclude_paths"), where="daemon.exclude_paths"
            )
        )
    handlers = data.get("handlers")
    for event, block in (handlers.items() if isinstance(handlers, dict) else ()):
        for name, spec in (block.items() if isinstance(block, dict) else ()):
            options = handler_options(spec)
            for key in EXCEPTION_OPTION_KEYS:
                where = f"handlers.{event}.{name}.options.{key}"
                bare.extend((where, e) for e in unreasoned_entries(options.get(key), where=where))
    return bare


class EventHandlersConfig(BaseModel):
    """Configuration for handlers of a specific event type.

    Attributes are handler names with their configurations.
    """

    model_config = ConfigDict(extra="allow")

    def get_handler(self, name: str) -> HandlerConfig:
        """Get configuration for a specific handler.

        Args:
            name: Handler name (snake_case)

        Returns:
            Handler configuration (defaults if not specified)
        """
        value = getattr(self, name, None)
        if value is None:
            return HandlerConfig()
        if isinstance(value, dict):
            return HandlerConfig.model_validate(value)
        if isinstance(value, HandlerConfig):
            return value
        return HandlerConfig()


def scope_from_raw_block(raw_scope: object) -> HandlerScope | None:
    """The `scope:` of a handler block that is still a raw dict.

    Normalises the same way `HandlerConfig.normalise_scope` and
    `resolve_scope` (`handlers/handler_scope.py`) do, so all three paths
    accept `" SUB "` alike rather than one of them raising a bare enum
    `ValueError` that names neither the handler nor the config key.

    A module-level function rather than a call to `normalise_scope`, because
    that is a pydantic `field_validator`: the attribute is a descriptor proxy,
    not a plain callable, so neither type checker can follow it and a test
    cannot invoke it directly either.

    **Defensive, not load-bearing.** Through the public loader this is
    unreachable — `coerce_handler_configs` is a `mode="before"` validator, so
    every block is already a `HandlerConfig` before any `mode="after"`
    validator runs. It stays for a caller that builds the model another way;
    `model_construct` bypasses both and is how the test reaches it.
    """
    if raw_scope is None:
        return None
    return HandlerScope(str(raw_scope).strip().upper())


def _alias_block_dict(block: Any) -> dict[str, Any]:
    """A handler block as a plain dict of what it SETS (a bare ``key:`` is empty)."""
    if isinstance(block, HandlerConfig):
        return block.model_dump(exclude_unset=True)
    if isinstance(block, dict):
        return dict(block)
    if block is None:
        return {}
    raise ValueError(f"handler config block must be a mapping, got {type(block).__name__}")


def fold_handler_aliases(event_key: str, handlers: dict[str, Any]) -> dict[str, Any]:
    """Fold each ``HANDLER_KEY_ALIASES`` old key of ``event_key`` into its new key.

    The merged block keeps every setting of both, the new key's value winning
    where both set one, except ``enabled``: either block saying ``false``
    disables the handler, so an old ``enabled: false`` keeps silencing it.
    ``options`` merge the same way. The old key is removed. A block that was a
    ``HandlerConfig`` comes back as one.
    """
    aliases = HANDLER_KEY_ALIASES.get(event_key, {})
    if not any(old in handlers for old in aliases):
        return handlers
    folded = dict(handlers)
    for old_key, new_key in aliases.items():
        if old_key not in folded:
            continue
        old_raw = folded.pop(old_key)
        new_raw = folded.get(new_key)
        old_block = _alias_block_dict(old_raw)
        new_block = _alias_block_dict(new_raw)
        merged = {**old_block, **new_block}
        options = {**handler_options(old_raw), **handler_options(new_raw)}
        if options:
            merged[ConfigKey.OPTIONS] = options
        if ConfigKey.ENABLED in old_block or ConfigKey.ENABLED in new_block:
            merged[ConfigKey.ENABLED] = bool(
                old_block.get(ConfigKey.ENABLED, True) and new_block.get(ConfigKey.ENABLED, True)
            )
        as_model = isinstance(old_raw, HandlerConfig) or isinstance(new_raw, HandlerConfig)
        folded[new_key] = HandlerConfig.model_validate(merged) if as_model else merged
    return folded


class HandlersConfig(BaseModel):
    """Configuration for all handler event types.

    Each event type configuration can include:
    - enable_tags: List of tags to enable (only handlers with these tags will run)
    - disable_tags: List of tags to disable (handlers with these tags won't run)
    - Individual handler configs by name
    """

    model_config = ConfigDict(extra="allow")

    # One declared field per WIRED event, in ``wired_event_metas()`` order.
    # Declared statically because pydantic/mypy need real annotations, and
    # locked to the registry by ``_check_wired_event_field_coverage`` below
    # (import-time) and ``tests/config/test_models.py`` — an undeclared event
    # is only an ``extra``, which ``_build_handler_config_mapping`` never
    # iterates, so its config was silently dropped (Plan 00362 D2).
    pre_tool_use: dict[str, Any] = Field(default_factory=dict)
    post_tool_use: dict[str, Any] = Field(default_factory=dict)
    session_start: dict[str, Any] = Field(default_factory=dict)
    session_end: dict[str, Any] = Field(default_factory=dict)
    stop: dict[str, Any] = Field(default_factory=dict)
    subagent_stop: dict[str, Any] = Field(default_factory=dict)
    user_prompt_submit: dict[str, Any] = Field(default_factory=dict)
    pre_compact: dict[str, Any] = Field(default_factory=dict)
    notification: dict[str, Any] = Field(default_factory=dict)
    permission_request: dict[str, Any] = Field(default_factory=dict)
    status_line: dict[str, Any] = Field(default_factory=dict)
    setup: dict[str, Any] = Field(default_factory=dict)
    user_prompt_expansion: dict[str, Any] = Field(default_factory=dict)
    permission_denied: dict[str, Any] = Field(default_factory=dict)
    post_tool_use_failure: dict[str, Any] = Field(default_factory=dict)
    post_tool_batch: dict[str, Any] = Field(default_factory=dict)
    message_display: dict[str, Any] = Field(default_factory=dict)
    subagent_start: dict[str, Any] = Field(default_factory=dict)
    task_created: dict[str, Any] = Field(default_factory=dict)
    task_completed: dict[str, Any] = Field(default_factory=dict)
    stop_failure: dict[str, Any] = Field(default_factory=dict)
    teammate_idle: dict[str, Any] = Field(default_factory=dict)
    instructions_loaded: dict[str, Any] = Field(default_factory=dict)
    config_change: dict[str, Any] = Field(default_factory=dict)
    cwd_changed: dict[str, Any] = Field(default_factory=dict)
    file_changed: dict[str, Any] = Field(default_factory=dict)
    worktree_create: dict[str, Any] = Field(default_factory=dict)
    worktree_remove: dict[str, Any] = Field(default_factory=dict)
    post_compact: dict[str, Any] = Field(default_factory=dict)
    elicitation: dict[str, Any] = Field(default_factory=dict)
    elicitation_result: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def fold_aliases(cls, data: Any) -> Any:
        """Fold every aliased old handler key into its replacement's block."""
        if not isinstance(data, dict):
            return data
        folded = dict(data)
        for event_key in HANDLER_KEY_ALIASES:
            block = folded.get(event_key)
            if isinstance(block, dict):
                folded[event_key] = fold_handler_aliases(event_key, block)
        return folded

    @model_validator(mode="after")
    def validate_handler_scopes(self) -> Self:
        """Refuse a restricting `scope` on an event that cannot discriminate.

        `scope` keys on `agent_id`, which only some events deliver. On the
        others `MAIN` would admit every event and `SUB` none, so the setting
        would state a protection that cannot exist — and, being silent, would
        be indistinguishable from one that works. Config load is the only
        moment the author is present to be told (Plan 00423).

        Walks every handler block in every wired event, not only ones that set
        `scope` — `validate_scope_for_event` is a no-op for an absent/`None`
        scope, so a config that sets no scopes still does the work but finds
        nothing to refuse.
        """
        for meta in wired_event_metas():
            event_block = getattr(self, meta.config_key, None)
            if not isinstance(event_block, dict):
                continue
            for handler_key, handler_block in event_block.items():
                # BOTH shapes, and this is the whole bug risk here: by the time
                # an `after` validator runs, a block may already be coerced to a
                # HandlerConfig rather than the dict it was in YAML. An
                # isinstance(dict) guard alone therefore skipped every block and
                # the check passed vacuously — green unit tests, refusal never
                # firing, found only by running a real config through the real
                # loader. `test_models.py` now drives this through
                # `model_validate` for that reason.
                if isinstance(handler_block, HandlerConfig):
                    scope = handler_block.scope
                elif isinstance(handler_block, dict):
                    scope = scope_from_raw_block(handler_block.get(SCOPE_CONFIG_KEY))
                else:
                    continue
                validate_scope_for_event(meta.json_key, handler_key, scope)
        return self

    @model_validator(mode="after")
    def validate_handler_dependencies(self) -> Self:
        """Validate handler dependencies (shares_options_with relationships).

        Ensures that if a child handler is enabled and shares options with a parent,
        the parent handler must also be enabled.

        Returns:
            Self for method chaining

        Raises:
            ValueError: If child handler is enabled but parent is disabled
        """
        # Import here to avoid circular dependency
        from claude_code_hooks_daemon.handlers.registry import HandlerRegistry, handler_config_key

        # Discover all handlers to check their shares_options_with attribute
        registry = HandlerRegistry()
        registry.discover()

        # Get all discovered handler classes (flat dict keyed by class name)
        all_handlers = registry._handlers

        # Check each event type (SSoT: derived from EventID, includes status_line)
        for event_type in _EVENT_TYPE_CONFIG_KEYS:
            event_config = getattr(self, event_type, {})
            if not isinstance(event_config, dict):
                continue

            # Check all handlers to see if they belong to this event type
            # We check by instantiating and seeing if they're configured for this event
            for handler_cls in all_handlers.values():
                # Convert class name to config key (snake_case)
                config_key = handler_config_key(handler_cls.__name__)

                # Get config for this handler in this event type
                handler_config = event_config.get(config_key)
                if handler_config is None:
                    # Handler not configured for this event type
                    continue

                # Check if handler is enabled
                if isinstance(handler_config, HandlerConfig):
                    is_enabled = handler_config.enabled
                elif isinstance(handler_config, dict):
                    is_enabled = handler_config.get("enabled", True)
                else:
                    is_enabled = True

                # If enabled, check if it has parent dependency
                if is_enabled:
                    # Instantiate to check shares_options_with attribute
                    try:
                        handler_instance = handler_cls()
                    except Exception as e:
                        log_and_continue(
                            logger,
                            e,
                            reason=(
                                f"handler '{config_key}' cannot be instantiated here: some "
                                "handlers need runtime context (ProjectContext, etc.), so the "
                                "shares_options_with check is skipped for them"
                            ),
                            level=logging.DEBUG,
                        )
                        continue

                    if handler_instance.shares_options_with:
                        parent_key = handler_instance.shares_options_with
                        parent_config = event_config.get(parent_key)

                        # Determine if parent is enabled
                        parent_enabled = True  # Default is enabled
                        if isinstance(parent_config, HandlerConfig):
                            parent_enabled = parent_config.enabled
                        elif isinstance(parent_config, dict):
                            parent_enabled = parent_config.get("enabled", True)
                        elif parent_config is None:
                            parent_enabled = True  # Not in config = use defaults (enabled)

                        if not parent_enabled:
                            raise ValueError(
                                f"Configuration error in '{event_type}' handlers:\n"
                                f"  Handler '{config_key}' requires '{parent_key}' to be enabled.\n"
                                f"  Reason: '{config_key}' shares configuration options with '{parent_key}'.\n"
                                f"\n"
                                f"To fix this issue, choose one of:\n"
                                f"  1. Enable the parent handler '{parent_key}'\n"
                                f"  2. Disable the dependent handler '{config_key}'\n"
                                f"\n"
                                f"Example configuration:\n"
                                f"  {event_type}:\n"
                                f"    {parent_key}:\n"
                                f"      enabled: true\n"
                                f"    {config_key}:\n"
                                f"      enabled: true"
                            )

        return self

    @field_validator("*", mode="before")
    @classmethod
    def coerce_handler_configs(cls, v: dict[str, Any] | None) -> dict[str, Any]:
        """Coerce raw dicts to HandlerConfig instances, preserving tag filter keys.

        Special keys 'enable_tags' and 'disable_tags' are preserved as-is.
        Other keys are converted to HandlerConfig instances.
        """
        if v is None:
            return {}
        result: dict[str, Any] = {}
        for name, config in v.items():
            # Preserve tag filter keys as-is
            if name in ("enable_tags", "disable_tags") or isinstance(config, HandlerConfig):
                result[name] = config
            elif isinstance(config, dict):
                result[name] = HandlerConfig.model_validate(config)
            else:
                result[name] = HandlerConfig()
        return result

    def get_enable_tags(self, event_type: str) -> list[str] | None:
        """Get enable_tags for a specific event type.

        Args:
            event_type: Event type (e.g., 'pre_tool_use')

        Returns:
            List of tags to enable, or None if not specified
        """
        event_config = getattr(self, event_type, {})
        return event_config.get("enable_tags")

    def get_disable_tags(self, event_type: str) -> list[str]:
        """Get disable_tags for a specific event type.

        Args:
            event_type: Event type (e.g., 'pre_tool_use')

        Returns:
            List of tags to disable (empty list if not specified)
        """
        event_config = getattr(self, event_type, {})
        result: list[str] = event_config.get("disable_tags", [])
        return result

    def get_handler_config(self, event_type: str, handler_name: str) -> HandlerConfig:
        """Get configuration for a specific handler.

        Args:
            event_type: Event type (e.g., 'pre_tool_use')
            handler_name: Handler name (snake_case)

        Returns:
            Handler configuration (defaults if not specified)
        """
        event_config = getattr(self, event_type, {})
        handler_config = event_config.get(handler_name)
        if handler_config is None or handler_name in ("enable_tags", "disable_tags"):
            return HandlerConfig()
        if isinstance(handler_config, HandlerConfig):
            return handler_config
        if isinstance(handler_config, dict):
            return HandlerConfig.model_validate(handler_config)
        return HandlerConfig()


def _check_wired_event_field_coverage() -> None:
    """Fail import if ``HandlersConfig`` does not declare every wired event.

    The registry (``wired_event_metas()``) is the single source of truth; the
    field list above is its static mirror. Drift must fail loudly at import,
    because the alternative is what Plan 00362 D2 fixed: config for the
    undeclared event silently discarded at daemon start.
    """
    declared = tuple(HandlersConfig.model_fields)
    if declared != _EVENT_TYPE_CONFIG_KEYS:
        missing = [k for k in _EVENT_TYPE_CONFIG_KEYS if k not in declared]
        stray = [k for k in declared if k not in _EVENT_TYPE_CONFIG_KEYS]
        raise RuntimeError(
            "HandlersConfig fields must be exactly the wired events in registry "
            f"order (constants/events.py). missing={missing} stray={stray}"
        )


_check_wired_event_field_coverage()


class PluginConfig(BaseModel):
    """Configuration for a plugin.

    Attributes:
        path: Path to plugin module or package
        event_type: Event type this plugin handles
        handlers: List of handler class names to load (None = all)
        enabled: Whether the plugin is enabled
    """

    model_config = ConfigDict(extra="allow")

    path: str = Field(
        description=(
            "Path to plugin module or package. EXEMPT from the "
            "repository-relative rule (Plan 00303): a plugin loads external "
            "code that may legitimately live outside the repository -- the "
            "same category as TransportConfig.relay_binary -- and the "
            "loader's absolute-path resolution is an explicitly tested "
            "feature (tests/unit/test_plugin_loader.py). A leading "
            "{REPO_ROOT} token (Plan 00302 extension) expands against the "
            "project root at load time -- the portable alternative to a "
            "genuine absolute path when the plugin ships inside the repo."
        )
    )
    # ``EventKey`` is the catalogue-wide Literal (static, for mypy); the
    # validator below narrows it to the WIRED subset at runtime, derived from
    # the registry, so a plugin can target any wired event -- worktree events
    # included (Plan 00362 D9) -- and never a catalogued-but-unwired one.
    event_type: EventKey = Field(description="Event type this plugin handles")
    handlers: list[str] | None = Field(default=None, description="Handler classes to load")
    enabled: bool = Field(default=True, description="Whether plugin is enabled")

    @field_validator("event_type")
    @classmethod
    def event_type_must_be_wired(cls, v: EventKey) -> EventKey:
        """Reject a catalogued event the daemon does not dispatch yet."""
        if v not in _EVENT_TYPE_CONFIG_KEYS:
            raise ValueError(
                f"event_type '{v}' is catalogued but not wired; a plugin may target "
                f"one of: {', '.join(_EVENT_TYPE_CONFIG_KEYS)}"
            )
        return v

    @field_validator("path")
    @classmethod
    def _validate_path_token_placement(cls, value: str) -> str:
        """Plan 00305 Task 1.2: reject a misplaced ``{REPO_ROOT}`` token at
        config-load time rather than letting it surface as a startup
        ``ValueError`` from the unguarded ``expand_repo_root_token`` callers.
        This field is exempt from repo-relativity, so only token PLACEMENT is
        checked here.
        """
        return _validate_repo_root_token_placement(value, "plugin path")


class PluginsConfig(BaseModel):
    """Configuration for the plugin system.

    Attributes:
        paths: Additional paths to search for plugins. EXEMPT from the
            repository-relative rule for the same reason as
            ``PluginConfig.path`` -- see that field's docstring. Also
            supports the ``{REPO_ROOT}`` token.
        plugins: List of plugin configurations
    """

    model_config = ConfigDict(extra="allow")

    paths: list[str] = Field(default_factory=list, description="Plugin search paths")
    plugins: list[PluginConfig] = Field(default_factory=list, description="Plugin configs")


class InputValidationConfig(BaseModel):
    """Configuration for input validation.

    Input validation catches malformed events and wrong field names (e.g., tool_output
    vs tool_response) at the server layer before dispatching to handlers.

    Attributes:
        enabled: Enable input schema validation
        strict_mode: Refuse invalid input. ``daemon.strict_mode`` does so too, and
            also makes every handler that raises deny; either one is enough.
        log_validation_errors: Log validation failures
    """

    model_config = ConfigDict(extra="allow")

    enabled: bool = Field(
        default=True,
        description="Enable input validation to catch wrong field names",
    )
    strict_mode: bool = Field(
        default=False,
        description="Refuse invalid input instead of logging it (daemon.strict_mode does so too)",
    )
    log_validation_errors: bool = Field(
        default=True,
        description="Log validation errors to daemon logs",
    )


class ProjectHandlersConfig(BaseModel):
    """Configuration for project-level handlers.

    Project handlers are discovered from a convention-based directory structure
    within the project, mirroring the built-in handler event-type subdirectories.

    Attributes:
        enabled: Master switch for project handler loading
        path: Path to project handlers directory (relative to workspace root)
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=True,
        description="Enable project handler loading",
    )
    path: str = Field(
        default=".claude/project-handlers",
        description=(
            "Path to project handlers directory (relative to workspace root). "
            "EXEMPT from the repository-relative rule (Plan 00303): the "
            "controller explicitly supports and tests an absolute override "
            "(tests/unit/daemon/test_controller_project_handlers.py) for a "
            "project-owned handler directory that may legitimately live "
            "outside the repository, the same category as a plugin path. A "
            "leading {REPO_ROOT} token (Plan 00302 extension) expands "
            "against the workspace root at load time -- the portable "
            "alternative to a genuine absolute path."
        ),
    )

    @field_validator("path")
    @classmethod
    def _validate_path_token_placement(cls, value: str) -> str:
        """Plan 00305 Task 1.2: reject a misplaced ``{REPO_ROOT}`` token at
        config-load time rather than letting it surface as a startup
        ``ValueError`` from the unguarded ``expand_repo_root_token`` callers.
        This field is exempt from repo-relativity, so only token PLACEMENT is
        checked here.
        """
        return _validate_repo_root_token_placement(value, "project handlers path")


class PlanWorkflowQaJournalConfig(BaseModel):
    """Per-plan journalling policy (Plan 00163).

    Nested under ``plan_workflow.qa.journal``. Journalling rides the existing
    three plan_qa surfaces (edit / commit / sweep) rather than a new handler,
    so its knobs live beside the rest of the plan QA policy. Every journal
    check governed by ``mode`` ships ADVISE; only ``journal-dayfile-naming``
    may ever ratchet to block via ``mode: block`` after a clean dogfood
    period. ``journal-dayfile-is-today`` (Plan 00197) is the one exception:
    it has its OWN ``today_only_mode`` knob and ships BLOCK by default,
    because write-time recency is not given the same rollout grace period.

    SUBORDINATE TO THE SURFACE MODE (Plan 00190). ``mode: block`` is a
    CEILING, not a guarantee: the edit surface re-gates every blocker on
    ``plan_workflow.qa.edit_mode``, so ``mode: block`` only denies when
    ``edit_mode`` is ALSO ``block``. Under the documented ``edit_mode: warn``
    rollout posture it degrades to an advisory, and ``edit_mode: off``
    disables both journal edit checks outright regardless of ``enabled``.
    This sub-block cannot keep itself alive. Pinned by
    ``tests/unit/handlers/pre_tool_use/test_plan_qa_edit.py``.

    Attributes:
        enabled: Master switch for all journal checks — subject to
            ``edit_mode``/``commit_gate_mode``/``sweep_mode`` still being on
        mode: Enforcement mode for journal checks (advise | block | off) —
            ships as advise; only naming honours block, and only when the
            owning surface mode is block too
        dir_name: Journal sub-directory name inside a plan folder
        freshness_days: Sweep nag threshold for a plan whose newest day-file
            is older than this (deliberately shorter than plan staleness_days)
        enforce_on_completion: Whether a terminal status flip should advise a
            closing journal entry (Phase 3 commit coupling)
        grandfather_before: Plans numbered below this are never nagged to grow
            a JOURNAL/ (no backfill); model default 0, set to 163 in this repo
        today_only_mode: Enforcement mode for ``journal-dayfile-is-today``
            (advise | block | off; Plan 00197) — independent of ``mode``,
            because write-time recency ships BLOCK by default rather than
            advise-first: an agent appending to a stale day-file is exactly
            the confusion this check exists to prevent, so it is not given a
            rollout grace period the way the original journalling checks were
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Enable journal checks")
    mode: Literal["advise", "block", "off"] = Field(
        default="advise",
        description="Journal check enforcement mode (only naming honours block)",
    )
    dir_name: str = Field(
        default="JOURNAL",
        description="Journal sub-directory name inside each plan folder",
    )
    freshness_days: Annotated[int, Field(ge=1)] = Field(
        default=3,
        description="Days before a plan with a JOURNAL/ is nagged as stale-journalled",
    )
    enforce_on_completion: bool = Field(
        default=False,
        description="Advise a closing journal entry on terminal status flips",
    )
    grandfather_before: Annotated[int, Field(ge=0)] = Field(
        default=0,
        description="Plans numbered below this are never nagged to grow a JOURNAL/",
    )
    today_only_mode: Literal["advise", "block", "off"] = Field(
        default="block",
        description=(
            "journal-dayfile-is-today enforcement mode — a Write/Edit to a "
            "journal day-file dated anything other than today is blocked"
        ),
    )


class PlanWorkflowQaPlanDocSizeConfig(BaseModel):
    """Tiered size limits for plan DOCUMENTS only (Plan 00190).

    Nested under ``plan_workflow.qa.plan_doc_size``. A ``PLAN.md`` is read in
    full at the start of every session that touches the plan, so its size is a
    recurring context-budget cost. A ``JOURNAL/`` day-file is not read whole —
    it is tailed, grepped, or handed to a sub-agent — so it is UNBOUNDED by
    design and no threshold here ever applies to it.

    Thresholds are derived from READ COST, not from percentiles of any one
    repository: the canonical unit is tokens, with bytes and lines as the
    runtime proxy. Both axes are checked (``bytes > B OR lines > L``) because
    a long thin plan and a short dense one cost the same to read.

    Tiers escalate in WORDING; only the top tier denies, and even then a
    shrinking edit, a grandfathered plan number, or a declared
    ``MUST_EXCEED_PLAN_SIZE_BECAUSE: <reason>`` in the file downgrades it to
    advice — so an oversized plan can always be refactored back down.

    Attributes:
        enabled: Master switch for the size check
        advisory_bytes/advisory_lines: First nudge (~4,500 tokens)
        warning_bytes/warning_lines: Escalated wording (~6,300 tokens)
        block_bytes/block_lines: Hard limit (~8,800 tokens)
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Enable the plan-document size check")
    advisory_bytes: Annotated[int, Field(ge=1)] = Field(
        default=18_000, description="Bytes above which a plan document is advised as large"
    )
    advisory_lines: Annotated[int, Field(ge=1)] = Field(
        default=350, description="Lines above which a plan document is advised as large"
    )
    warning_bytes: Annotated[int, Field(ge=1)] = Field(
        default=25_000, description="Bytes above which the advisory wording escalates"
    )
    warning_lines: Annotated[int, Field(ge=1)] = Field(
        default=500, description="Lines above which the advisory wording escalates"
    )
    block_bytes: Annotated[int, Field(ge=1)] = Field(
        default=35_000, description="Bytes above which plan-document edits are blocked"
    )
    block_lines: Annotated[int, Field(ge=1)] = Field(
        default=900, description="Lines above which plan-document edits are blocked"
    )

    @model_validator(mode="after")
    def _validate_tiers_are_monotonic(self) -> "PlanWorkflowQaPlanDocSizeConfig":
        """FAIL FAST on tiers that cannot escalate.

        Non-monotonic thresholds silently disable a tier (a block limit below
        the advisory limit means the advisory can never be reached), which is
        far worse than a startup error.
        """
        for axis, tiers in (
            ("bytes", (self.advisory_bytes, self.warning_bytes, self.block_bytes)),
            ("lines", (self.advisory_lines, self.warning_lines, self.block_lines)),
        ):
            advisory, warning, block = tiers
            if not advisory < warning < block:
                raise ValueError(
                    f"plan_doc_size {axis} tiers must increase strictly "
                    f"(advisory < warning < block); got {advisory} < {warning} < {block}"
                )
        return self


class PlanWorkflowQaConfig(BaseModel):
    """Configuration for the plan QA subsystem (Plan 00144).

    One policy shared by all three enforcement surfaces (edit-time handler,
    commit gate, sweep) plus the ``plan-qa`` CLI — nested here rather than
    fragmented across per-handler options because the checks span handlers.

    Attributes:
        enabled: Master switch for all plan QA surfaces
        completed_dir: Archive dir name for completed plans (some projects use Done)
        cancelled_dir: Archive dir name for cancelled plans (None = cancelled
            plans are archived in completed_dir)
        edit_mode: Stage 1 edit-time enforcement (block | warn | off)
        commit_gate_mode: Stage 2 git-commit gate (block | warn | off) — ships
            as warn; flip to block after a clean dogfooding period
        sweep_mode: Stage 3 SessionStart sweep (advise | off)
        require_terminal_date: Require ``(YYYY-MM-DD)`` on terminal statuses
            (off by default: git history is the source of truth for "when")
        staleness_days: Sweep staleness-nag threshold for active plans
        legacy_plan_allowlist: Plan numbers held to advise-only (grandfathered)
        collision_allowlist: Historic duplicate plan numbers to tolerate
        extra_root_files: Extra non-plan filenames permitted at the plan root,
            layered ADDITIVELY on top of the built-in accepted set
            ({README.md, CLAUDE.md, mkplan.bash, _TEMPLATE_.md,
            _JOURNAL_TEMPLATE_.md, _planlib.inc.bash}); default empty = today's
            behaviour. Use for a project's OWN legitimately-placed shared file
            (e.g. a bespoke sourced helper script) that the daemon does not
            already know about. `_planlib.inc.bash` -- the motivating example
            for this option before the daemon shipped it -- is now built in
            (Plan 00213 Phase 2) precisely so a client project no longer has
            to configure this for it.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Enable plan QA checks")
    completed_dir: str = Field(
        default="Completed",
        description="Archive directory name for completed plans",
    )
    cancelled_dir: str | None = Field(
        default="Cancelled",
        description="Archive directory name for cancelled plans (None = use completed_dir)",
    )
    edit_mode: Literal["block", "warn", "off"] = Field(
        default="block",
        description="Stage 1 edit-time enforcement mode",
    )
    commit_gate_mode: Literal["block", "warn", "off"] = Field(
        default="warn",
        description="Stage 2 commit-gate enforcement mode",
    )
    sweep_mode: Literal["advise", "off"] = Field(
        default="advise",
        description="Stage 3 SessionStart sweep mode",
    )
    require_terminal_date: bool = Field(
        default=False,
        description="Require (YYYY-MM-DD) qualifier on terminal statuses",
    )
    staleness_days: Annotated[int, Field(ge=1)] = Field(
        default=30,
        description="Days without a commit before an active plan is nagged as stale",
    )
    legacy_plan_allowlist: list[int] = Field(
        default_factory=list,
        description="Plan numbers held to advise-only (grandfathered legacy plans)",
    )
    collision_allowlist: list[int] = Field(
        default_factory=list,
        description="Historic duplicate plan numbers tolerated by collision checks",
    )
    extra_root_files: list[str] = Field(
        default_factory=list,
        description=(
            "Extra non-plan filenames allowed at the plan root, in addition to the "
            "built-in {README.md, CLAUDE.md, mkplan.bash, _TEMPLATE_.md}"
        ),
    )
    journal: PlanWorkflowQaJournalConfig = Field(
        default_factory=PlanWorkflowQaJournalConfig,
        description="Per-plan journalling policy (Plan 00163)",
    )
    plan_doc_size: PlanWorkflowQaPlanDocSizeConfig = Field(
        default_factory=PlanWorkflowQaPlanDocSizeConfig,
        description="Tiered read-cost size limits for plan documents (Plan 00190)",
    )


_DOT_GIT: Final = ".git"

#: The file names the daemon accepts under ``.claude/``, in lookup order.
PROJECT_CONFIG_FILE_NAMES: Final[tuple[str, ...]] = ("hooks-daemon.yaml", "hooks-daemon.yml")


class PlanWorkflowScriptsConfig(BaseModel):
    """Configuration for the `planlib` operator-script safety library (Plan 00213 Phase 2).

    Nested under ``plan_workflow.scripts``. `_planlib.inc.bash` is a sourced
    bash library of safety-critical primitives for plan-folder orchestrator
    scripts (deploy/verify/triage scripts an operator runs from their own
    terminal): script-relative boundary-bounded repo-root resolution, a
    tee'd run log with a deterministic drain, ssh-agent key loading, and the
    state-change gate. Deploying it is a SEPARATE decision from writing
    orchestrator scripts against it — this config only controls whether the
    daemon deploys the library at all (via the same idempotent seam that
    deploys `mkplan.bash`, see `install/plan_workflow.py`).

    Ships OFF by default, and ``root_marker`` has NO default: a wrong default
    silently resolves to *some* directory, and a deployed orchestrator then
    operates on the wrong repository without complaint — the exact incident
    class the library exists to prevent (see the library's own
    `_plan_find_repo_root`/`plan_init`). Requiring it at config-validation
    time surfaces a missing value at daemon-restart, not at first live run.

    Attributes:
        enabled: Master switch. Deploys `_planlib.inc.bash` into the plan
            directory when true (requires `plan_workflow.enabled` too, since
            the library is deployed alongside `mkplan.bash`).
        root_marker: Filename marking this project's repository root for the
            library's boundary-bounded upward walk. REQUIRED when `enabled`
            — deliberately no default. Must not be `.git`: `.git` is the
            walk's BOUNDARY (nested-checkout protection), and using it as the
            marker too means the boundary check can never fire.
        delegate: Optional project-relative command runner a leg delegates
            to (e.g. a wrapper script that resolves credentials/targeting).
            Empty = legs call commands directly.
        check_flag: The dry-run flag threaded into delegated commands by the
            orchestrator's own `--check` flag.
        force_color_var: Optional env var forced to `1` when the console is a
            TTY, so a colour-suppressing tool still colours the console while
            the run log (which strips ANSI) stays clean. Empty disables this.
        scrubber: Optional project-relative secret scrubber invoked on the
            finished run log as `<scrubber> <file>`. Required in practice
            when `track_run_logs` is true.
        track_run_logs: When true, a run without a working scrubber
            quarantines its log to `.unscrubbed` (gitignored) rather than
            leaving an uncommitted-but-unmarked log lying around.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=False,
        description="Deploy the planlib operator-script safety library",
    )
    root_marker: str = Field(
        default="",
        description="Filename marking the repo root boundary; REQUIRED when enabled, no default",
    )
    delegate: str = Field(
        default="",
        description="Project-relative command runner a leg delegates to (optional)",
    )
    check_flag: str = Field(
        default="--check",
        description="Dry-run flag threaded into delegated commands by --check",
    )
    force_color_var: str = Field(
        default="",
        description="Env var forced to 1 when the console is a TTY (optional)",
    )
    scrubber: str = Field(
        default="",
        description="Project-relative secret scrubber for run logs (optional)",
    )
    track_run_logs: bool = Field(
        default=False,
        description="Require a working scrubber; quarantine unscrubbed logs to .unscrubbed",
    )

    @model_validator(mode="after")
    def _validate_root_marker(self) -> "PlanWorkflowScriptsConfig":
        """FAIL FAST on the two ways `root_marker` can silently misresolve.

        Both checks only apply when ``enabled`` — a disabled config never
        deploys anything, so an unset/invalid marker is harmless until the
        library would actually be deployed.
        """
        if not self.enabled:
            return self
        if not self.root_marker:
            raise ValueError(
                "plan_workflow.scripts.root_marker is required when "
                "plan_workflow.scripts.enabled is true — there is deliberately "
                "no default (a wrong default silently resolves to the wrong "
                "repository; see _plan_find_repo_root in _planlib.inc.bash)"
            )
        if self.root_marker == _DOT_GIT:
            raise ValueError(
                "plan_workflow.scripts.root_marker must not be '.git' — .git is "
                "the walk's BOUNDARY (nested-checkout protection); using it as "
                "the marker too means the boundary check can never fire"
            )
        return self


class PlanWorkflowConfig(BaseModel):
    """Configuration for plan workflow system.

    Centralises plan-related configuration that was previously scattered
    across handler options (track_plans_in_project, plan_workflow_docs).

    Attributes:
        enabled: Whether plan workflow tracking is enabled
        directory: Path to plan folder relative to workspace root
        workflow_docs: Path to workflow documentation file
        enforce_claude_code_sync: Whether to enforce plansDirectory sync
        close_requires_human_approval: Whether an agent may flip a PLAN.md to
            a terminal status without a human's approval (Plan 00367)
        qa: Plan QA subsystem policy (Plan 00144)
        scripts: `planlib` operator-script safety library policy (Plan 00213)
    """

    model_config = ConfigDict(extra="forbid")

    # F-PLANDEF (Plan 00137): default False so the shipped default matches the
    # shipped opt-in plan handlers. A stock install no longer deploys CLAUDE/Plan/
    # + mkplan while plan_number_helper et al. ship disabled. Legacy clients that
    # opted in via the per-handler track_plans_in_project option are preserved by
    # migrate_plan_handler_options (which only runs when no explicit top-level
    # plan_workflow block is present); opting in is a single field:
    # `plan_workflow: { enabled: true }`.
    enabled: bool = Field(default=False, description="Enable plan workflow tracking")
    directory: str = Field(
        default="CLAUDE/Plan",
        description="Path to plan folder relative to workspace root",
    )
    workflow_docs: str = Field(
        default="CLAUDE/PlanWorkflow.md",
        description="Path to workflow documentation file",
    )

    # Plan 00649: where NEW plans live. "tree" (default) keeps every plan in the
    # code tree, exactly as before. "hybrid" keeps existing plans in the tree and
    # creates new ones on the orphan `meta_branch`, mounted per folder. "meta_branch"
    # is the whole-directory mount; it is accepted here but no verb implements it yet.
    storage: Literal["tree", "hybrid", "meta_branch"] = Field(
        default="tree",
        description="Where new plans are stored: tree (default), hybrid or meta_branch",
    )
    meta_branch: str = Field(
        default="plans",
        min_length=1,
        description="Name of the orphan branch that holds plans outside the code tree",
    )
    meta_worktree: str = Field(
        default="untracked/plan-meta",
        description="Repo-relative path of the shared worktree of the meta branch",
    )

    @field_validator("directory", "workflow_docs")
    @classmethod
    def validate_paths_are_repo_relative(cls, value: str) -> str:
        """Plan directory / workflow docs are repository-relative (Plan 00303)."""
        return _repo_relative_path(value, "plan_workflow path")

    @field_validator("meta_worktree")
    @classmethod
    def validate_meta_worktree_is_untracked_subdirectory(cls, value: str) -> str:
        """The meta worktree is a proper subdirectory of ``untracked/`` (Plan 00649).

        It is a git worktree checkout; ``.``, ``src`` or any tracked directory
        would nest a second checkout inside the code tree.
        """
        normalised = _repo_relative_path(value, "plan_workflow.meta_worktree")
        parts = normalised.split("/")
        if parts[0] != "untracked" or len(parts) < 2 or ".." in parts:
            raise ValueError(
                f"plan_workflow.meta_worktree must be a subdirectory of 'untracked/', "
                f"got {value!r}"
            )
        return normalised

    enforce_claude_code_sync: bool = Field(
        default=False,
        description="Enforce plansDirectory sync with .claude/settings.json",
    )
    # Plan 00367: OFF by default because a fully completed plan can be closed
    # by the agent that completed it; a mandatory human sign-off "is just
    # going to lead to lots of plans kept open for no good reason". A project
    # that wants the gate turns it on and closes plans by hand (or with
    # `hooks-daemon approve-plan-close NNNNN`).
    close_requires_human_approval: bool = Field(
        default=False,
        description=(
            "When true, an agent's Write/Edit that flips a PLAN.md **Status** to "
            "Complete, Cancelled or Superseded is denied; a human closes the plan "
            "by editing the header themselves or by running "
            "`hooks-daemon approve-plan-close NNNNN` first"
        ),
    )
    qa: PlanWorkflowQaConfig = Field(
        default_factory=PlanWorkflowQaConfig,
        description="Plan QA subsystem policy (Plan 00144)",
    )
    scripts: PlanWorkflowScriptsConfig = Field(
        default_factory=PlanWorkflowScriptsConfig,
        description="`planlib` operator-script safety library policy (Plan 00213)",
    )


class DocumentationTreesConfig(BaseModel):
    """Names of the two audience-split documentation trees (Plan 00284).

    Nested under ``documentation.trees``. The tree NAMES are per-project
    configuration; the SPLIT itself is not optional once
    ``documentation.enabled`` is true — see
    ``CLAUDE/DocumentationStrategy.md`` R2/R3.

    Attributes:
        agent: Root directory of the agent-facing tree (verbose, owns depth)
        human: Root directory of the human-facing tree (terse, may point at
            the agent tree for full depth)
    """

    model_config = ConfigDict(extra="forbid")

    agent: str = Field(default="CLAUDE", description="Root directory of the agent-facing tree")
    human: str = Field(default="docs", description="Root directory of the human-facing tree")
    remote: str = Field(
        default="remote-docs",
        description="Root directory of the vendored remote-docs tree (Plan 00326)",
    )

    @field_validator("agent", "human", "remote")
    @classmethod
    def validate_trees_are_repo_relative(cls, value: str) -> str:
        """Documentation tree roots are repository-relative (Plan 00303)."""
        return _repo_relative_path(value, "documentation tree root")


class DocumentationGeneratedDocEntry(BaseModel):
    """One entry in the generated-docs manifest (R10).

    Attributes:
        glob: Path glob identifying the generated file(s)
        generator: The command that regenerates them, shown in advisories
    """

    model_config = ConfigDict(extra="forbid")

    glob: str = Field(description="Path glob identifying the generated file(s)")
    generator: str = Field(description="Command that regenerates the file(s)")


def _default_generated_docs() -> list[DocumentationGeneratedDocEntry]:
    """Pre-seed the manifest with the daemon's own generated artefact (R10).

    Deliberately does NOT declare the ``<hooksdaemon>...</hooksdaemon>``
    block the daemon also regenerates inside root ``CLAUDE.md`` on every
    restart (see ``ClaudeMdInjector``). That block is generated content
    living inside an otherwise hand-edited file — the manifest here is
    glob-addressable at file granularity only, and a whole-file glob on
    ``CLAUDE.md`` would wrongly flag every legitimate hand-edit to the rest
    of the file. Section-level generation needs a different mechanism
    (marker-bounded diffing, not a path glob) that this manifest does not
    attempt; the omission is a decision, not an oversight (Plan 00284
    Task 3.1b).
    """
    return [
        DocumentationGeneratedDocEntry(
            glob=".claude/HOOKS-DAEMON.md",
            generator="bin/hooks-daemon generate-docs",
        )
    ]


class DocumentationQaConfig(BaseModel):
    """Documentation QA subsystem policy (Plan 00284).

    One policy shared by the three enforcement surfaces (edit-time handler,
    commit gate, sweep) plus the ``docs-qa`` CLI, mirroring
    ``plan_workflow.qa`` (Plan 00144).

    Attributes:
        edit_mode: Stage 1 (EDIT) enforcement mode — the default for
            block-eligible checks that do not have their own
            ``check_modes`` override
        commit_gate_mode: Stage 2 (STAGED) git-commit gate enforcement mode
        sweep_mode: Stage 3 (SWEEP) SessionStart sweep mode — never blocks
        check_modes: Per-check override of ``edit_mode``/``commit_gate_mode``,
            keyed by check id (e.g. ``rules-file-shape: block``)
        grandfather_allowlist: File globs held to advise-only forever (R12)
        generated_docs: Manifest of generated docs (R10), pre-seeded with the
            daemon's own artefact
        registered_module_docs: Registry of sub-``CLAUDE.md`` files that ARE
            a canonical home rather than a routing table (R7d)
        resident_at_imports: The ``@``-import allowlist (R6) — files permitted
            to be resident-imported outside the deliberate root set
        scope_exclude_globs: File globs excluded from the doc corpus
            entirely (Plan 00289) — for FROZEN historical records (a
            versioned upgrade guide, a self-labelled archived draft) whose
            links and structured blocks are never re-verified against
            current truth, unlike ``grandfather_allowlist`` (which still
            indexes the file and merely caps its severity at ADVISE). A
            scope-excluded file is invisible to ``pointer-resolves``,
            ``duplicate-block`` and every other corpus-driven check.
    """

    model_config = ConfigDict(extra="forbid")

    edit_mode: Literal["warn", "block"] = Field(
        default="warn", description="Stage 1 (EDIT) enforcement mode"
    )
    commit_gate_mode: Literal["warn", "block"] = Field(
        default="warn", description="Stage 2 (STAGED) commit-gate enforcement mode"
    )
    sweep_mode: Literal["advise", "off"] = Field(
        default="advise", description="Stage 3 (SWEEP) SessionStart sweep mode"
    )
    check_modes: dict[str, Literal["warn", "block"]] = Field(
        default_factory=dict, description="Per-check override of edit_mode/commit_gate_mode"
    )
    grandfather_allowlist: list[str] = Field(
        default_factory=list, description="File globs held to advise-only forever (R12)"
    )
    generated_docs: list[DocumentationGeneratedDocEntry] = Field(
        default_factory=_default_generated_docs,
        description="Manifest of generated docs (R10), pre-seeded with the daemon's own artefact",
    )
    registered_module_docs: list[str] = Field(
        default_factory=list,
        description="Registry of sub-CLAUDE.md files that ARE a canonical home (R7d)",
    )
    resident_at_imports: list[str] = Field(
        default_factory=lambda: ["CLAUDE.md"],
        description="The @-import allowlist (R6)",
    )
    scope_exclude_globs: list[str] = Field(
        default_factory=list,
        description="File globs excluded from the doc corpus entirely (frozen historical records)",
    )


class DocumentationRemoteConfig(BaseModel):
    """Policy for the vendored remote-docs tree (Plan 00326 Task 3.7).

    Both knobs exist to move a judgement from per-file to per-project.

    ``known_sources`` records a licence review ONCE per domain instead of
    once per capture. Without it every document carries the ``unreviewed``
    sentinel and its advisory fires forever, which is how a warning becomes
    background noise (D13).

    ``default_staleness_days`` is the project's freshness window, so a
    project tracking a fast-moving upstream says so in one place rather than
    on every capture (D6).

    Attributes:
        default_staleness_days: Days a capture stays fresh before the
            staleness advisory fires
        known_sources: Domain to SPDX licence identifier, pre-filling the
            ``licence`` frontmatter field at capture time
    """

    model_config = ConfigDict(extra="forbid")

    default_staleness_days: int = Field(
        default=90,
        gt=0,
        description="Days a captured document stays fresh (0 would be stale on arrival)",
    )
    known_sources: dict[str, str] = Field(
        default_factory=dict,
        description="Domain to licence, pre-filling the licence field at capture time",
    )

    @field_validator("known_sources")
    @classmethod
    def _reject_blank_licences(cls, value: dict[str, str]) -> dict[str, str]:
        """A blank licence satisfies the required field while saying nothing."""
        for domain, licence in value.items():
            if not licence.strip():
                raise ValueError(
                    f"known_sources[{domain!r}] has a blank licence; remove the entry "
                    "or name a licence"
                )
        return value

    def licence_for(self, url_or_host: str) -> str | None:
        """The recorded licence for a URL or bare host, or None.

        Accepts either form because callers hold a URL: making each one parse
        the host itself is how two parsers drift apart. Matching is
        case-insensitive, since host names are.
        """
        import urllib.parse

        parsed = urllib.parse.urlparse(url_or_host)
        host = (parsed.hostname or url_or_host).lower()
        return next(
            (licence for domain, licence in self.known_sources.items() if domain.lower() == host),
            None,
        )


class DocumentationConfig(BaseModel):
    """Configuration for the documentation SSoT enforcement system (Plan 00284).

    Ships OFF by default upstream (``enabled: false``); this repository turns
    it on to dogfood it. Mirrors the ``plan_workflow`` precedent: one shared
    top-level config block so the three enforcement surfaces (edit-time
    handler, commit gate, sweep) and the CLI cannot fragment policy.

    Attributes:
        enabled: Master switch for the documentation QA HANDLERS. The
            ``docs-qa`` CLI runs regardless — an explicit invocation is
            consent.
        trees: Names of the two audience-split documentation trees
        qa: Documentation QA subsystem policy
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=False, description="Enable the documentation QA handlers (CLI always runs)"
    )
    trees: DocumentationTreesConfig = Field(default_factory=DocumentationTreesConfig)
    qa: DocumentationQaConfig = Field(default_factory=DocumentationQaConfig)
    remote: DocumentationRemoteConfig = Field(default_factory=DocumentationRemoteConfig)


class LayoutConfig(BaseModel):
    """Project directory-layout truths that have no other config home (Plan 00288).

    Sibling truths that DO already have a home — doc tree names
    (``documentation.trees``), the plan directory
    (``plan_workflow.directory``) and its archive dir names
    (``plan_workflow.qa.completed_dir``/``cancelled_dir``) — are
    deliberately NOT duplicated here; the ``ProjectLayout`` runtime facade
    (``core/project_layout.py``) composes this block WITH those homes into
    one handler-facing API (DESIGN-layout-ssot.md §2a, decision D2).

    Every list is empty by default (byte-identical zero-config behaviour) and
    ADDITIVE onto the relevant built-in convention/constant unless ``mode``
    is ``replace`` — in which case a list the project actually SET stands
    alone, while a list left unset still falls back to the built-in (DESIGN
    §2c; mirrors how ``secret_file_guard`` scopes its own ``mode`` to the
    option it governs).

    Attributes:
        source_dirs: Extra source directory names/globs, e.g. ``["backend/src"]``
        test_dirs: Extra test directory names/globs, e.g. ``["e2e"]``. A NESTED
            literal entry (``"tests/Small"``) is also a mirror root for
            ``tdd_enforcement``: a source under ``src/`` (or a declared
            ``source_dirs`` name) is expected at
            ``tests/Small/<mirror>/<TestName>`` with no ``test_path_map`` entry
        config_dirs: Extra config directory names, extending the built-in ``config``
        vendor_dirs: Extra vendored/build directory names, extending the
            canonical vendored/build set
        ansible_configs: Play path glob -> repo-relative ``ansible.cfg`` for
            plays kept outside that config's tree; read by both lint gates
        mode: ``additive`` (default — declared lists extend built-ins) or
            ``replace`` (a SET list stands alone; an unset list keeps its
            built-in)
    """

    model_config = ConfigDict(extra="forbid")

    source_dirs: list[str] = Field(
        default_factory=list, description="Extra source directory names/globs"
    )
    test_dirs: list[str] = Field(
        default_factory=list,
        description=(
            "Extra test directory names/globs; a nested literal entry such as "
            "'tests/Small' is also a tdd_enforcement mirror root"
        ),
    )
    config_dirs: list[str] = Field(
        default_factory=list,
        description="Extra config directory names, extending the built-in 'config'",
    )
    vendor_dirs: list[str] = Field(
        default_factory=list,
        description="Extra vendored/build directory NAMES, extending the canonical set",
    )
    vendor_exceptions: list[str] = Field(
        default_factory=list,
        description=(
            "Repo-relative path globs that are NOT vendored even inside a vendor_dirs "
            "name, e.g. a first-party library maintained in place"
        ),
    )
    ansible_configs: dict[str, str] = Field(
        default_factory=dict,
        description=(
            "Governing ansible.cfg for plays kept outside that config's directory tree: "
            "a mapping of play path glob to repo-relative ansible.cfg path, e.g. "
            "{'plays/**': 'infra/ansible.cfg'}. A matching play is checked from the "
            "config's directory with ANSIBLE_CONFIG set; a declared file that does "
            "not exist is an error. Read by lint_on_edit and staged_lint_gate alike."
        ),
    )
    mode: Literal["additive", "replace"] = Field(
        default="additive", description="additive: extend built-ins; replace: SET lists stand alone"
    )

    @field_validator("ansible_configs")
    @classmethod
    def _validate_ansible_configs(cls, value: dict[str, str]) -> dict[str, str]:
        """Each config path is repository-relative, as every config path is."""
        normalised: dict[str, str] = {}
        for glob, config_path in value.items():
            label = f"layout.ansible_configs[{glob!r}]"
            if not glob or not config_path.strip():
                raise ValueError(f"{label}: both the play glob and the config path are required")
            normalised[glob] = _repo_relative_path(config_path, label)
        return normalised

    @field_validator("vendor_exceptions")
    @classmethod
    def _validate_vendor_exceptions(cls, value: list[str]) -> list[str]:
        """Reject absolute paths and `..` escapes, as every config path is.

        A glob is still a repository-relative path, so it inherits the same
        portability rule: an absolute path in committed config is correct on
        exactly one machine, and a path leaving the repository describes
        something the repository does not carry.

        The wildcard segments are left alone -- only the LITERAL leading part
        is normalised, since `_repo_relative_path` would otherwise try to
        resolve `**` as a directory name.
        """
        for entry in value:
            literal, _, _remainder = entry.partition("*")
            _repo_relative_path(literal or ".", "layout.vendor_exceptions entry")
        return value


def _repo_relative_path(value: str, label: str) -> str:
    """Validate and normalise a repository-relative config path (Plan 00296).

    **Config carries ZERO absolute paths.** A repository is mounted at
    different places on different machines -- a container bind mount, a
    developer's home directory, a CI checkout -- so an absolute path in
    committed config is correct on exactly one of them and silently wrong
    everywhere else. Relative-to-the-repo-root is the only form that
    survives being checked out somewhere new.

    Escapes (``..``) are rejected for the same reason: a path that leaves the
    repository is by definition describing something the repository does not
    carry, so it cannot be portable either.

    Normalisation makes ``web/``, ``./web`` and ``web`` one declaration.
    Without that, an equality check (the duplicate-root guard) and a
    path-containment check can disagree about the same directory.

    Args:
        value: The raw configured path.
        label: What is being validated, for the error message.

    Returns:
        The normalised relative path; ``.`` for the repository root itself.

    Raises:
        ValueError: If the path is absolute or escapes the repository.
    """
    return _normalise_repo_relative_path(value, label)


# Public alias (Plan 00303): other modules resolving a config-declared path at
# RUNTIME (outside a pydantic field validator, e.g. an options dict a handler
# reads by hand) reuse this SAME validator rather than growing a copy. Kept as
# an alias rather than a rename so every existing in-module call site stays
# untouched.
validate_repo_relative_path = _repo_relative_path


class ProjectConfig(BaseModel):
    """One declared project within the repository (Plan 00296).

    A project is CONFIGURED, never inferred. The daemon will report that a
    repository looks like a monorepo, but it will not act on that: a wrongly
    guessed boundary leaves enforcement looking healthy while pointing at the
    wrong tree, which is the same silent failure this whole mechanism exists
    to remove.

    ``kind`` and ``bin_dirs`` are optional because they can be filled in by
    convention once the boundary is known -- a declared root containing a
    ``package.json`` is ``node`` with ``node_modules/.bin``. That is
    convention INSIDE a line the user drew, not a guess about where the line
    is. State either explicitly to override.

    Attributes:
        name: Identifier for this project, unique within the block. Used in
            advisory and diagnostic output.
        root: Repository-relative directory, e.g. ``apps/web``. ``.`` declares
            the repository root itself as a project. A declared project need
            NOT contain a manifest -- a config-driven toolchain directory is
            exactly the case declaration exists for.
        kind: Ecosystem name. Unset means infer from the manifest at ``root``.
        bin_dirs: Root-relative tool binary directories. Unset means infer
            from ``kind``; an explicitly EMPTY list declares that this project
            has none, which is a different statement from staying silent.
        layout: This project's OWN directory-layout truths (Plan 00300). Unset
            means this project uses convention/built-in defaults for ITS OWN
            root -- it never inherits the top-level ``layout:`` block, which
            is the ROOT project's layout only, not a global fallback. Same
            declared-not-inferred philosophy as ``root``/``kind``: one
            project's layout must never leak into another's.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, description="Unique identifier for this project")
    root: str = Field(min_length=1, description="Repository-relative project root directory")
    kind: str | None = Field(
        default=None, description="Ecosystem name; unset infers from the manifest at root"
    )
    bin_dirs: list[str] | None = Field(
        default=None, description="Root-relative tool bin dirs; unset infers from kind"
    )
    layout: LayoutConfig | None = Field(
        default=None,
        description="This project's own directory-layout truths; unset uses built-in defaults",
    )

    @field_validator("root")
    @classmethod
    def validate_root_is_repo_relative(cls, value: str) -> str:
        """Roots are repository-relative, normalised, and may not escape."""
        return _repo_relative_path(value, "project root")

    @field_validator("bin_dirs")
    @classmethod
    def validate_bin_dirs_are_repo_relative(cls, value: list[str] | None) -> list[str] | None:
        """Bin dirs are relative to the PROJECT root, under the same rule.

        An absolute ``bin_dirs`` entry would pin a machine-specific toolchain
        path into shared config -- the same portability failure as an absolute
        project root, and easier to miss because it looks like a plausible
        thing to write.
        """
        if value is None:
            return None
        return [_repo_relative_path(entry, "project bin_dirs entry") for entry in value]


class AgentAssetGateConfig(BaseModel):
    """Gating config for one daemon-shipped agent asset (Plan 00279).

    Attributes:
        enabled: Whether the agent is deployed/maintained in
            ``.claude/agents/``. Ships False — every agent asset is opt-in
            unless its spec is gated on another subsystem's key.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=False,
        description="Deploy and maintain this daemon-shipped agent asset",
    )


class AgentsConfig(BaseModel):
    """Configuration for daemon-shipped agent assets (Plan 00279).

    Each entry gates one agent deployed into the client's ``.claude/agents/``
    namespace by the agent-asset subsystem (``install/agent_assets.py``).
    The plan-dedupe scout is gated on ``plan_workflow.enabled`` rather than
    here, preserving its pre-subsystem behaviour.

    Attributes:
        opus_security: Quarantine executor for safeguard-flaggable security
            work (``hooks-daemon-opus-security``). Ships disabled.
        docs_qa: Read-only documentation-SSoT auditor
            (``hooks-daemon-docs-qa``, Plan 00284). Ships disabled.
    """

    model_config = ConfigDict(extra="forbid")

    opus_security: AgentAssetGateConfig = Field(
        default_factory=AgentAssetGateConfig,
        description="hooks-daemon-opus-security quarantine agent (ships disabled)",
    )
    docs_qa: AgentAssetGateConfig = Field(
        default_factory=AgentAssetGateConfig,
        description="hooks-daemon-docs-qa documentation auditor agent (ships disabled)",
    )


class PayloadCaptureConfig(BaseModel):
    """Configuration for daemon-side hook-payload capture (Plan 00158).

    A dogfooding aid: when enabled, the daemon appends the raw ``hook_input`` it
    receives for each event to ``<dir>/<event>.jsonl``. It is toggled here (in
    the tracked config) and applied by a daemon restart — never a Claude Code
    relaunch, since the forwarder is dumb transport and the daemon sees every
    payload.

    Attributes:
        enabled: Master toggle. Default False so the feature ships dormant.
        dir: Directory for capture files. None = ``<untracked>/payload-capture``.
        events: Optional allow-list of event names (e.g. ``["Status"]``). Empty
            = capture every event.
    """

    model_config = ConfigDict(extra="allow")

    enabled: bool = Field(
        default=False,
        description="Capture raw hook payloads to <dir>/<event>.jsonl for dogfooding",
    )
    dir: str | None = Field(
        default=None,
        description="Capture directory. None = <daemon untracked>/payload-capture",
    )
    events: list[str] = Field(
        default_factory=list,
        description="Only capture these event names (e.g. ['Status']). Empty = all events.",
    )


class VerdictLogConfig(BaseModel):
    """Configuration for the daemon's verdict log (Plan 00209).

    Field report background: the daemon makes hundreds of handler decisions
    per session and persisted none of them, so "which handlers earn their
    keep?" and "what is the real false-positive rate per handler?" were
    answerable only by anecdote. When enabled, every matched handler's
    decision is appended to ``verdicts.jsonl`` — ``{ts, session, event,
    tool, handler, verdict, rule, mode, overridden}`` — with no per-handler
    opt-in required (the write happens once in the daemon controller).

    Default-on (Task 2.6): the log records handler/rule/verdict metadata
    only — never tool payloads or file contents — so there is no privacy
    reason to ship it dormant, unlike ``payload_capture`` which DOES record
    raw payloads and is therefore default-off.

    Retention (Task 2.4): ``verdicts.jsonl`` is a bounded ROLLING SAMPLE,
    capped the same way as every other daemon JSONL log (Plan 00181's
    ``cap_log_file``) — NOT a durable lifetime counter. See
    ``daemon/verdict_log.py`` for the full rationale; the `hooks-daemon
    verdicts` report is explicit that its statistics describe the retained
    window, not lifetime totals.

    Status events are excluded (Plan 00234). A status handler RENDERS and can
    only ever return ``allow``, so its records carry no information — yet they
    arrive at the status line's refresh rate. Measured on this project's own
    log, 43,929 of 44,180 retained records were status renders (99.43%),
    filling the 10 MiB cap in **65 minutes**: the log built to answer "which
    handlers earn their keep?" could see one hour of one session. Excluding
    them stretches the same cap to roughly 8 days.

    Attributes:
        enabled: Master toggle. Default True (metadata-only, no payloads).
        max_bytes: Retention cap in bytes before the oldest half is trimmed.
        record_status_events: Opt back in to Status renders, for debugging the
            status line itself. Default False.
    """

    model_config = ConfigDict(extra="allow")

    enabled: bool = Field(
        default=True,
        description="Record every handler decision to verdicts.jsonl (metadata only, no payloads)",
    )
    max_bytes: Annotated[int, Field(gt=0)] = Field(
        default=10 * 1024 * 1024,
        description="Retention cap in bytes for verdicts.jsonl (rolling sample, oldest half trimmed on breach)",
    )
    record_status_events: bool = Field(
        default=False,
        description="Record Status (status-line) renders too. Off by default: they are ~99% of all records, always 'allow', and drown the retained window (Plan 00234)",
    )


class TransportConfig(BaseModel):
    """Per-event socket + Rust relay transport rungs (Plan 00290).

    Governs the whole transport-choice fallback ladder documented in
    ``CLAUDE/Plan/00290-rust-socket-relay-forwarder/DESIGN-socket-relay.md``
    §4-§5: relay binary -> ``nc -U`` -> the permanent bash+python3 rung.
    The relay rung is ON by default and the legacy bash/python3 transport is
    the explicit opt-in (``relay_enabled: false``). A missing or unusable
    relay binary never breaks a hook: the forwarder guard falls through to
    the next rung and the session-start checker says why.

    Attributes:
        relay_enabled: Rung 1, on by default — exec the static Rust relay
            binary. ``false`` is the opt-out to the legacy transport and is
            always respected; an absent key means the default.
        nc_enabled: Rung 2 opt-in — the bash ``nc -U`` path, tried before the
            python3 transport.
        timeout_seconds: Relay ``--timeout-ms`` source (converted at deploy
            time); also the ``nc -w`` budget. Mirrors the python3 transport's
            30s default (``CLAUDE_HOOKS_SOCKET_TIMEOUT`` keeps overriding it).
            At most ``Timeout.RELAY_TIMEOUT_CAP``, so the relay's wait and
            its hand-off end before the hook timeout.
        relay_binary: Absolute-path override for the relay binary. ``None``
            means ``{untracked}/bin/hooks-relay``. EXEMPT from the
            repository-relative rule (Plan 00303): like a system binary
            path, this names an executable that may legitimately live
            outside the repository (a machine-wide install), and the
            override exists precisely to point at one.
        relay_source: How the relay binary at ``relay_binary`` gets there —
            ``"build"`` (compile from source with plain ``rustc``, preferred
            whenever a musl-capable toolchain is present), ``"download"``
            (fetch the digest-verified precompiled asset from the matching
            GitHub release), ``"auto"`` (build when a musl-capable toolchain
            is present, otherwise or on build failure download), or ``None``
            (an explicit ``null``: neither route runs and the binary must
            already be in place). Default ``"auto"``.
    """

    model_config = ConfigDict(extra="forbid")

    relay_enabled: bool = Field(
        default_factory=relay_supported_by_host,
        description=(
            "Rung 1: exec the static relay binary (default on where a relay binary "
            "exists for the host, else off; false = legacy transport)"
        ),
    )
    nc_enabled: bool = Field(
        default=False,
        description="Rung 2: bash nc -U path (opt-in)",
    )
    timeout_seconds: Annotated[int, Field(gt=0)] = Field(
        default=30,
        description="Relay --timeout-ms source; also nc -w budget",
    )
    relay_binary: str | None = Field(
        default=None,
        description="Absolute-path override; null = {untracked}/bin/hooks-relay",
    )
    relay_source: Literal["build", "download", "auto"] | None = Field(
        default="auto",
        description=(
            "How the relay binary is provisioned at install/upgrade time: "
            "'build' (plain rustc, no cargo, preferred when a musl-capable "
            "toolchain is present), 'download' (digest-verified GitHub "
            "release asset) or 'auto' (build when a musl-capable toolchain "
            "is present, otherwise - or when the build fails - download). "
            "Default auto; an explicit null = neither route runs and the "
            "binary must already be in place."
        ),
    )

    # The configured timeout_seconds when it was over the cap; None otherwise.
    _configured_timeout_seconds: int | None = PrivateAttr(default=None)

    @model_validator(mode="after")
    def timeout_fits_the_hook_timeout(self) -> Self:
        """Cap a relay wait that could outlast the hook (Plan 00466 N126 F3).

        A failed PreToolUse exchange is handed to the forwarder after the
        relay's wait, and Claude Code cancels the hook at its registered
        timeout, which lets the tool call run unjudged. A larger value is
        lowered to the cap with a warning rather than refused (round 3): a
        daemon that will not start denies every PreToolUse call, the Edit
        that would fix the config included, and a value the previous release
        accepted must not lock a session out. The cap keeps the invariant
        either way. The configured value is kept so ``timeout_problem`` can
        be shown at session start, and the upgrade advisory reports it first.
        """
        if self.timeout_seconds > Timeout.RELAY_TIMEOUT_CAP:
            self._configured_timeout_seconds = self.timeout_seconds
            self.timeout_seconds = Timeout.RELAY_TIMEOUT_CAP
            logger.warning("%s", self.timeout_problem)
        return self

    @property
    def timeout_problem(self) -> str | None:
        """Why the configured ``timeout_seconds`` is not the one in force, or None."""
        if self._configured_timeout_seconds is None:
            return None
        return (
            f"daemon.transport.timeout_seconds={self._configured_timeout_seconds} is too "
            f"long; using {Timeout.RELAY_TIMEOUT_CAP}. The relay waits this long for the "
            f"daemon, then may take up to {Timeout.RELAY_HANDOFF_BUDGET}s handing a failed "
            f"PreToolUse call to the forwarder, and {Timeout.RELAY_HOOK_TIMEOUT_MARGIN}s is "
            "kept for start-up and the answer. Claude Code cancels the hook at the "
            f"{Timeout.REGISTERED_HOOK_TIMEOUT}s hook timeout the daemon registers, and a "
            "cancelled PreToolUse hook lets the call run unjudged. To fix: set it to "
            f"{Timeout.RELAY_TIMEOUT_CAP} or less in .claude/hooks-daemon.yaml."
        )

    @property
    def per_event_sockets_needed(self) -> bool:
        """True when any rung requires the daemon's per-event listeners (§1.3)."""
        return self.relay_enabled or self.nc_enabled

    @property
    def client_budget_seconds(self) -> float:
        """The tightest client socket timeout a request can meet under this config.

        The python rung (``Timeout.SOCKET_DISPATCH_ROUNDTRIP``) is every
        forwarder's fallback, so it always binds; an enabled per-event rung
        adds ``timeout_seconds`` (relay ``--timeout-ms``, ``nc -w``).
        """
        budget = Timeout.SOCKET_DISPATCH_ROUNDTRIP
        if self.per_event_sockets_needed:
            return min(budget, float(self.timeout_seconds))
        return budget


class ChainConfig(BaseModel):
    """Handler-chain dispatch options — ``daemon.chain`` (Plan 00242).

    The chain merges every matched handler's result most-restrictive-wins,
    and an ALLOW never ends the chain. What this block controls is what
    happens AFTER a deny.

    Attributes:
        collect_all_violations: When False (default) a restrictive decision
            from a terminal handler ends the chain, so a tool call that
            violates three rules is reported one rule per round trip. When
            True the chain keeps running after a deny, collects every deny
            and every advisory, and returns ONE merged response: the first
            (highest-priority) deny leads and owns the ``To disable:``
            footer, the other denies follow as bounded excerpts naming
            their handler, and the advisories are summarised in one table.
            Costs the extra handlers' execution time on the blocked path;
            ``CLAUDE/Plan/00242-terminal-handlers-are-a-flawed-primitive/
            MEASUREMENTS.md`` records the numbers.
        deadline_seconds: Per-event chain deadline (Plan 00466 N25/N34/N40),
            well under the client's own socket timeout (30s). Originally
            motivated by that client-side timeout failing the WHOLE chain
            open on expiry, so a merely slow handler bypassed every guard
            behind it, not just itself; the client itself now fails CLOSED
            on its own timeout for PreToolUse (Plan 00466 N40 M1/N25,
            ``.claude/init.sh``), but this deadline still matters on its own
            terms -- it is what tells a slow, merely-overloaded host apart
            from an actually-malicious payload, denying only the
            ``SAFETY``+``BLOCKING`` handlers that did not get to run rather
            than the whole call. Checked BETWEEN handlers, and (Plan 00466
            N40 m1) the
            WHOLE per-handler loop is dispatched as ONE bounded call, on its
            own fresh daemon thread (Plan 00466 N40 n1: not a thread pool —
            see ``BoundedDispatcher``) — a handler slow enough within its own
            ``matches()``/``handle()`` call (``secret_file_guard`` measured
            at 48.958s on 4 MB input) reproduces the exact bypass this exists
            to close otherwise, and the whole-chain dispatch bounds that case
            too. Either way, a handler tagged both ``SAFETY`` and
            ``BLOCKING`` not judged in time is denied, naming the handler,
            "not judged in time"; any other not-yet-run handler is skipped
            with a context note. ``None`` disables enforcement entirely (NOT
            recommended: a slow handler can then exhaust the client's own
            timeout, which fails the whole chain open with no guard getting
            a say).
        max_safety_input_bytes: Defence in depth alongside
            ``deadline_seconds`` (Plan 00466 N34 remedy 3): the serialised
            size of the WHOLE ``tool_input`` dict (Plan 00466 n24 review B1,
            m5 -- a fixed field list missed MultiEdit's ``edits[]``,
            NotebookEdit's ``new_source`` and, most importantly, Write/Edit's
            own ``file_path``: B2's actual attack vector was a ~90 KB path
            that never touched ``content`` at all; see
            ``chain._safety_payload_size``) is
            checked BEFORE dispatch is even attempted, so a truly pathological
            payload fails fast and cheaply rather than paying dispatch
            overhead only to be cut off by the deadline anyway. 2 MB (the
            default) is comfortably above ordinary source files (typically
            well under a few hundred KB) and even a large generated asset,
            while still catching a payload far outside normal use early. This
            is NOT the only guarantee against a slow handler — ``deadline_
            seconds``'s per-handler bound (N34) already caps worst-case wall
            clock regardless of size — so raising or disabling this (``None``)
            is safe as long as ``deadline_seconds`` stays enforced. A SAFETY
            +BLOCKING handler over the limit is denied, naming the size and
            the limit; any other SAFETY handler is skipped with a context
            note.
        straggler_unhealthy_count: Plan 00466 N40 M2. ``get_health()``
            reports "degraded" once this many BoundedDispatcher stragglers
            (handlers still running past their own dispatch timeout) are
            alive at once. None disables straggler-count-driven health
            reporting.
        straggler_restart_after_seconds: Plan 00466 N40 M2. The daemon
            self-restarts once its OLDEST straggler has run this long,
            rather than staying wedged behind an unbounded pileup. None
            disables self-restart.
        max_inflight: Plan 00533 (issue #124). How many chains the shared
            ``BoundedDispatcher`` runs at once, across every session this
            daemon serves. 16 by default; a host running many concurrent
            sessions on one daemon may need more.
        slot_wait_seconds: Plan 00533. How long a chain that finds every slot
            taken waits for one before it is refused ("dispatch pool
            saturated"). Spent from the chain's own deadline. 0 refuses at
            once.
    """

    model_config = ConfigDict(extra="forbid")

    collect_all_violations: bool = Field(
        default=False,
        description=(
            "Keep running after a deny and report every violation of a tool "
            "call in one merged response (opt-in; default short-circuits on "
            "the first terminal deny)"
        ),
    )
    deadline_seconds: Annotated[float, Field(gt=0)] | None = Field(
        default=Timeout.CHAIN_DEADLINE_DEFAULT,
        description=(
            "Per-event chain deadline in seconds, well under the client's "
            "own socket timeout. Enforced BETWEEN handlers and around each "
            "handler's own matches()/handle() call (Plan 00466 N34). A "
            "SAFETY+BLOCKING handler not judged in time is denied as 'not "
            "judged in time'; any other not-yet-run handler is skipped. "
            "None disables enforcement."
        ),
    )
    max_safety_input_bytes: Annotated[int, Field(gt=0)] | None = Field(
        default=Timeout.SAFETY_INPUT_SIZE_CAP_BYTES,
        description=(
            "Defence in depth alongside deadline_seconds (Plan 00466 N34): "
            "a SAFETY handler whose bulk-text input (Bash command, Write "
            "content, Edit old_string/new_string) exceeds this many bytes is "
            "denied before dispatch is even attempted, rather than paying "
            "dispatch overhead only to be cut off by the deadline. None "
            "disables this check (deadline_seconds still applies)."
        ),
    )
    straggler_unhealthy_count: Annotated[int, Field(ge=1)] | None = Field(
        default=Timeout.STRAGGLER_UNHEALTHY_COUNT,
        description=(
            "Plan 00466 N40 M2: number of concurrently-abandoned handler "
            "dispatches (BoundedDispatcher stragglers -- a handler still "
            "running past its own deadline_seconds timeout) at or above "
            "which get_health() reports 'degraded'. None disables straggler "
            "health reporting entirely (status is never flipped by it)."
        ),
    )
    straggler_restart_after_seconds: Annotated[float, Field(gt=0)] | None = Field(
        default=Timeout.STRAGGLER_RESTART_AFTER_SECONDS,
        description=(
            "Plan 00466 N40 M2: once the OLDEST straggler has been running "
            "this many seconds, the daemon self-restarts (exits; the "
            "client's own lazy auto-start brings up a fresh process on the "
            "next hook call) rather than staying wedged indefinitely with a "
            "16-straggler pileup denying every PreToolUse call and no way "
            "out short of a manual restart. None disables self-restart."
        ),
    )
    max_inflight: Annotated[int, Field(ge=1)] = Field(
        default=Timeout.DISPATCH_MAX_INFLIGHT,
        description=(
            "Plan 00533: how many handler chains the daemon runs at once, "
            "across every session it serves. A chain beyond it waits "
            "slot_wait_seconds for a slot, then is refused as 'dispatch pool "
            "saturated' (denied when it holds a SAFETY+BLOCKING handler)."
        ),
    )
    slot_wait_seconds: Annotated[float, Field(ge=0, lt=Timeout.CHAIN_DEADLINE_DEFAULT)] = Field(
        default=Timeout.DISPATCH_SLOT_WAIT_SECONDS,
        description=(
            "Plan 00533: seconds a chain that finds every max_inflight slot "
            "taken waits for one before it is refused. Spent from the chain's "
            "own deadline. 0 refuses at once."
        ),
    )

    def deadline_for(self, event: EventType) -> float | None:
        """Return the chain deadline that applies to ``event`` (Plan 00512).

        WorktreeCreate and WorktreeRemove are not guards: they run git, whose
        budget is longer than ``deadline_seconds``, so they get the larger of
        the configured deadline and their own ``Timeout.EVENT_CHAIN_DEADLINE``.
        Every other event gets ``deadline_seconds`` unchanged, and ``None``
        (enforcement disabled) stays ``None`` for all of them.
        """
        if self.deadline_seconds is None:
            return None
        floor = Timeout.EVENT_CHAIN_DEADLINE.get(event)
        if floor is None:
            return self.deadline_seconds
        return max(self.deadline_seconds, floor)

    def deadline_problem(self, client_budget_seconds: float, budget_name: str) -> str | None:
        """Say why ``deadline_seconds`` cannot beat a client budget, if it cannot.

        Plan 00466 N40 m6: the daemon's deadline-triggered deny names the
        handler that was not judged in time, but only if it reaches the client
        before the client's own timeout fires, with margin left to serialise
        and flush it. Past that budget the client answers first -- a PreToolUse
        call is still denied (``socket_timeout``), just without the name.

        A problem, not a ``ValueError`` (Plan 00466 N40 review 2 mA4): a
        rejected value stops the daemon starting, which leaves every guard off.
        ``DaemonConfig.chain_deadline_problems`` collects this for health.

        Args:
            client_budget_seconds: The client timeout the deadline must beat.
            budget_name: Names that timeout, so the operator can tell which
                setting to change.

        Returns:
            The problem, or ``None`` when the deadline leaves the margin (or is
            ``None``, which disables enforcement and has nothing to compare).
        """
        if self.deadline_seconds is None:
            return None
        margin = Timeout.CHAIN_DEADLINE_SOCKET_MARGIN_SECONDS
        if self.deadline_seconds >= client_budget_seconds:
            return (
                f"daemon.chain.deadline_seconds ({self.deadline_seconds}s) is not "
                f"below {budget_name} ({client_budget_seconds}s): the client gives "
                "up before the daemon's deadline-triggered deny can be sent back. "
                "Lower deadline_seconds."
            )
        if client_budget_seconds - self.deadline_seconds < margin:
            return (
                f"daemon.chain.deadline_seconds ({self.deadline_seconds}s) leaves "
                f"less than {margin}s of margin before {budget_name} "
                f"({client_budget_seconds}s) -- not enough time to serialise and "
                "flush the deadline-triggered response. Lower deadline_seconds by "
                f"at least {margin - (client_budget_seconds - self.deadline_seconds)}s."
            )
        return None


#: The lowest non-zero ``daemon.memory.rss_ceiling_mib``. A ceiling under what a
#: freshly started daemon already holds would recycle it on every hook call.
RSS_CEILING_FLOOR_MIB: Final = 256


class MemoryConfig(BaseModel):
    """Daemon memory options (Plan 00648 Task 3.1).

    Attributes:
        rss_ceiling_mib: Resident memory, in MiB, past which the daemon recycles
            itself: it finishes in-flight requests, exits cleanly, and the next
            hook call lazy-starts a fresh one. 0 disables the ceiling; a value
            below ``RSS_CEILING_FLOOR_MIB`` is raised to it with a warning. The default is
            about twice the 350 MiB high-water seen on a live daemon.
    """

    model_config = ConfigDict(extra="forbid")

    rss_ceiling_mib: int = Field(
        default=768,
        description="RSS in MiB past which the daemon recycles itself; 0 disables",
    )

    @field_validator("rss_ceiling_mib")
    @classmethod
    def _zero_or_at_least_the_floor(cls, value: int) -> int:
        """Raise a ceiling a fresh daemon would already be over to the floor.

        Clamped, not refused: an invalid config puts the daemon in degraded
        mode, which is far worse than a ceiling a little higher than asked.
        """
        if value < 0:
            raise ValueError(f"rss_ceiling_mib must be 0 (off) or positive, got {value}")
        if 0 < value < RSS_CEILING_FLOOR_MIB:
            logger.warning(
                "daemon.memory.rss_ceiling_mib %d is below the %d MiB floor (a fresh daemon "
                "would recycle on every hook call); using %d",
                value,
                RSS_CEILING_FLOOR_MIB,
                RSS_CEILING_FLOOR_MIB,
            )
            return RSS_CEILING_FLOOR_MIB
        return value


class DaemonConfig(BaseModel):
    """Configuration for the daemon server.

    Attributes:
        idle_timeout_seconds: Seconds of inactivity before shutdown
        memory: Memory options, including the RSS ceiling (Plan 00648)
        log_level: Logging level
        socket_path: Custom socket path (None = auto). EXEMPT from the
            repository-relative rule (Plan 00303): an AF_UNIX socket is
            RUNTIME state, not a repository artefact -- it commonly needs to
            live under ``/tmp`` or similar to stay under the platform's short
            socket-path length limit, which a repo-nested path cannot
            guarantee.
        pid_file_path: Custom PID file path (None = auto). Same exemption as
            ``socket_path``: daemon runtime state, not a repository artefact.
        log_buffer_size: Size of in-memory log buffer
        request_timeout_seconds: Request processing timeout
        self_install_mode: Whether daemon runs from project root (vs .claude/hooks-daemon/)
        strict_mode: Fail-fast on ALL errors (handler exceptions, validation errors, etc.)
        omit_permission_surface: Opt in to omitting the daemon's PermissionRequest hook
            and permissions.deny rules (Plan 00474); default off
        input_validation: Input validation configuration
        expected_version: Daemon version this project expects (Plan 00477), strictly
            X.Y.Z. Written by install and upgrade; ``.claude/provision.sh`` installs
            exactly this version into a fresh checkout. Distinct from the top-level
            ``version``, which is the config SCHEMA version.
        unprovisioned_mode: What the hooks do in a checkout that has the tracked
            assets but no daemon (Plan 00477): ``warn`` (default) tells the human and
            the agent loudly and blocks nothing, ``block`` also denies every tool call
            except the provision command. Read by ``init.sh`` in bash, since no daemon
            exists to read it; ``ci_enabled: true`` keeps its own blocking behaviour.
    """

    model_config = ConfigDict(extra="allow")

    expected_version: str | None = Field(
        default=None,
        pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$",
        description="Daemon version this project expects (X.Y.Z); provision installs exactly it",
    )
    unprovisioned_mode: Literal["warn", "block"] = Field(
        default="warn",
        description="An unprovisioned checkout: warn loudly (default) or block tool calls",
    )
    idle_timeout_seconds: Annotated[int, Field(ge=1)] = Field(
        default=600,
        description="Idle timeout in seconds",
    )
    memory: MemoryConfig = Field(
        default_factory=MemoryConfig,
        description="Memory options: the RSS ceiling that recycles a bloated daemon",
    )
    log_level: LogLevel = Field(default=LogLevel.INFO, description="Log level")
    socket_path: str | Path | None = Field(default=None, description="Custom socket path")
    pid_file_path: str | Path | None = Field(default=None, description="Custom PID file path")
    log_buffer_size: Annotated[int, Field(ge=100, le=100000)] = Field(
        default=1000,
        description="In-memory log buffer size",
    )
    request_timeout_seconds: Annotated[int, Field(ge=1, le=300)] = Field(
        default=30,
        description="Request timeout in seconds",
    )
    self_install_mode: bool = Field(
        default=False,
        description="Self-install mode: daemon runs from project root instead of .claude/hooks-daemon/",
    )
    strict_mode: bool = Field(
        default=False,
        description="Strict mode: FAIL FAST on ALL errors - handler exceptions, validation errors, etc. (fail-closed vs fail-open)",
    )
    omit_permission_surface: StrictBool = Field(
        default=False,
        description=(
            "Register no PermissionRequest hook and write no permissions.deny rules, so "
            "Claude Code's critical-path removal prompt is not forced on in bypass sessions "
            "(Plan 00474). Lowers defence in depth for sessions NOT in bypass mode"
        ),
    )
    input_validation: InputValidationConfig = Field(
        default_factory=InputValidationConfig,
        description="Input validation configuration",
    )
    payload_capture: PayloadCaptureConfig = Field(
        default_factory=PayloadCaptureConfig,
        description="Dogfooding: daemon-side raw hook-payload capture configuration",
    )
    verdict_log: VerdictLogConfig = Field(
        default_factory=VerdictLogConfig,
        description="Verdict log configuration (Plan 00209): per-decision audit trail",
    )
    transport: TransportConfig = Field(
        default_factory=TransportConfig,
        description="Per-event socket + Rust relay transport rungs (Plan 00290)",
    )
    chain: ChainConfig = Field(
        default_factory=ChainConfig,
        description="Handler-chain dispatch options (Plan 00242): collect-all-violations mode",
    )
    languages: list[str] | None = Field(
        default=None,
        description="Project-level language filter. When set, only handlers for these languages are active. None = ALL languages.",
    )
    exclude_paths: list[str] = Field(
        default_factory=list,
        description="Project-level glob patterns exempted from every handler that supports path exclusion, in addition to that handler's own exclude_paths option and its built-in defaults — the three sources are additive and none overrides another. Gitignore-style globs (*, ?, **). The handler set is deliberately not enumerated here: this description named four while six consumed it, and Plan 00251 made it eight; grep for handler_excludes_path to see the current callers.",
    )
    enforce_single_daemon_process: bool = Field(
        default=False,
        description="Enforce single daemon process per project. When enabled, checks for multiple daemon processes and cleans them up. Auto-enabled in container environments. Requires process verification to prevent killing wrong processes.",
    )
    default_mode: str = Field(
        default="default",
        description="Default daemon mode on startup. Values: 'default' (normal operation), 'unattended' (blocks Stop events to keep Claude working).",
    )
    stale_file_days: Annotated[int, Field(ge=1, le=365)] = Field(
        default=7,
        description="Number of days before daemon runtime files (sock, pid, socket-path) are considered stale and removed on startup. Active daemons touch their files periodically to stay fresh.",
    )
    spend_ledger_retention_days: Annotated[int, Field(ge=1, le=365)] = Field(
        default=90,
        description="Number of days a session's spend ledger (spend-ledger/<session>/ and the per-agent cache-sidecar rows) is kept before the startup cleanup removes it. Longer than stale_file_days because the ledger is the evidence for later decisions about the spend levers (Plan 00471).",
    )

    @field_validator("exclude_paths", mode="before")
    @classmethod
    def reduce_exclude_paths_to_patterns(cls, v: Any) -> Any:
        """Accept ``{pattern, reason}`` entries; consumers receive plain globs."""
        return plain_patterns(v, where="daemon.exclude_paths")

    @field_validator("socket_path", "pid_file_path", mode="before")
    @classmethod
    def convert_path_to_str(cls, v: str | Path | None) -> str | None:
        """Convert Path objects to strings for storage."""
        if isinstance(v, Path):
            return str(v)
        return v

    @property
    def chain_deadline_problems(self) -> list[str]:
        """Why ``chain.deadline_seconds`` cannot beat the client timeout this
        config deploys (Plan 00466 N40 review 2 mA4); empty when it can.

        Checked against ``transport.client_budget_seconds``, not only the python
        rung's constant: an enabled relay or ``nc`` rung gives up after
        ``transport.timeout_seconds``, which may be shorter. The problem names
        whichever setting binds. The daemon reports these in ``health`` as a
        degraded reason; see ``ChainConfig.deadline_problem`` for why they are
        not validation errors.
        """
        budget = self.transport.client_budget_seconds
        if budget < Timeout.SOCKET_DISPATCH_ROUNDTRIP:
            budget_name = "transport.timeout_seconds (the relay/nc client timeout)"
        else:
            budget_name = "the client's own socket timeout"
        problem = self.chain.deadline_problem(budget, budget_name)
        return [problem] if problem is not None else []

    @property
    def config_problems(self) -> list[str]:
        """Config values the daemon runs with other than as written; empty when none.

        Not validation errors (Plan 00466 round 3): the daemon adjusts each to
        a safe value and starts, and hands these to the SessionStart
        config-problem advisory, since a warning only in its log goes unseen.
        """
        problem = self.transport.timeout_problem
        return [problem] if problem is not None else []

    @property
    def socket_path_obj(self) -> Path | None:
        """Get socket_path as Path object."""
        return Path(self.socket_path) if self.socket_path else None

    @property
    def pid_file_path_obj(self) -> Path | None:
        """Get pid_file_path as Path object."""
        return Path(self.pid_file_path) if self.pid_file_path else None

    def get_socket_path(self, workspace_root: Path) -> Path:
        """Get the socket path, using default if not specified.

        Args:
            workspace_root: Workspace root directory

        Returns:
            Path to socket file
        """
        # Use paths.py for consistent path generation with init.sh; a configured
        # path is fitted to the AF_UNIX limit by the same function (Plan 00628).
        from claude_code_hooks_daemon.daemon import paths

        if self.socket_path:
            return paths.fit_socket_path(workspace_root, self.socket_path)
        return paths.get_socket_path(workspace_root)

    def get_pid_file_path(self, workspace_root: Path) -> Path:
        """Get the PID file path, using default if not specified.

        Args:
            workspace_root: Workspace root directory

        Returns:
            Path to PID file
        """
        from claude_code_hooks_daemon.daemon import paths

        if self.pid_file_path:
            return paths.fit_pid_path(workspace_root, self.pid_file_path)
        return paths.get_pid_path(workspace_root)


class WorktreeConfig(BaseModel):
    """Worktree-workflow policy (Plan 00367 Phase 4).

    The deployed ``Worktree.core.md`` told every agent to ask a human before
    merging a parent worktree into main, and nothing enforced it. The
    parent-to-main merge now happens once verification passes; a project that
    wants a human in that loop turns this key on and the
    ``merge_to_main_approval`` handler denies the merge until a human runs
    ``hooks-daemon approve-merge <branch>``.

    Attributes:
        merge_to_main_requires_human_approval: When true, a ``git merge`` (or
            ``gh pr merge``) run in the MAIN checkout while it is on the
            default branch is denied until a human records a one-shot
            approval for that branch. A merge in a linked worktree (child to
            parent) is never gated.
    """

    model_config = ConfigDict(extra="forbid")

    merge_to_main_requires_human_approval: bool = Field(
        default=False,
        description=(
            "When true, a git merge run in the main checkout on the default branch "
            "is denied until a human runs `hooks-daemon approve-merge <branch>`"
        ),
    )


#: Dormancy stage days ``(advisory, noisy, block)`` per preset (Plan 00558 DESIGN.md
#: section 4). ``strict`` warns noisily from day 3 because a quiet stage four days
#: before the block is too easy to miss.
BRANCH_DORMANCY_PRESETS: dict[str, tuple[int, int, int]] = {
    "standard": (7, 14, 30),
    "strict": (3, 3, 7),
}

#: ``branches.default`` value meaning "ask git" (``git_sync.default_branch``).
BRANCH_DEFAULT_AUTO = "auto"

#: ``branches.mode`` values (Plan 00654): work on named branches, or commit and push
#: straight to the default branch.
BRANCH_MODE_FEATURE: Literal["feature-branch"] = "feature-branch"
BRANCH_MODE_SINGLE: Literal["single-branch"] = "single-branch"

#: ``branches.wip.stack_max_depth`` default (Plan 00594 Task 4.6, DESIGN.md 7.1). Small on
#: purpose (N687): a branch cut from a work branch is a stack link in git's eyes, real or not,
#: so the discount a stack can earn must stay too small to stretch the cap far.
DEFAULT_STACK_MAX_DEPTH = 2


class BranchLadderConfig(BaseModel):
    """The warning ladder of one pool (Plan 00619): percent of its block point in use.

    A pool at ``warn`` percent is warned once per session, at ``strong`` percent
    warned more firmly once per session, and at ``very_strong`` percent warned on
    every tool call and prompt until it drops below. The block at 100 percent is
    not configurable here.
    """

    model_config = ConfigDict(extra="forbid")

    warn: Annotated[int, Field(ge=1, le=99)] = Field(default=60)
    strong: Annotated[int, Field(ge=1, le=99)] = Field(default=80)
    very_strong: Annotated[int, Field(ge=1, le=99)] = Field(default=90)

    @model_validator(mode="after")
    def validate_order(self) -> Self:
        """Require ``warn < strong < very_strong`` so each level is reachable."""
        if not self.warn < self.strong < self.very_strong:
            raise ValueError(
                "ladder: percentages must satisfy warn < strong < very_strong; got "
                f"{self.warn}/{self.strong}/{self.very_strong}"
            )
        return self


class BranchWipConfig(BaseModel):
    """``branches.wip``: the repository-wide cap on open work branches."""

    model_config = ConfigDict(extra="forbid")

    ladder: BranchLadderConfig = Field(
        default_factory=BranchLadderConfig,
        description="Warning percentages of the block point (cap + creation_grace)",
    )
    cap: Annotated[int, Field(ge=1)] = Field(default=10, description="Open work branches allowed")
    mode: Literal["block", "warn", "off"] = Field(default="block")
    count_remote: bool = Field(
        default=True, description="Remote-only branches count; identical tips count once"
    )
    creation_grace: Annotated[int, Field(ge=0)] = Field(
        default=2,
        description="Creation is denied only at cap + this many; below that it warns "
        "(pressure lands at stop and session start; 0 restores the deny at the cap)",
    )
    stack_max_depth: Annotated[int, Field(ge=1)] = Field(
        default=DEFAULT_STACK_MAX_DEPTH,
        description="A stack of dependent branches (each tip a strict ancestor of the next) "
        "counts 1 against cap up to this many links; each link past it counts 1 more",
    )


class BranchPoolConfig(BaseModel):
    """A pool other than open work: its cap, its member age limit and its mode.

    ``cap`` None means ``wip.cap``; ``max_age_days`` None means the dormancy
    preset's block stage (Plan 00571 DESIGN.md section 3).
    """

    model_config = ConfigDict(extra="forbid")

    cap: Annotated[int, Field(ge=1)] | None = Field(
        default=None, description="Branches allowed in this pool; null = branches.wip.cap"
    )
    max_age_days: Annotated[int, Field(ge=1)] | None = Field(
        default=None, description="Age at which a member is stale; null = dormancy block_days"
    )
    mode: Literal["block", "warn", "off"] = Field(default="block")
    ladder: BranchLadderConfig = Field(
        default_factory=BranchLadderConfig,
        description="Warning percentages of this pool's cap",
    )


class BranchParkedConfig(BranchPoolConfig):
    """``branches.parked``: branches whose tip carries a ``Parked-Reason`` trailer."""


class BranchParkConfig(BaseModel):
    """``branches.park``: what ``branch-park`` does by default (a flag overrides per call).

    By default (#391, the owner's ruling) a park is recorded in git config only: no
    trailer commit at the tip, so the branch and any QA already run on it are
    untouched, and nothing is pushed. Such a park is local to this clone and
    invisible to other checkouts. ``commit: true`` writes the empty
    ``Parked-Reason`` commit instead, and ``push: true`` pushes it. A park with no
    commit is never pushed, because the record is not a ref.
    """

    model_config = ConfigDict(extra="forbid")

    commit: bool = Field(
        default=False, description="Write the empty Parked-Reason trailer commit (opt-in)"
    )
    push: bool = Field(default=False, description="Push the branch after parking it (opt-in)")


class BranchMergedConfig(BranchPoolConfig):
    """``branches.merged``: merged branches not yet deleted.

    ``max_age_days`` applies to a branch kept with ``branch-keep``; an unkept
    merged branch is cleanup debt with no age allowance.
    """


class BranchDuplicatesConfig(BaseModel):
    """``branches.duplicates``: the duplicate-stem warning (never blocks)."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["warn", "off"] = Field(default="warn")


class BranchDormancyConfig(BaseModel):
    """``branches.dormancy``: preset plus optional per-stage overrides.

    The effective value of a stage is its explicit key when set, else the
    preset's. The EFFECTIVE values are validated, so an override that inverts
    the stages under the chosen preset fails the load.
    """

    model_config = ConfigDict(extra="forbid")

    preset: Literal["standard", "strict"] = Field(default="standard")
    advisory_days: Annotated[int, Field(ge=1)] | None = Field(default=None)
    noisy_days: Annotated[int, Field(ge=1)] | None = Field(default=None)
    block_days: Annotated[int, Field(ge=1)] | None = Field(default=None)
    mode: Literal["block", "warn", "off"] = Field(default="block")

    @property
    def effective_days(self) -> tuple[int, int, int]:
        """``(advisory, noisy, block)`` after applying the preset."""
        advisory, noisy, block = BRANCH_DORMANCY_PRESETS[self.preset]
        return (
            advisory if self.advisory_days is None else self.advisory_days,
            noisy if self.noisy_days is None else self.noisy_days,
            block if self.block_days is None else self.block_days,
        )

    @model_validator(mode="after")
    def validate_stage_order(self) -> Self:
        """Require ``advisory_days <= noisy_days < block_days`` on the effective values."""
        advisory, noisy, block = self.effective_days
        if not advisory <= noisy < block:
            raise ValueError(
                "branches.dormancy: effective days must satisfy "
                f"advisory_days <= noisy_days < block_days; preset {self.preset!r} "
                f"with overrides gives {advisory}/{noisy}/{block}"
            )
        return self


class BranchStopGuardConfig(BaseModel):
    """``branches.stop_guard``: the Stop and SubagentStop guard."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["block", "warn", "off"] = Field(default="block")
    unpushed_subagent: Literal["block", "advise", "off"] = Field(default="block")
    include_default: bool = Field(
        default=False, description="Judge the default branch and integration lines at stop too"
    )


class BranchForceRemovalConfig(BaseModel):
    """``branches.force_removal``: lossless ``worktree remove --force`` and ``branch -D``."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["block", "off"] = Field(default="block")


class BranchEvacuationConfig(BaseModel):
    """``branches.evacuation``: the evacuate-then-destroy shape."""

    model_config = ConfigDict(extra="forbid")

    mode: Literal["block", "warn", "off"] = Field(default="block")


class BranchCleanupAfterMergeConfig(BaseModel):
    """``branches.cleanup_after_merge``: what happens to a branch once merged.

    ``regenerable`` names the ignored stores a typed ``git worktree remove`` may lose
    without being refused (dialect: ``utils/regenerable_paths``). The daemon's own
    removals do not read it (``branch_cleanup.removal_regenerable``).
    """

    model_config = ConfigDict(extra="forbid")

    mode: Literal["act", "advise", "off"] = Field(default="act")
    regenerable: list[str] = Field(
        default_factory=lambda: list(DEFAULT_REGENERABLE_STORES),
        description="Worktree-relative globs of ignored stores rebuilt on demand",
    )

    @field_validator("regenerable")
    @classmethod
    def reject_scratch(cls, value: list[str]) -> list[str]:
        """A blank entry, or one covering the scratch notes, would lose agent work."""
        if any(not entry.strip("/ ") for entry in value):
            raise ValueError("regenerable: an entry must name a path, not be blank")
        covering = never_regenerable_violations(value)
        if covering:
            raise ValueError(
                f"regenerable: {covering} would cover {NEVER_REGENERABLE}, "
                "which always blocks a worktree removal"
            )
        return value


class BranchPushCheckConfig(BaseModel):
    """One entry of ``branches.push_checks``: a cheap command for pushes that touch a path.

    The git pre-push hook runs ``command`` from the checkout's root, without a shell, when a
    commit pushed to a branch touches one of ``paths``. Only a command that ran and failed
    refuses the push (:mod:`core.push_checks`).
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, description="What the refusal calls the check")
    paths: list[str] = Field(
        min_length=1, description="Path globs, in the dialect of ``exclude_paths``"
    )
    command: str = Field(description="The command and its arguments, split as a shell would")
    timeout_seconds: int = Field(
        default=60, ge=1, description="Past this the push goes ahead with a warning"
    )

    @field_validator("paths")
    @classmethod
    def _paths_are_named(cls, value: list[str]) -> list[str]:
        if any(not entry.strip() for entry in value):
            raise ValueError("push_checks: a path glob must not be blank")
        return value

    @field_validator("command")
    @classmethod
    def _command_can_be_split(cls, value: str) -> str:
        if not linear_shlex.split(value):
            raise ValueError("push_checks: a command must not be blank")
        return value


class BranchSweepConfig(BaseModel):
    """``branches.sweep``: the inventory pass's budget and the behind-default warning line."""

    model_config = ConfigDict(extra="forbid")

    budget_ms: Annotated[int, Field(ge=0)] = Field(
        default=3000, description="Wall-clock budget for the per-branch inventory steps"
    )
    behind_threshold: Annotated[int, Field(ge=1)] = Field(
        default=50, description="Commits behind the default branch that earn a warning"
    )


class BranchRescueConfig(BaseModel):
    """``branches.rescue``: the branch that only puts existing work under a ref (#821).

    A creation the daemon proves from git alone to hold unsaved work (a commit only a
    reflog or a detached HEAD holds, or tracked changes in a detached linked worktree)
    passes every creation pool. The commit case has no cap; the staged-only case counts
    toward ``staged_cap``. A rescue stands for ``max_age_hours``, and ends sooner at the
    branch's first new commit; after that the branch counts as open work.
    """

    model_config = ConfigDict(extra="forbid")

    staged_cap: Annotated[int, Field(ge=1)] = Field(
        default=3, description="Standing staged-only rescues allowed at once"
    )
    max_age_hours: Annotated[int, Field(ge=1)] = Field(
        default=24, description="How long a rescue stands before the branch counts as open work"
    )


class BranchRejectConfig(BaseModel):
    """``branches.reject``: the no-value removal route (Plan 00620, DESIGN.md section 1).

    An agreed removal goes ahead at once unless the project sets ``refuse_after``
    (GitHub #1045). With it set and ``n`` removals already in the window, an agreed
    removal is deferred (never refused) when ``n >= refuse_after``. Vote 2 is always
    one defender (Plan 00637 D5).
    ``n`` counts the removals of one remote scope (local, or one remote) and leaves out
    the backlog removals: those voted while the open branch pool was over
    ``branches.wip.cap``, which clear a backlog and are never braked. ``ledger_path`` (the human-readable record) is relative to the checkout the
    delete runs in; ``state_dir`` is relative to the MAIN checkout, so a removed
    linked worktree never takes a verdict with it, and single use and the rate
    (kept in ``state_dir``) hold across worktrees. No recovery copy is written.
    """

    model_config = ConfigDict(extra="forbid")

    verdict_lifetime_hours: Annotated[int, Field(ge=1)] = Field(
        default=24, description="How long a verdict is valid from its issue time"
    )
    window_days: Annotated[int, Field(ge=1)] = Field(
        default=7, description="Rolling window the removal rate is counted over"
    )
    refuse_after: Annotated[int, Field(ge=1)] | None = Field(
        default=None,
        description=(
            "Removals in the window after which agreed removals are deferred; "
            "null (the default) defers none"
        ),
    )
    ledger_path: str = Field(default=".claude/branch-removals.jsonl")
    state_dir: str = Field(default="untracked/branch-reject-state")

    @field_validator("ledger_path", "state_dir")
    @classmethod
    def _relative_inside_repo(cls, value: str) -> str:
        normalised = _normalise_repo_relative_path(value, "branches.reject path")
        if normalised == ".":
            raise ValueError("branches.reject paths must name a file or directory, not the root")
        return normalised


class BranchDeleteConfig(BaseModel):
    """``branches.delete``: how long ``delete-branch`` may take to judge a large batch.

    ``slice_ceiling_seconds`` is the longest one proof slice may grow to. A slice that
    records no holder check doubles the next one's time, from the hook budget
    (``Timeout.CHAIN_DEADLINE_DEFAULT``) up to this ceiling; a branch whose single holder
    check needs more than the ceiling is refused naming it. Raising it is a project
    decision: a larger value lets one ``delete-branch`` run take longer, and the run holds
    no lock between slices. A value below the hook budget is rejected at load. A slice's
    holder walk never passes the ceiling (time spent before the walk is credited to it only
    up to the ceiling); a run's total is bounded by up to two slices at the ceiling (the
    last one live) plus the slices that grew to it.
    """

    model_config = ConfigDict(extra="forbid")

    slice_ceiling_seconds: float = Field(
        default=60,
        description="Longest one delete-branch proof slice may grow to, in seconds (minimum: the hook budget)",
    )

    @field_validator("slice_ceiling_seconds")
    @classmethod
    def _not_below_the_hook_budget(cls, value: float) -> float:
        if value < Timeout.CHAIN_DEADLINE_DEFAULT:
            raise ValueError(
                f"branches.delete.slice_ceiling_seconds must be at least the hook budget "
                f"({Timeout.CHAIN_DEADLINE_DEFAULT:g} s), got {value:g}"
            )
        return value


#: A holder namespace: ``refs/``, one or more plain components, then ``/*``.
_HOLDER_NAMESPACE: Final[re.Pattern[str]] = re.compile(
    r"refs(?:/(?!\.\.?/)[A-Za-z0-9_][A-Za-z0-9._-]*)+/\*"
)


class BranchesConfig(BaseModel):
    """Branch WIP limit and hygiene policy (Plan 00558, DESIGN.md section 1).

    One top-level block read by the inventory, the guards and the CLI, so
    they cannot disagree about the default branch, the integration lines or
    what is exempt.

    Attributes:
        default: The default branch name, or ``auto`` to ask git
            (``origin/HEAD``, then local ``main``, then ``master``)
        remote: The remote whose refs count and whose deletes are judged
        integration_lines: Globs naming merge targets (e.g. ``release/*``) that are
            never counted. A line is deletable, locally and on the remote, only once
            the DEFAULT branch holds every commit; being merged into another line
            is no proof, and an unmerged line is refused
        holder_namespaces: Remote ref namespaces (``refs/<path>/*``) whose refs hold a
            branch's work: a branch whose tip one of them contains is handed over.
            Default ``refs/heads/*`` only, read through the remote-tracking refs:
            only a remote branch holds commits, never a tag or an archive ref.
            Any other namespace still loads, with a deprecation warning, and is
            mirrored by the hygiene run; every delete re-reads the holder live
        exempt: Globs naming branches never counted, judged or deleted
        bot_owned: Globs naming branches a bot owns (``dependabot/*``): in no
            pool, never cleaned, listed in their own sweep group. Separate from
            ``exempt`` so a project's own exempt list does not drop the default
        protected_names: Branch names no delete command will remove
        home: Exact names (not globs) of the branches a main checkout lives on.
            In ``feature-branch`` mode the daemon never writes the CLAUDE.md
            block while HEAD is on one of them (a stale block is reported at
            SessionStart; ``regenerate-docs`` on a work branch writes it); in
            ``single-branch`` mode it writes it there, uncommitted. Empty means
            the default branch; a configured list REPLACES that default (a
            checkout that sits on an environment or release branch declares it
            here)
        home_commit: DEPRECATED, with no effect (Plan 00660). The daemon never
            commits CLAUDE.md on any branch, so there is nothing left for this
            to switch. The key stays valid so existing configs load; setting
            it logs a deprecation notice. Remove it from your config
        unstarted_grace_hours: How long a branch sitting at the default (or an
            integration line) tip that has made no commit of its own stays OPEN work
            instead of reading as merged. Without it a branch made for a sub-agent is
            counted in the merged pool and swept before its first commit. Only a reflog
            entry that made a commit (commit, cherry-pick, revert, a merge or pull that
            says "Merge made by") counts as work; a rebase, reset, fast-forward or
            unlabelled update does not. The age is the reflog's oldest entry; with no
            reflog (or one git cannot read) it is the linked worktree's creation, else
            the loose ref file's time, else the tip commit's date. Older than this the
            branch is merged
            again.
        mode: The branch workflow. ``feature-branch`` (default) is work on named
            branches merged by pull request. ``single-branch`` is a repository
            whose commits go straight to the default branch and are pushed:
            that push needs no approval cite, and creating a named branch is
            refused (Plan 00654)
        ephemeral_ttl_hours: In ``single-branch`` mode, how long a sub-agent
            worktree branch made by the daemon may live before it must have
            landed on the default branch
        push_checks: Cheap commands the git pre-push hook runs when a pushed commit
            touches a declared path; a red one refuses the push. None by default
    """

    model_config = ConfigDict(extra="forbid")

    #: Keys accepted and ignored with a warning; the config surface records them.
    OBSOLETE_KEYS: ClassVar[tuple[str, ...]] = (_REMOVED_EVACUATION_QUIET_KEY,)

    mode: Literal["feature-branch", "single-branch"] = Field(default=BRANCH_MODE_FEATURE)
    ephemeral_ttl_hours: int = Field(default=24, ge=1)
    default: str = Field(default=BRANCH_DEFAULT_AUTO, min_length=1)
    unstarted_grace_hours: int = Field(default=24, ge=1)
    home: list[str] = Field(default_factory=list)
    home_commit: bool = True
    remote: str = Field(default="origin", min_length=1)
    integration_lines: list[str] = Field(default_factory=list)
    #: Remote ref namespaces whose refs HOLD a branch's work (Plan 00656 R1).
    holder_namespaces: list[str] = Field(default_factory=lambda: ["refs/heads/*"])
    exempt: list[str] = Field(default_factory=list)
    bot_owned: list[str] = Field(default_factory=lambda: ["dependabot/*"])
    protected_names: list[str] = Field(
        default_factory=lambda: ["main", "master", "develop", "trunk"]
    )
    wip: BranchWipConfig = Field(default_factory=BranchWipConfig)
    parked: BranchParkedConfig = Field(default_factory=BranchParkedConfig)
    park: BranchParkConfig = Field(default_factory=BranchParkConfig)
    merged: BranchMergedConfig = Field(default_factory=BranchMergedConfig)
    duplicates: BranchDuplicatesConfig = Field(default_factory=BranchDuplicatesConfig)
    dormancy: BranchDormancyConfig = Field(default_factory=BranchDormancyConfig)
    stop_guard: BranchStopGuardConfig = Field(default_factory=BranchStopGuardConfig)
    force_removal: BranchForceRemovalConfig = Field(default_factory=BranchForceRemovalConfig)
    evacuation: BranchEvacuationConfig = Field(default_factory=BranchEvacuationConfig)
    cleanup_after_merge: BranchCleanupAfterMergeConfig = Field(
        default_factory=BranchCleanupAfterMergeConfig
    )
    sweep: BranchSweepConfig = Field(default_factory=BranchSweepConfig)
    reject: BranchRejectConfig = Field(default_factory=BranchRejectConfig)
    rescue: BranchRescueConfig = Field(default_factory=BranchRescueConfig)
    delete: BranchDeleteConfig = Field(default_factory=BranchDeleteConfig)
    push_checks: list[BranchPushCheckConfig] = Field(default_factory=list)

    #: The retired ``branch_sweep`` option ``max_open_branches``, set by ``Config``.
    _legacy_wip_cap: int | None = PrivateAttr(default=None)
    #: Set on a copy whose ``remote`` one command run was told to judge (``--on-remote``).
    _on_remote: bool = PrivateAttr(default=False)

    @model_validator(mode="before")
    @classmethod
    def _ignore_removed_evacuation_quiet_minutes(cls, data: object) -> object:
        """Accept the removed ``evacuation_quiet_minutes`` key, ignore it and warn once.

        A config written before the option was removed must still load: failing
        here would take every guard down. Any other unknown key is still refused.
        """
        if not isinstance(data, dict) or _REMOVED_EVACUATION_QUIET_KEY not in data:
            return data
        logger.warning(
            "branches.%s was removed and is ignored; delete it from your hooks-daemon.yaml",
            _REMOVED_EVACUATION_QUIET_KEY,
        )
        return {k: v for k, v in data.items() if k != _REMOVED_EVACUATION_QUIET_KEY}

    @field_validator("holder_namespaces")
    @classmethod
    def _holder_namespaces_are_ref_globs(cls, value: list[str]) -> list[str]:
        """Each entry is ``refs/<path>/*``: a plain path of ref components, then ``/*``."""
        for entry in value:
            if not _HOLDER_NAMESPACE.fullmatch(entry):
                raise ValueError(
                    f"holder_namespaces entry {entry!r} must be refs/<path>/* "
                    "(letters, digits, '.', '_', '-' and '/' in the path, no '..')"
                )
        for entry in value:
            if entry != "refs/heads/*":
                logger.warning(
                    "branches.holder_namespaces entry %r is deprecated: only a remote "
                    "branch (refs/heads/*) holds a branch's work; an archive or other "
                    "ref is a backup route. Remove it from your hooks-daemon.yaml",
                    entry,
                )
        return value

    @field_validator("default", "remote")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        """A blank name is no branch and no remote."""
        if not value.strip():
            raise ValueError("must name a branch or remote, not whitespace")
        return value

    @field_validator("home")
    @classmethod
    def reject_home_globs(cls, value: list[str]) -> list[str]:
        """``home`` names branches exactly; a glob or a blank/padded name matches none of them."""
        blank = [name for name in value if not name or name != name.strip()]
        if blank:
            raise ValueError(
                f"home: {blank} are empty or padded with whitespace, but branches.home takes "
                "exact branch names"
            )
        globbed = [name for name in value if any(char in name for char in "*?[")]
        if globbed:
            raise ValueError(
                f"home: {globbed} contain glob characters, but branches.home takes exact "
                "branch names (unlike integration_lines, exempt and bot_owned, which take globs)"
            )
        return value

    @model_validator(mode="after")
    def warn_home_commit_deprecated(self) -> "BranchesConfig":
        """``home_commit`` has no effect; setting it explicitly earns a deprecation notice."""
        global _HOME_COMMIT_WARNED
        if "home_commit" in self.model_fields_set and not _HOME_COMMIT_WARNED:
            _HOME_COMMIT_WARNED = True
            logger.warning(
                "branches.home_commit is deprecated and has no effect: the daemon never commits "
                "CLAUDE.md (Plan 00660). Remove it from .claude/hooks-daemon.yaml."
            )
        return self

    def for_remote(self, remote: str, *, own_default: str | None) -> "BranchesConfig":
        """A copy that judges ``remote`` for one run, against that remote's own default.

        ``default`` names the configured remote's branch, so the copy reads the other
        remote's; the project's own default stays protected.
        """
        keep = [own_default] if own_default and own_default not in self.protected_names else []
        copy = self.model_copy(
            update={
                "remote": remote,
                "default": BRANCH_DEFAULT_AUTO,
                "protected_names": [*self.protected_names, *keep],
            }
        )
        copy._on_remote = True
        return copy

    @property
    def on_remote_args(self) -> tuple[str, ...]:
        """The words a printed command needs to judge the same remote as this run."""
        return ("--on-remote", shlex.quote(self.remote)) if self._on_remote else ()

    @property
    def single_branch(self) -> bool:
        """True when the repository commits and pushes straight to its default branch."""
        return self.mode == BRANCH_MODE_SINGLE

    def explicit_wip_cap(self) -> int | None:
        """``wip.cap`` when the config sets it, else None (unset falls back elsewhere)."""
        return self.wip.cap if "cap" in self.wip.model_fields_set else None

    def effective_wip_cap(self) -> int:
        """The WIP cap in force: ``wip.cap`` if set, else the retired option, else the default.

        The single rule behind both the report (``branch-sweep``, SessionStart)
        and the creation guard, so they cannot disagree about the cap.
        """
        explicit = self.explicit_wip_cap()
        if explicit is not None:
            return explicit
        if self._legacy_wip_cap is not None:
            return self._legacy_wip_cap
        return self.wip.cap

    def _pool_section(self, pool: str) -> BranchPoolConfig | None:
        """The ``parked``/``merged`` section for ``pool`` (``core.branch_inventory.Pool``)."""
        if pool == "parked":
            return self.parked
        if pool == "merged":
            return self.merged
        if pool == "open":
            return None
        raise ValueError(f"unknown branch pool: {pool!r}")

    def effective_pool_cap(self, pool: str) -> int:
        """The cap of ``pool``: its own ``cap`` when set, else the effective WIP cap."""
        section = self._pool_section(pool)
        if section is None or section.cap is None:
            return self.effective_wip_cap()
        return section.cap

    def effective_pool_max_age(self, pool: str) -> int:
        """Days after which a ``pool`` member is stale: its own key, else dormancy block_days."""
        section = self._pool_section(pool)
        if section is None or section.max_age_days is None:
            return self.dormancy.effective_days[2]
        return section.max_age_days

    def adopt_legacy_wip_cap(self, value: object) -> None:
        """Remember the retired ``max_open_branches`` while ``wip.cap`` is unset.

        Anything other than a positive integer is ignored, as the report ignores it.
        """
        if isinstance(value, int) and not isinstance(value, bool) and value >= 1:
            self._legacy_wip_cap = value

    def explicit_behind_threshold(self) -> int | None:
        """``sweep.behind_threshold`` when the config sets it, else None."""
        if "behind_threshold" in self.sweep.model_fields_set:
            return self.sweep.behind_threshold
        return None


_OBSOLETE_AUTO_APPLY_KEY: Final = "auto_apply"
_OBSOLETE_AUTO_APPLY_TEXT: Final = (
    "scratch.sweep.auto_apply is gone and ignored: scratch is now removed by its declared "
    "time limit, and an entry outside the time-limit folders is moved into the 24-hour one; "
    "delete the key from your hooks-daemon.yaml"
)
#: The obsolete keys already warned about in this daemon process: one warning per start.
_OBSOLETE_KEYS_WARNED: set[str] = set()


#: ``scratch.sweep`` keys no reader survives for: accepted, dropped, warned about once.
_OBSOLETE_SWEEP_KEYS: Final[tuple[str, ...]] = ("max_listed",)

#: ``scratch`` keys of the removed archive, hold, keep, filing and caps machinery.
_OBSOLETE_SCRATCH_KEYS: Final[tuple[str, ...]] = (
    "max_ttl_hours",
    "max_lifetime_hours",
    "min_age_minutes",
    "hold_max_ids",
    "hold_max_bytes",
    "hold_pass_max_bytes",
    "background_record_max_age_hours",
    "finished_quiet_seconds",
    "archive",
    "keep",
    "filing",
    "caps",
)


def _drop_obsolete_keys(data: object, section: str, keys: tuple[str, ...]) -> object:
    """Drop the obsolete ``keys`` of ``section`` from ``data``, warning once per daemon start.

    A config that still carries a removed key must load: failing here would take every guard
    down. Any other unknown key is still refused by ``extra="forbid"``.
    """
    if not isinstance(data, dict):
        return data
    present = [key for key in keys if key in data]
    for key in present:
        dotted = f"{section}.{key}"
        if dotted in _OBSOLETE_KEYS_WARNED:
            continue
        _OBSOLETE_KEYS_WARNED.add(dotted)
        logger.warning(
            "%s is obsolete and ignored: the scratch machinery it tuned is removed; "
            "delete the key from your hooks-daemon.yaml",
            dotted,
        )
    return {k: v for k, v in data.items() if k not in present}


class ScratchSweepConfig(BaseModel):
    """``scratch.sweep``: how the unowned-entry guard treats an entry nobody declared."""

    model_config = ConfigDict(extra="forbid")

    #: Keys accepted and ignored with a warning; the config surface records them.
    OBSOLETE_KEYS: ClassVar[tuple[str, ...]] = (_OBSOLETE_AUTO_APPLY_KEY, *_OBSOLETE_SWEEP_KEYS)

    unowned_entry: Literal["advise", "block", "off"] = Field(default="block")

    @model_validator(mode="before")
    @classmethod
    def _ignore_obsolete_auto_apply(cls, data: object) -> object:
        """Accept the obsolete ``auto_apply`` and ``max_listed`` keys, dropping each with one warning.

        The TTL sweep removes only what is past the limit its author declared, so there is
        nothing left to switch off (DESIGN-scratch-ttl.md 8.09).
        """
        if isinstance(data, dict) and _OBSOLETE_AUTO_APPLY_KEY in data:
            if _OBSOLETE_AUTO_APPLY_KEY not in _OBSOLETE_KEYS_WARNED:
                _OBSOLETE_KEYS_WARNED.add(_OBSOLETE_AUTO_APPLY_KEY)
                logger.warning(_OBSOLETE_AUTO_APPLY_TEXT)
            data = {k: v for k, v in data.items() if k != _OBSOLETE_AUTO_APPLY_KEY}
        return _drop_obsolete_keys(data, "scratch.sweep", _OBSOLETE_SWEEP_KEYS)


#: ``scratch.untracked_ttl`` value meaning "never cleared" (Plan 00627 DESIGN.md section 4.1).
UNTRACKED_TTL_NEVER: Final[str] = "*"

#: The built-in per-directory TTLs; a config map is merged over these.
UNTRACKED_TTL_DEFAULTS: Final[dict[str, str]] = {"repos": UNTRACKED_TTL_NEVER, "scratch": "24h"}

_TTL_PATTERN: Final[re.Pattern[str]] = re.compile(r"([1-9][0-9]*)([hd])")
_HOURS_PER_UNIT: Final[dict[str, int]] = {"h": 1, "d": 24}


def untracked_ttl_hours(value: str) -> int | None:
    """Hours for a valid TTL value, None for ``"*"``; raises ValueError for anything else."""
    if value == UNTRACKED_TTL_NEVER:
        return None
    match = _TTL_PATTERN.fullmatch(value)
    if match is None:
        raise ValueError(f'{value!r} is not <N>h, <N>d or "*"')
    return int(match.group(1)) * _HOURS_PER_UNIT[match.group(2)]


def _is_ttl(value: object) -> bool:
    return isinstance(value, str) and (
        value == UNTRACKED_TTL_NEVER or _TTL_PATTERN.fullmatch(value) is not None
    )


def _malformed(value: object) -> str:
    """``value`` as text that can never parse as a TTL, so reading it raises later."""
    text = value if isinstance(value, str) else repr(value)
    return repr(text) if _is_ttl(text) else text


def _is_directory_name(key: object) -> bool:
    return isinstance(key, str) and key not in ("", ".", "..") and "/" not in key


class ScratchConfig(BaseModel):
    """``scratch``: the TTL, sweep, archive and caps of agent scratch (Plan 00627).

    The full design is Plan 00627 DESIGN.md section 10. A malformed TTL never
    stops the config loading, and is never replaced by a default or by ``"*"``:
    it is kept, logged, and :meth:`ttl_hours_for` raises for every directory it
    governs, so the sweep refuses that root naming the bad value (section 4.1).
    """

    model_config = ConfigDict(extra="forbid")

    #: Keys accepted and ignored with a warning; the config surface records them.
    OBSOLETE_KEYS: ClassVar[tuple[str, ...]] = _OBSOLETE_SCRATCH_KEYS

    untracked_ttl: dict[str, str] = Field(
        default_factory=lambda: dict(UNTRACKED_TTL_DEFAULTS),
        description='TTL per directory directly under untracked/: <N>h, <N>d or "*" (never)',
    )
    untracked_default_ttl: str = Field(
        default=UNTRACKED_TTL_NEVER,
        description="TTL of an untracked/ directory the map does not name",
    )
    sweep: ScratchSweepConfig = Field(default_factory=ScratchSweepConfig)

    @field_validator("untracked_default_ttl", mode="before")
    @classmethod
    def _keep_malformed_default(cls, value: object) -> str:
        if _is_ttl(value):
            return str(value)
        logger.warning(
            'scratch.untracked_default_ttl: %r is not <N>h, <N>d or "*";'
            " every directory it governs is refused by the sweep",
            value,
        )
        return _malformed(value)

    @model_validator(mode="before")
    @classmethod
    def _ignore_obsolete_keys(cls, data: object) -> object:
        """Accept the keys of the removed scratch machinery, dropping each with one warning."""
        return _drop_obsolete_keys(data, "scratch", _OBSOLETE_SCRATCH_KEYS)

    @model_validator(mode="before")
    @classmethod
    def _merge_untracked_ttl(cls, data: object) -> object:
        """Merge the map over the built-ins; a bad value is kept (and logged) so it refuses."""
        if not isinstance(data, dict) or "untracked_ttl" not in data:
            return data
        raw = data["untracked_ttl"]
        merged = dict(UNTRACKED_TTL_DEFAULTS)
        if not isinstance(raw, dict):
            logger.warning("scratch.untracked_ttl: not a mapping; every sweep is refused")
            marker = _malformed(f"scratch.untracked_ttl is not a mapping: {raw!r}")
            return {
                **data,
                "untracked_ttl": dict.fromkeys(merged, marker),
                "untracked_default_ttl": marker,
            }
        for key, value in raw.items():
            if not _is_directory_name(key):
                logger.warning(
                    "scratch.untracked_ttl: key %r is not one directory name; dropped", key
                )
                continue
            if _is_ttl(value):
                merged[key] = value
                continue
            logger.warning(
                'scratch.untracked_ttl: %s: %r is not <N>h, <N>d or "*"; its sweep is refused',
                key,
                value,
            )
            merged[key] = _malformed(value)
        return {**data, "untracked_ttl": merged}

    def ttl_hours_for(self, directory: str) -> int | None:
        """The TTL in hours of ``untracked/<directory>``, or None when it is never cleared.

        Raises ValueError, naming the config key and the value, when that TTL is malformed.
        """
        if directory in self.untracked_ttl:
            source, value = f"scratch.untracked_ttl.{directory}", self.untracked_ttl[directory]
        else:
            source, value = "scratch.untracked_default_ttl", self.untracked_default_ttl
        try:
            return untracked_ttl_hours(value)
        except ValueError as exc:
            raise ValueError(f"{source}: {exc}; fix it in .claude/hooks-daemon.yaml") from exc


class CcyConfig(BaseModel):
    """Configuration for the ccy (claude-yolo) container workflow (Plan 00147).

    A single tri-state flag governing whether the daemon deploys AND arms the
    standalone PTY supervisor (``claude-supervise.py``) into a project's
    ``.claude/ccy/`` directory on install/upgrade. "Arm" means writing the
    ``CCY_CLAUDE_WRAPPER`` export into ``.claude/ccy/ccy.env`` that the ccy
    launcher sources — without it the deployed script is inert (Plan 00148).

    Attributes:
        deploy_supervisor: Tri-state deploy+arm gate.

            - ``True``  — deploy/refresh AND arm the supervisor when a
              ``.claude/ccy/`` directory exists in the target project.
            - ``False`` — never deploy or arm (explicit opt-out).
            - ``None``  — (key absent) deploy AND arm anyway when ``.claude/ccy/``
              exists, AND recommend setting the flag ``True`` via the
              config-changes advisory. Deliberately ``bool | None`` so an absent
              key is distinguishable from an explicit ``False``.

            Arming is idempotent and respects the user: an existing
            ``CCY_CLAUDE_WRAPPER`` in ``ccy.env`` (set OR commented out) is left
            untouched.
    """

    model_config = ConfigDict(extra="forbid")

    deploy_supervisor: bool | None = Field(
        default=None,
        description=(
            "Tri-state: True = deploy/refresh AND arm the ccy PTY supervisor in "
            ".claude/ccy/ on install/upgrade; False = never deploy/arm; "
            "absent (None) = deploy + arm + recommend enabling."
        ),
    )


class NeverWantToolConfig(BaseModel):
    """One project-declared never-want tool (Plan 00293).

    Attributes:
        tool: The tool name as Claude Code knows it (e.g. ``Artifact``).
        reason: Why the project never wants it — surfaced verbatim in the
            tool-report and any advisory, so write it for a human reader.
    """

    model_config = ConfigDict(extra="forbid")

    tool: str = Field(min_length=1, description="Tool name as Claude Code knows it")
    reason: str = Field(default="", description="Why the project never wants this tool")


class ToolPolicyConfig(BaseModel):
    """Project tool policy for the tools-vs-tokens report (Plan 00293).

    Ships empty: the daemon must never assert a never-want the project did
    not declare. Declaring one only changes what the REPORT recommends (and,
    where a handler offers its own enforcement option, what an advisory may
    point at) — nothing is ever disabled automatically from here.

    Attributes:
        never_want: Tools this project has decided it never wants.
        low_use_max_calls: Highest total observed call count the report still
            classes as ``low-use`` (above it a tool is ``keep``).
    """

    model_config = ConfigDict(extra="forbid")

    never_want: list[NeverWantToolConfig] = Field(
        default_factory=list, description="Project-declared never-want tools"
    )
    low_use_max_calls: int = Field(
        default=2, ge=0, description="Highest total call count still classed as low-use"
    )

    def never_want_map(self) -> dict[str, str]:
        """The declarations as ``{tool: reason}`` for report building."""
        return {entry.tool: entry.reason for entry in self.never_want}


class PersistentCronConfig(BaseModel):
    """One cron a project wants re-established in every session (Plan 00384).

    Attributes:
        id: Stable identifier, used to recognise the job in ``CronList``.
        schedule: Standard 5-field cron expression, local time.
        prompt: The text enqueued when the job fires.
        enabled: Whether this individual job is asserted.
        description: Human-facing note about what the job is for.
        runs_while_awaiting_human: Whether this job's ticks are still delivered
            while the session has declared ``[awaiting-human]``. Default false:
            a declared job stands down with the marker.
        hosts: Exact hostnames or fnmatch globs (``*``, ``?``, ``[...]``). A
            job with ``hosts`` is declared ONLY where the effective hostname
            matches one; None (the default) declares it everywhere. See
            ``utils.cron_hosts`` for how the hostname is resolved.
    """

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, description="Stable identifier for this declared job")
    schedule: str = Field(description="Standard 5-field cron expression, local time")
    prompt: str = Field(min_length=1, description="Prompt enqueued when the job fires")
    enabled: bool = Field(default=True, description="Whether this job is asserted")
    description: str = Field(default="", description="What this job is for")
    runs_while_awaiting_human: bool = Field(
        default=False,
        description=(
            "Deliver this job's ticks even while the session is blocked only on human "
            "input (its work is independent of the pending question)"
        ),
    )
    hosts: list[str] | None = Field(
        default=None,
        description=(
            "Hostnames or globs this job is declared on; omit to declare it everywhere. "
            "Matched against HOOKS_DAEMON_HOSTNAME, then CCY_HOST_HOSTNAME, then the "
            "system hostname"
        ),
    )

    @field_validator("hosts")
    @classmethod
    def require_usable_hosts(cls, value: list[str] | None) -> list[str] | None:
        """Reject a ``hosts`` list that names nothing a hostname could match.

        An empty list declares a job that runs nowhere: almost certainly a
        mistake, and silently inert is the most expensive way to find out. A
        blank entry is the same mistake one level down.
        """
        if value is None:
            return None
        if not value:
            raise ValueError(
                "hosts must not be empty: a job that runs nowhere is almost certainly a "
                "mistake. Omit `hosts` to declare the job on every host"
            )
        stripped = [entry.strip() for entry in value]
        if any(not entry for entry in stripped):
            raise ValueError("hosts entries must be non-empty hostnames or globs")
        return stripped

    def declared_on(self, hostname: str) -> bool:
        """Whether this job is declared for ``hostname``: global, or a matching ``hosts``."""
        return self.hosts is None or hostname_matches(self.hosts, hostname)

    @field_validator("id", "prompt")
    @classmethod
    def reject_blank(cls, value: str) -> str:
        """A whitespace-only id or prompt passes ``min_length`` but is useless.

        An empty prompt is not harmless: it would fire on schedule and cost a
        full model turn to read and answer with nothing, which is exactly the
        waste the failsafe cron's own back-off exists to avoid.
        """
        if not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("schedule")
    @classmethod
    def require_five_fields(cls, value: str) -> str:
        """Reject a malformed schedule at config load.

        The alternative is a job that silently never fires, discovered only by
        noticing work that did not happen — the most expensive way to learn it.
        """
        if len(value.split()) != 5:
            raise ValueError(
                f"schedule must be a 5-field cron expression (got {value!r}); "
                "e.g. '23 * * * *' for hourly at 23 past"
            )
        return value


class PersistentCronsConfig(BaseModel):
    """Crons this project wants asserted at every session start (Plan 00384).

    Claude Code's ``CronCreate`` cannot persist a job: ``durable`` has no
    effect, jobs live in session memory only, and recurring jobs auto-expire
    after 7 days. A job that must always exist therefore has to be declared
    somewhere durable and re-created each session — that declaration is this.

    Ships inert, in BOTH directions: the section is off by default, and a
    project that declares nothing has nothing asserted.

    Attributes:
        enabled: Master switch for the whole mechanism.
        initial_thread_only: Whether only the INITIAL thread of a Claude Code
            session must hold the declared jobs (Plan 00470 Task 6.4). Threads
            opened later in the same session are told they hold none and are not
            asked for them. False makes every thread hold them, as before.
        jobs: The declared jobs.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=False, description="Master switch for cron assertion")
    initial_thread_only: bool = Field(
        default=True,
        strict=True,
        description="Only the initial thread of a session holds the declared crons",
    )
    jobs: list[PersistentCronConfig] = Field(
        default_factory=list, description="Declared crons to assert each session"
    )

    @model_validator(mode="after")
    def reject_duplicate_ids(self) -> Self:
        """Two jobs sharing an id cannot both be asserted — a reader checking
        ``CronList`` could not tell which of them was already present."""
        seen: set[str] = set()
        for job in self.jobs:
            if job.id in seen:
                raise ValueError(f"duplicate persistent cron id: {job.id!r}")
            seen.add(job.id)
        return self

    def active_jobs(self, hostname: str | None = None) -> list[PersistentCronConfig]:
        """The jobs to assert on ``hostname``: none while the section switch is off.

        The section switch deliberately overrides each job's own flag, so
        turning the mechanism off is one reliable action rather than an audit
        of every declaration. A job carrying ``hosts`` is left out wherever
        ``hostname`` matches none of them (Plan 00470 Task 6.1).

        Args:
            hostname: The effective hostname. A caller holding a hook payload
                passes ``effective_hostname(hook_input)`` so the session's own
                value is used; None resolves it from this process's environment.
        """
        if not self.enabled:
            return []
        here = hostname if hostname is not None else effective_hostname()
        return [job for job in self.jobs if job.enabled and job.declared_on(here)]

    def runs_while_awaiting_human(self, job_id: str, hostname: str | None = None) -> bool:
        """Whether the active job ``job_id`` opted out of the awaiting-human stand-down.

        False for an unknown, disabled or undeclared job (including one declared
        only for other hosts), so anything the declaration does not positively
        vouch for stays suppressed.
        """
        return any(
            job.runs_while_awaiting_human for job in self.active_jobs(hostname) if job.id == job_id
        )


#: The environments ``autonomy.environments`` may name. ``host`` is the bare host
#: (a desktop session: ``detect_container_runtime()`` returned None); the rest are
#: that function's own labels.
AutonomyEnvironment = Literal["host", "docker", "podman", "lxc", "generic"]

#: Every environment, which is what a project that declares nothing gets.
ALL_AUTONOMY_ENVIRONMENTS: Final[tuple[AutonomyEnvironment, ...]] = (
    "host",
    "docker",
    "podman",
    "lxc",
    "generic",
)


class AutonomyConfig(BaseModel):
    """Where the work-DRIVING machinery may run (Plan 00498).

    Crons, the failsafe-recovery advice, goal injection, goal-ledger stop
    challenges and the awaiting-human stand-in all push a session towards work
    nobody asked it for in this conversation. A project that does not want that
    in some environment (a desktop session, say) lists the environments where it
    IS wanted. Guards are never gated by this.

    Attributes:
        environments: Environments where autonomy runs. Default: all of them,
            so a project with no ``autonomy:`` block behaves as before.
        hosts: Role aliases or fnmatch globs (matched like ``persistent_crons``
            ``hosts:``) that may run autonomy in ANY environment.
    """

    model_config = ConfigDict(extra="forbid")

    environments: list[AutonomyEnvironment] = Field(
        default_factory=lambda: list(ALL_AUTONOMY_ENVIRONMENTS),
        description="Environments where autonomy runs: host, docker, podman, lxc, generic",
    )
    hosts: list[str] = Field(
        default_factory=list,
        description="Role aliases or globs that may run autonomy in any environment",
    )

    @field_validator("hosts")
    @classmethod
    def require_usable_hosts(cls, value: list[str]) -> list[str]:
        """A blank entry names no hostname; refuse it rather than match nothing silently."""
        stripped = [entry.strip() for entry in value]
        if any(not entry for entry in stripped):
            raise ValueError("autonomy.hosts entries must be non-empty hostnames or globs")
        return stripped

    def allows(self, environment: str, hostname: str) -> bool:
        """Whether autonomy runs in ``environment`` for a session named ``hostname``.

        Args:
            environment: ``host`` or a container runtime label.
            hostname: The session's effective hostname (role alias included).
        """
        return environment in self.environments or hostname_matches(self.hosts, hostname)


class UsageCeilingConfig(BaseModel):
    """Subscription-usage ceiling for one host (Plan 00479).

    A session on the host stops taking on new work once a window's used
    percentage reaches that window's limit.

    Attributes:
        max_used_percent: Limit applied to BOTH windows unless overridden.
        five_hour: Overrides ``max_used_percent`` for the 5-hour window.
        seven_day: Overrides ``max_used_percent`` for the 7-day window.
    """

    model_config = ConfigDict(extra="forbid")

    max_used_percent: float | None = Field(
        default=None, description="Used-percent limit for both windows"
    )
    five_hour: float | None = Field(
        default=None, description="Used-percent limit for the 5-hour window (overrides max)"
    )
    seven_day: float | None = Field(
        default=None, description="Used-percent limit for the 7-day window (overrides max)"
    )

    @field_validator("max_used_percent", "five_hour", "seven_day", mode="before")
    @classmethod
    def require_percent_in_range(cls, value: Any, info: ValidationInfo) -> Any:
        """Accept only a real number with ``0 < value <= 100``.

        Checked before coercion so a bool or a numeric string cannot slip in as a
        limit, and so the message names the field and the allowed range.
        """
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError(
                f"{info.field_name} must be a number greater than 0 and at most 100 "
                f"(got {value!r})"
            )
        if not 0 < value <= 100:
            raise ValueError(
                f"{info.field_name} must be greater than 0 and at most 100 (got {value!r})"
            )
        return value

    @model_validator(mode="after")
    def require_a_limit(self) -> Self:
        """A ceiling that names no limit is inert: almost certainly a mistake."""
        if self.max_used_percent is None and self.five_hour is None and self.seven_day is None:
            raise ValueError(
                "usage_ceiling needs at least one of max_used_percent, five_hour, seven_day"
            )
        return self

    @property
    def effective_five_hour(self) -> float | None:
        """The 5-hour limit: its override, else ``max_used_percent``."""
        return self.five_hour if self.five_hour is not None else self.max_used_percent

    @property
    def effective_seven_day(self) -> float | None:
        """The 7-day limit: its override, else ``max_used_percent``."""
        return self.seven_day if self.seven_day is not None else self.max_used_percent


#: Lowest and highest accepted pre-limit compaction threshold (exclusive of 0 and 100).
USAGE_COMPACTION_MIN_PERCENT: Final[int] = 1
USAGE_COMPACTION_MAX_PERCENT: Final[int] = 99
USAGE_COMPACTION_DEFAULT_FIVE_HOUR_PERCENT: Final[int] = 97
USAGE_COMPACTION_DEFAULT_SEVEN_DAY_PERCENT: Final[int] = 97
USAGE_COMPACTION_DEFAULT_MIN_CONTEXT_TOKENS: Final[int] = 100_000
#: Compact when a window is projected to reach its limit within this many minutes (0 disables).
USAGE_COMPACTION_DEFAULT_PROJECTED_MINUTES: Final[int] = 20
#: The projection only counts once a window is at or above this percentage.
USAGE_COMPACTION_DEFAULT_PROJECTION_FLOOR_PERCENT: Final[int] = 80


#: A real number in range; strict, so a bool or a numeric string is refused.
_CompactionPercent = Annotated[
    float, Field(strict=True, ge=USAGE_COMPACTION_MIN_PERCENT, le=USAGE_COMPACTION_MAX_PERCENT)
]


class UsageCompactionConfig(BaseModel):
    """Compact a large session before the account's usage limit (Plan 00479 Phase 9).

    A compaction is a model call, so it must run while head-room remains: once a
    window reaches its limit a session with a large context stays down and costs a
    full uncached re-read to resume. This block is top-level, not per host, because
    it applies to every session on the account whatever host ceiling it has.

    Both windows default to 97%: the owner judged 90% far too soon, since 10% of a
    large allowance is a lot of usage (Plan 00479 Phase 9 owner override). A fast
    climb can still outrun a fixed percentage, so a second trigger projects the
    window's recent rise: a window at or above ``projection_floor_percent`` that is
    on course to reach 100% within ``projected_minutes`` is due too. Whichever
    trigger fires first wins.

    Attributes:
        enabled: Switch for the whole feature; on by default.
        threshold_percent: When set, the threshold for BOTH windows that have no
            override of their own. Unset by default, so each window uses its own default.
        five_hour: Threshold for the 5-hour window; unset means ``threshold_percent``,
            else 97.
        seven_day: Threshold for the 7-day window; unset means ``threshold_percent``,
            else 97.
        min_context_tokens: Contexts smaller than this are not worth compacting.
        projected_minutes: Due when a window is projected to hit its limit within
            this many minutes; 0 disables the projection.
        projection_floor_percent: The projection only counts at or above this
            percentage, so a short early burst cannot compact a session. At or
            above a window's threshold the projection can never fire for that
            window (not validated).
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Compact before the account limit")
    threshold_percent: _CompactionPercent | None = Field(
        default=None,
        description="Threshold for both windows without an override (1 to 99); "
        "unset: each window's own default",
    )
    five_hour: _CompactionPercent | None = Field(
        default=None, description="Threshold for the 5-hour window (default 97)"
    )
    seven_day: _CompactionPercent | None = Field(
        default=None, description="Threshold for the 7-day window (default 97)"
    )
    min_context_tokens: int = Field(
        default=USAGE_COMPACTION_DEFAULT_MIN_CONTEXT_TOKENS,
        ge=0,
        description="Smallest context, in tokens, worth compacting",
    )
    projected_minutes: int = Field(
        default=USAGE_COMPACTION_DEFAULT_PROJECTED_MINUTES,
        ge=0,
        description="Compact when a window is projected to hit its limit within this many "
        "minutes (0 disables the projection)",
    )
    projection_floor_percent: _CompactionPercent = Field(
        default=USAGE_COMPACTION_DEFAULT_PROJECTION_FLOOR_PERCENT,
        description="The projection only counts once a window is at or above this (1 to 99); "
        "at or above a window's threshold it can never fire for that window",
    )

    @property
    def effective_five_hour(self) -> float:
        """The 5-hour threshold: its override, else ``threshold_percent``, else 97."""
        return _first_set(
            self.five_hour, self.threshold_percent, USAGE_COMPACTION_DEFAULT_FIVE_HOUR_PERCENT
        )

    @property
    def effective_seven_day(self) -> float:
        """The 7-day threshold: its override, else ``threshold_percent``, else 97."""
        return _first_set(
            self.seven_day, self.threshold_percent, USAGE_COMPACTION_DEFAULT_SEVEN_DAY_PERCENT
        )


def _first_set(override: float | None, shared: float | None, default: float) -> float:
    """The override if set, else the shared value if set, else the default."""
    if override is not None:
        return override
    return default if shared is None else shared


#: Default spawn cutoff for both windows: the owner's 97% (Plan 00479 Task 7.1, #104).
USAGE_SPAWN_CUTOFF_DEFAULT_PERCENT: Final[int] = 97


class UsageSpawnCutoffConfig(BaseModel):
    """Stop new parallel work near the account's usage limit (Plan 00479 Task 7.1).

    Once either window reaches its threshold, a main-thread ``Agent``/``Task``,
    ``Workflow`` or background ``Bash`` call is denied and the main thread is told to
    wind up; running sub-agents and single-threaded work carry on. On by default for
    every host (owner decision, 2026-12-04). The top-level block applies everywhere;
    a ``hosts:`` entry may carry its own block, which replaces it for matching hosts.

    Attributes:
        enabled: Switch for the cutoff; on by default.
        threshold_percent: When set, the threshold for BOTH windows that have no
            override of their own.
        five_hour: Threshold for the 5-hour window; unset means ``threshold_percent``,
            else 97.
        seven_day: Threshold for the 7-day window; unset means ``threshold_percent``,
            else 97.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Deny new spawns near the usage limit")
    threshold_percent: _CompactionPercent | None = Field(
        default=None,
        description="Threshold for both windows without an override (1 to 99); "
        "unset: each window's own default",
    )
    five_hour: _CompactionPercent | None = Field(
        default=None, description="Threshold for the 5-hour window (default 97)"
    )
    seven_day: _CompactionPercent | None = Field(
        default=None, description="Threshold for the 7-day window (default 97)"
    )

    @property
    def effective_five_hour(self) -> float:
        """The 5-hour threshold: its override, else ``threshold_percent``, else 97."""
        return _first_set(
            self.five_hour, self.threshold_percent, USAGE_SPAWN_CUTOFF_DEFAULT_PERCENT
        )

    @property
    def effective_seven_day(self) -> float:
        """The 7-day threshold: its override, else ``threshold_percent``, else 97."""
        return _first_set(
            self.seven_day, self.threshold_percent, USAGE_SPAWN_CUTOFF_DEFAULT_PERCENT
        )


#: Default backstop for both windows: the owner's 95% (Plan 00479 Task 6.2).
USAGE_BACKSTOP_DEFAULT_PERCENT: Final[int] = 95


class UsageBackstopConfig(BaseModel):
    """The usage level at which the owner's override stops suppressing the pause (Plan 00479 Task 6.2).

    ``usage-pause clear`` suppresses the pause for a session, but never past this
    backstop: once either window reaches it the session is paused whatever the
    override says (owner decision, 2026-12-04). It applies on every host, whether or not
    the host has a ``usage_ceiling``, and only while an override is in force: with no
    override the host's own ceiling decides, as before. A compaction command still passes
    a held session.

    Attributes:
        enabled: Switch for the backstop; on by default.
        threshold_percent: When set, the threshold for BOTH windows that have no
            override of their own.
        five_hour: Threshold for the 5-hour window; unset means ``threshold_percent``,
            else 95.
        seven_day: Threshold for the 7-day window; unset means ``threshold_percent``,
            else 95.
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(
        default=True, description="Pause through the owner's override near the limit"
    )
    threshold_percent: _CompactionPercent | None = Field(
        default=None,
        description="Threshold for both windows without an override (1 to 99); "
        "unset: each window's own default",
    )
    five_hour: _CompactionPercent | None = Field(
        default=None, description="Threshold for the 5-hour window (default 95)"
    )
    seven_day: _CompactionPercent | None = Field(
        default=None, description="Threshold for the 7-day window (default 95)"
    )

    @property
    def effective_five_hour(self) -> float:
        """The 5-hour threshold: its override, else ``threshold_percent``, else 95."""
        return _first_set(self.five_hour, self.threshold_percent, USAGE_BACKSTOP_DEFAULT_PERCENT)

    @property
    def effective_seven_day(self) -> float:
        """The 7-day threshold: its override, else ``threshold_percent``, else 95."""
        return _first_set(self.seven_day, self.threshold_percent, USAGE_BACKSTOP_DEFAULT_PERCENT)


class HostConfig(BaseModel):
    """Settings for the hosts one ``hosts:`` entry matches (Plan 00479).

    The entry's key is its label. Per-host settings are members of this model:
    ``usage_ceiling`` is the first.

    Attributes:
        pattern: Case-sensitive fnmatch glob matched against the effective
            hostname (``utils.cron_hosts``). None: the label is the exact hostname.
        usage_ceiling: Subscription-usage ceiling, or None for none.
        usage_spawn_cutoff: This host's spawn cutoff, replacing the top-level
            ``usage_spawn_cutoff`` block; None to use the top-level block.
    """

    model_config = ConfigDict(extra="forbid")

    pattern: str | None = Field(
        default=None, description="fnmatch glob for the hostname; omit to match the label exactly"
    )
    usage_ceiling: UsageCeilingConfig | None = Field(
        default=None, description="Subscription-usage ceiling for matching hosts"
    )
    usage_spawn_cutoff: UsageSpawnCutoffConfig | None = Field(
        default=None,
        description="Spawn cutoff for matching hosts; replaces the top-level block",
    )

    @field_validator("pattern")
    @classmethod
    def require_usable_pattern(cls, value: str | None) -> str | None:
        """A blank pattern matches nothing a hostname could be: reject it."""
        if value is None:
            return None
        stripped = value.strip()
        if not stripped:
            raise ValueError("pattern must be a non-empty glob; omit it to match the label")
        return stripped

    def matches(self, label: str, hostname: str) -> bool:
        """Whether this entry (keyed ``label``) applies to ``hostname``."""
        if self.pattern is None:
            return label == hostname
        return hostname_matches([self.pattern], hostname)


class PromotionConfig(BaseModel):
    """Data-driven handler promotion policy (Plan 00116 Decision I).

    Records which BLOCKING handlers keep their full ``get_claude_md()``
    guidance resident in the injected ``<hooksdaemon>`` block, based on
    real transcript block frequency, rather than every handler paying the
    always-on token cost. Ships empty: a fresh install has no history yet,
    so the safe default is pure progressive disclosure (every blocking
    handler reduced to a rule-table row, verbose only on first fire).

    ``bin/hooks-daemon block-report`` recommends additions to the HOT RULE
    list (``claude_md.hot_rules``) from this project's own transcripts, using
    ``min_blocks`` and ``min_agents`` as its per-rule threshold. It makes no
    promotion recommendation: prose promotion is the project's choice. The
    committed ``promoted_handlers`` list is the contract the injector
    actually reads.

    Attributes:
        promoted_handlers: Handler config keys whose guidance stays fully
            resident in the injected block.
        min_blocks: Deny count a rule needs for ``block-report`` to recommend
            it as hot.
        min_sessions: Still loaded so existing configs keep working, but no
            longer used by any recommendation: sub-agents run under their
            parent's session, so a session count cannot measure spread.
        min_agents: Distinct agents (transcript files) that must have been
            denied by a rule for ``block-report`` to recommend it as hot.
    """

    model_config = ConfigDict(extra="forbid")

    promoted_handlers: list[str] = Field(
        default_factory=list,
        description="Handler config keys whose guidance stays fully resident",
    )
    min_blocks: int = Field(
        default=5, ge=0, description="Deny-count threshold for the hot-rule recommendation"
    )
    min_sessions: int = Field(
        default=2,
        ge=0,
        description="Deprecated: loaded for compatibility, used by no recommendation",
    )
    min_agents: int = Field(
        default=2,
        ge=0,
        description="Distinct-agent threshold for the hot-rule recommendation",
    )


class ClaudeMdOwnership(StrEnum):
    """Whether the injected block tells the model the codebase is its own (Plan 00599)."""

    OWN = "own"
    OFF = "off"
    CUSTOM = "custom"


_RULE_ID_SHAPE = re.compile(r"^R-[A-Z0-9]+(?:-[A-Z0-9]+)*$")


class HotRulesConfig(BaseModel):
    """Project adjustment of the shipped hot-rule list (Plan 00644).

    The tiered block keeps a hot rule's ``ID: blocked - fix`` line resident.
    The list ships as data (``constants/claude_md_hot_rules.py``); ``add``
    appends rules after it and ``remove`` drops rules from it. An ID must have
    the ``R-SCREAMING-KEBAB`` shape, and one ID in both lists is an error.
    Whether an ``add`` entry exists is judged by the injector, which warns and
    reports it at SessionStart: project handlers declare their own IDs and are
    loaded after config, so existence cannot be judged here.

    Attributes:
        add: Rule IDs made resident in addition to the shipped list.
        remove: Rule IDs taken off the shipped list.
    """

    model_config = ConfigDict(extra="forbid")

    add: list[str] = Field(default_factory=list, description="Rule IDs to make resident")
    remove: list[str] = Field(default_factory=list, description="Rule IDs to demote")

    @field_validator("add", "remove")
    @classmethod
    def _check_shape(cls, ids: list[str]) -> list[str]:
        """Each entry is a rule ID, not a handler key or free text."""
        malformed = [rule_id for rule_id in ids if not _RULE_ID_SHAPE.match(rule_id)]
        if malformed:
            raise ValueError(f"claude_md.hot_rules entries must be rule IDs (R-...): {malformed}")
        return ids

    @model_validator(mode="after")
    def _check_disjoint(self) -> "HotRulesConfig":
        """An ID cannot be both added and removed."""
        both = sorted(set(self.add) & set(self.remove))
        if both:
            raise ValueError(f"claude_md.hot_rules lists {both} in both add and remove")
        return self

    def effective_ids(self) -> tuple[str, ...]:
        """The shipped list minus ``remove``, then ``add`` entries not already present."""
        from claude_code_hooks_daemon.constants.claude_md_hot_rules import HOT_RULE_IDS

        removed = set(self.remove)
        ids = [rule_id for rule_id in HOT_RULE_IDS if rule_id not in removed]
        ids += [rule_id for rule_id in dict.fromkeys(self.add) if rule_id not in ids]
        return tuple(ids)


class ClaudeMdConfig(BaseModel):
    """Injected-``CLAUDE.md``-block configuration (Plan 00116, 00599, 00644).

    Attributes:
        rules_format: ``tiered`` (default), ``list`` or ``table``; see
            ``ClaudeMdRulesFormat``. ``list`` and ``table`` are kept for one
            release cycle.
        hot_rules: Adjustments to the shipped hot-rule list, read by ``tiered``.
        max_block_tokens: Estimated-token size above which SessionStart
            advises trimming the block; never a deny.
        promotion: Data-driven handler promotion policy (Decision I).
        ownership: ``own`` (default) leads the block with the ownership
            sentence and enables the daemon's ownership hint drops; ``off``
            does neither; ``custom`` leads with ``ownership_text`` instead.
        ownership_text: The project's own wording, required by (and only
            allowed with) ``ownership: custom``.
    """

    model_config = ConfigDict(extra="forbid")

    rules_format: ClaudeMdRulesFormat = Field(
        default=ClaudeMdRulesFormat.TIERED,
        description="tiered | list | table: how enforced rules are rendered",
    )
    hot_rules: HotRulesConfig = Field(default_factory=HotRulesConfig)
    max_block_tokens: int = Field(
        default=DEFAULT_MAX_BLOCK_TOKENS,
        ge=1,
        description="Estimated tokens above which SessionStart advises trimming the block",
    )
    promotion: PromotionConfig = Field(default_factory=PromotionConfig)
    ownership: ClaudeMdOwnership = Field(
        default=ClaudeMdOwnership.OWN,
        description="own | off | custom: the ownership sentence and hint drops",
    )
    ownership_text: str | None = Field(
        default=None, description="Project wording for ownership: custom"
    )

    @model_validator(mode="after")
    def _check_ownership_text(self) -> "ClaudeMdConfig":
        """``custom`` needs non-blank text; any other mode must not carry text."""
        if self.ownership == ClaudeMdOwnership.CUSTOM:
            if self.ownership_text is None or not self.ownership_text.strip():
                raise ValueError("claude_md.ownership_text is required (non-blank) for custom")
            # The injector wraps the text in bold: a newline or a bold marker breaks it.
            if (
                "\n" in self.ownership_text
                or "\r" in self.ownership_text
                or "**" in self.ownership_text
            ):
                raise ValueError(
                    "claude_md.ownership_text must be a single line without '**' markers"
                )
        elif self.ownership_text is not None:
            raise ValueError(
                "claude_md.ownership_text is only valid with claude_md.ownership: custom"
            )
        return self


class ReferenceReposConfig(BaseModel):
    """Freshness governance for reference repositories (Plan 00401).

    Reference clones kept under ``untracked/repos/`` are read by agents as
    though current. This block governs the checking of that assumption.

    ``enabled`` ships TRUE, and that is safe because discovery finds nothing
    when the configured root does not exist — a project that never adopted the
    convention gets silence with no config at all. Shipping it off would mean
    every project that DOES adopt the convention must first discover a switch
    before the protection does anything, which is exactly the reported failure:
    reasoning from a weeks-old checkout and never being told.

    ``roots`` are repository-relative and may NOT resolve to the repository
    root. A root of ``.`` would sweep the whole project and govern the
    project's OWN repository, which Plans 00178/00179 already handle and this
    one explicitly does not.

    Attributes:
        enabled: Master switch for discovery, the sweep and enforcement
        roots: Repository-relative directories to sweep for git checkouts
        exclude: Glob patterns (the project's single glob dialect) to skip
        mode: Enforcement posture for the PreToolUse backstop — ``block_once``
            denies the first read of each stale repo per session and then gets
            out of the way, which is the owner's ruling and the default
        auto_pull: Whether SessionStart may fast-forward a repo it has proven
            safe — clean, not ahead, not diverged. Never touches anything else
        cache_ttl_minutes: How long a freshness reading stays trustworthy.
            Past this, a read is NOT VERIFIED rather than assumed fresh
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Enable reference-repo freshness checks")
    roots: list[str] = Field(
        default_factory=lambda: ["untracked/repos"],
        description="Repository-relative directories swept for governed checkouts",
    )
    exclude: list[str] = Field(
        default_factory=list,
        description="Glob patterns for checkouts to leave ungoverned",
    )
    mode: Literal["block_once", "block", "advise", "off"] = Field(
        default="block_once",
        description="PreToolUse enforcement posture for a stale or unverified repo",
    )
    auto_pull: bool = Field(
        default=True,
        description="Let SessionStart fast-forward a repo when that is provably safe",
    )
    cache_ttl_minutes: Annotated[int, Field(ge=1)] = Field(
        default=15,
        description="Minutes a freshness reading stays valid before reading as NOT VERIFIED",
    )

    @field_validator("roots")
    @classmethod
    def validate_roots(cls, value: list[str]) -> list[str]:
        """Reject absolute, escaping, and repository-root values."""
        normalised: list[str] = []
        for root in value:
            candidate = _normalise_repo_relative_path(root, "reference_repos.roots entry")
            if candidate == ".":
                raise ValueError(
                    "reference_repos.roots entry must name a directory beneath the "
                    "repository, not the repository root itself — a root of '.' would "
                    "sweep the whole project and govern its own repository"
                )
            normalised.append(candidate)
        return normalised


class ReleaseAuthoriseConfig(BaseModel):
    """Which teams' humans may start a release by a teamchat ``/release`` message (Plan 00643).

    Attributes:
        teams: Teamchat team names; empty (the default) leaves the route off
    """

    model_config = ConfigDict(extra="forbid")

    teams: list[str] = Field(
        default_factory=list,
        description="Teams whose human /release message may start a release; empty = off",
    )


class TeamSeatConfig(BaseModel):
    """The teamchat role probe (Plan 00631; utils/teamchat_seat).

    Attributes:
        detection: ``auto`` runs the kit's ``whoami`` when the session carries
            a teamchat runtime; ``off`` never runs it and reads every session
            as in no team
        resolve_ttl_seconds: How long one answer is reused; a role change
            takes effect within one TTL
        teams_in_use: Whether this project holds teamchat team seats. Only
            the generated guidance and the optimise review read it (Plan
            00474, ruling D4): the team-only handlers' rules are written into
            CLAUDE.md, and the handlers called relevant, only when it is true.
            The handlers themselves stay enabled either way and are silent
            off a team seat.
    """

    model_config = ConfigDict(extra="forbid")

    detection: Literal["auto", "off"] = Field(
        default="auto", description="Probe the session's teamchat seat (auto) or never (off)"
    )
    resolve_ttl_seconds: Annotated[int, Field(ge=1, le=3600)] = Field(
        default=60, description="Seconds one role answer is reused"
    )
    teams_in_use: bool = Field(
        default=False,
        description="This project holds teamchat seats; team-only guidance is written",
    )

    @property
    def detection_enabled(self) -> bool:
        return self.detection == "auto"


class ProjectCensusConfig(BaseModel):
    """The ``project-census`` command's switch and defaults (Plan 00646 Task 4.2).

    Deliberately holds NO roots and NO team names: this file is tracked, and some
    projects keep it in a public repository, so a root path would publish a home
    directory and a team-to-roots map would map the estate. Those live in the
    census-only local file (``core/project_census.py``); ``extra="forbid"`` makes
    a ``roots`` or ``teams`` key here a validation error rather than a quiet leak.

    Attributes:
        enabled: Master switch; off, the command prints one line and exits 0
        max_depth: Directory levels searched below a root
        per_project_budget_seconds: Git time each project may spend
    """

    model_config = ConfigDict(extra="forbid")

    enabled: bool = Field(default=True, description="Enable the project-census command")
    max_depth: Annotated[int, Field(ge=1, le=10)] = Field(
        default=3, description="Directory levels searched below a root"
    )
    per_project_budget_seconds: Annotated[float, Field(gt=0, le=600)] = Field(
        default=10.0, description="Seconds of git time one project may spend"
    )


class Config(BaseModel):
    """Root configuration model for hooks daemon.

    Attributes:
        version: Configuration version string
        daemon: Daemon server configuration
        handlers: Handler configurations by event type
        plugins: Plugin system configuration
        project_handlers: Project-level handler configuration
        ccy: ccy container-workflow configuration (Plan 00147)
        worktree: Worktree-workflow policy, the merge-to-main gate (Plan 00367)
        branches: Branch WIP limit and hygiene policy (Plan 00558)
        scratch: Scratch TTL, sweep, archive and caps (Plan 00627)
        layout: Project directory-layout truths with no other config home
            (Plan 00288); composed with other homes by the ``ProjectLayout``
            facade (``core/project_layout.py``)
        hosts: Per-host settings keyed by label, matched against the effective
            session hostname (Plan 00479)
        usage_compaction: Compact a large session before the account usage
            limit (Plan 00479 Phase 9)
        usage_spawn_cutoff: Deny new sub-agent, workflow and background spawns
            near the account usage limit (Plan 00479 Task 7.1)
        usage_backstop: The usage level at which the owner's override stops
            suppressing the pause (Plan 00479 Task 6.2)
        claude_md: Injected ``<hooksdaemon>`` block configuration, currently
            the handler-promotion policy (Plan 00116 Decision I)
        team_seat: The teamchat role probe's detection and TTL (Plan 00631)
        project_census: The project-census switch and defaults (Plan 00646)
        release_authorise: Teams whose human may start a release from teamchat
            (Plan 00643)
        release_call: The coordinator release-call gate (Plan 00643), a
            property read from its own write-protected file, never from here
    """

    model_config = ConfigDict(extra="allow")

    version: str = Field(default="2.0", pattern=r"^\d+\.\d+$")
    daemon: DaemonConfig = Field(default_factory=DaemonConfig)
    handlers: HandlersConfig = Field(default_factory=HandlersConfig)
    plugins: PluginsConfig = Field(default_factory=PluginsConfig)
    project_handlers: ProjectHandlersConfig = Field(default_factory=ProjectHandlersConfig)
    plan_workflow: PlanWorkflowConfig = Field(default_factory=PlanWorkflowConfig)
    reference_repos: ReferenceReposConfig = Field(default_factory=ReferenceReposConfig)
    project_census: ProjectCensusConfig = Field(default_factory=ProjectCensusConfig)
    documentation: DocumentationConfig = Field(default_factory=DocumentationConfig)
    layout: LayoutConfig = Field(default_factory=LayoutConfig)
    projects: list[ProjectConfig] = Field(
        default_factory=list,
        description="Declared projects; empty means one project at the repository root",
    )
    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    ccy: CcyConfig = Field(default_factory=CcyConfig)
    worktree: WorktreeConfig = Field(default_factory=WorktreeConfig)
    branches: BranchesConfig = Field(default_factory=BranchesConfig)
    scratch: ScratchConfig = Field(default_factory=ScratchConfig)
    tool_policy: ToolPolicyConfig = Field(default_factory=ToolPolicyConfig)
    persistent_crons: PersistentCronsConfig = Field(default_factory=PersistentCronsConfig)
    autonomy: AutonomyConfig = Field(default_factory=AutonomyConfig)
    claude_md: ClaudeMdConfig = Field(default_factory=ClaudeMdConfig)
    team_seat: TeamSeatConfig = Field(default_factory=TeamSeatConfig)
    release_authorise: ReleaseAuthoriseConfig = Field(default_factory=ReleaseAuthoriseConfig)
    hosts: dict[str, HostConfig] = Field(
        default_factory=dict,
        description="Per-host settings keyed by label (Plan 00479)",
    )
    usage_compaction: UsageCompactionConfig = Field(
        default_factory=UsageCompactionConfig,
        description="Compact a large session before the account usage limit (Plan 00479)",
    )
    usage_spawn_cutoff: UsageSpawnCutoffConfig = Field(
        default_factory=UsageSpawnCutoffConfig,
        description="Deny new spawns near the account usage limit (Plan 00479 Task 7.1)",
    )
    usage_backstop: UsageBackstopConfig = Field(
        default_factory=UsageBackstopConfig,
        description="Pause through the owner's override near the usage limit (Plan 00479 Task 6.2)",
    )
    pseudo_events: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description="Pseudo-event configurations keyed by pseudo-event name",
    )

    @model_validator(mode="after")
    def warn_backstop_not_above_ceiling(self) -> Self:
        """Warn when ``usage_backstop`` is at or below a host ceiling it can never act under.

        At runtime the backstop is raised to the ceiling (an override never pauses earlier
        than no override), so such a pair loads and works; the warning says the backstop is
        inert for that window and host.
        """
        backstop = self.usage_backstop
        if not backstop.enabled:
            return self
        for label, host in self.hosts.items():
            ceiling = host.usage_ceiling
            if ceiling is None:
                continue
            for window, limit, floor in (
                ("five_hour", backstop.effective_five_hour, ceiling.effective_five_hour),
                ("seven_day", backstop.effective_seven_day, ceiling.effective_seven_day),
            ):
                if floor is not None and limit <= floor:
                    logger.warning(
                        "usage_backstop %s (%s%%) is at or below the usage_ceiling of host %r "
                        "(%s%%): the backstop only applies above the ceiling, so it is inert "
                        "for that window there",
                        window,
                        limit,
                        label,
                        floor,
                    )
        return self

    # Legacy field mapping
    settings: dict[str, Any] | None = Field(default=None, exclude=True)

    #: ``(location, entry)`` of each plain-string config exception met under strict_mode.
    _unreasoned_exceptions: list[tuple[str, str]] = PrivateAttr(default_factory=list)

    #: The file ``load`` read this config from; None for a config built any other way.
    _source_path: Path | None = PrivateAttr(default=None)

    #: The document ``load`` parsed (before ``or {}``), kept so a start-up step that
    #: needs the raw mapping reuses it instead of parsing the file again.
    _source_document: Any = PrivateAttr(default=None)

    #: The ``release_call`` block, read by ``load`` from its own write-protected
    #: file (Plan 00643); disabled for a config built any other way.
    _release_call: ReleaseCallConfig = PrivateAttr(default_factory=ReleaseCallConfig)
    #: Why ``load`` refused that file: the gate stays off and the validators
    #: report it, so a bad block never stops the daemon serving every other guard.
    _release_call_error: str | None = PrivateAttr(default=None)

    @model_validator(mode="before")
    @classmethod
    def refuse_release_call_in_main_config(cls, data: Any) -> Any:
        """The release-call gate is read only from its own protected file."""
        if isinstance(data, dict) and RELEASE_CALL_KEY in data:
            raise ValueError(
                f"{RELEASE_CALL_KEY} is not read from this file: set it in "
                f"{RELEASE_CALL_CONFIG_PATH}, which the project keeps write-protected"
            )
        return data

    @model_validator(mode="wrap")
    @classmethod
    def note_unreasoned_exceptions_under_strict_mode(
        cls, data: Any, handler: ModelWrapValidatorHandler[Self]
    ) -> Self:
        """Under ``daemon.strict_mode`` a config exception without a reason is a PROBLEM.

        Owner ruling B3 (Plan 00484 G4), with ruling A1: a missing reason is
        not a dangerous config, and a config error here would stop the daemon
        starting for a client that upgraded with plain entries (the hook then
        denies every PreToolUse call). So it is logged and carried as a
        ``config_problems`` entry for the SessionStart advisory. Reads the raw
        document, where plain and reasoned entries are still distinguishable.
        """
        config = handler(data)
        if isinstance(data, dict):
            daemon = data.get("daemon")
            if isinstance(daemon, dict) and daemon.get("strict_mode") is True:
                config._unreasoned_exceptions = _bare_exception_entries(data)
        for where, entry in config._unreasoned_exceptions:
            logger.warning(
                "daemon.strict_mode: %s entry %r has no usable reason (none, or fewer "
                "than three letters or digits); write it as {pattern: ..., reason: ...}",
                where,
                entry,
            )
        return config

    @property
    def config_problems(self) -> list[str]:
        """Values the daemon runs with other than as written, plus reasonless exceptions.

        Handed to the SessionStart config-problem advisory. Not validation
        errors: the daemon starts and these are only reported.
        """
        reasonless = [
            f"{where}: entry {entry!r} has no usable reason (none, or fewer than three "
            "letters or digits), which daemon.strict_mode asks for; "
            "write it as {pattern: <value>, reason: <why it is exempt>}"
            for where, entry in self._unreasoned_exceptions
        ]
        return [*self.daemon.config_problems, *reasonless]

    @field_validator("hosts")
    @classmethod
    def require_usable_host_labels(cls, value: dict[str, HostConfig]) -> dict[str, HostConfig]:
        """A blank label is no hostname and no name to report a match by."""
        for label in value:
            if not label.strip():
                raise ValueError("hosts label must be non-empty")
        return value

    @model_validator(mode="after")
    def validate_projects_are_distinct(self) -> Self:
        """Reject duplicate project names and duplicate roots (Plan 00296).

        A duplicate NAME makes advisory and diagnostic output ambiguous -- two
        different trees reported under one label. A duplicate ROOT is worse:
        resolution picks the nearest declared root containing a file, and two
        entries at the same root have no defensible winner, so the answer
        would depend on config ordering.

        Nesting is NOT a duplicate and stays legal: a package inside a
        workspace is a real shape, and nearest-wins resolves it unambiguously.
        """
        seen_names: set[str] = set()
        seen_roots: set[str] = set()
        for project in self.projects:
            if project.name in seen_names:
                raise ValueError(f"duplicate project name {project.name!r} in 'projects'")
            if project.root in seen_roots:
                raise ValueError(f"duplicate project root {project.root!r} in 'projects'")
            seen_names.add(project.name)
            seen_roots.add(project.root)
        return self

    @model_validator(mode="after")
    def adopt_legacy_branch_options(self) -> Self:
        """Hand the retired ``max_open_branches`` to ``branches`` for as long as it is read."""
        legacy = handler_options(self.handlers.session_start.get("branch_sweep"))
        self.branches.adopt_legacy_wip_cap(legacy.get("max_open_branches"))
        return self

    @model_validator(mode="after")
    def refuse_single_branch_with_merge_approval(self) -> Self:
        """A single-branch repository lands on its default branch; approving each landing contradicts it."""
        if self.branches.single_branch and self.worktree.merge_to_main_requires_human_approval:
            raise ValueError(
                "branches.mode: single-branch cannot be combined with "
                "worktree.merge_to_main_requires_human_approval: true; in single-branch mode "
                "work lands on the default branch directly, so drop one of the two"
            )
        return self

    @model_validator(mode="after")
    def exempt_the_plans_meta_branch(self) -> Self:
        """Keep the plans meta branch out of every branch sweep, pool and delete (Plan 00649).

        Outside ``tree`` storage the meta branch is permanent plan state, so it joins
        ``branches.exempt``, the one list each branch consumer already reads.
        """
        plan_workflow = self.plan_workflow
        if (
            plan_workflow.storage != "tree"
            and plan_workflow.meta_branch not in self.branches.exempt
        ):
            self.branches.exempt.append(plan_workflow.meta_branch)
        return self

    @model_validator(mode="after")
    def migrate_legacy_settings(self) -> Self:
        """Migrate legacy 'settings' to 'daemon' config."""
        if self.settings and "logging_level" in self.settings:
            self.daemon.log_level = LogLevel(self.settings["logging_level"])
        return self

    @model_validator(mode="after")
    def migrate_plan_handler_options(self) -> Self:
        """Migrate handler-level plan options to top-level plan_workflow.

        If plan_workflow was not explicitly set in the config file but
        handler options contain track_plans_in_project, create plan_workflow
        from the handler options. Top-level plan_workflow always takes
        precedence over handler options.
        """
        # If plan_workflow was explicitly set, no migration needed
        if "plan_workflow" in self.model_fields_set:
            return self

        # Check for old-format options in markdown_organization handler
        options = handler_options(self.handlers.pre_tool_use.get("markdown_organization"))
        track_plans = options.get("track_plans_in_project")
        if track_plans:
            self.plan_workflow = PlanWorkflowConfig(
                enabled=True,
                directory=track_plans,
                workflow_docs=options.get("plan_workflow_docs", "CLAUDE/PlanWorkflow.md"),
            )
            logger.info("Migrated plan config from handler options to top-level plan_workflow")

        return self

    @classmethod
    def load(cls, path: str | Path) -> "Config":
        """Load configuration from file.

        Args:
            path: Path to YAML or JSON config file

        Returns:
            Validated Config instance

        Raises:
            FileNotFoundError: If file doesn't exist
            ValueError: If file format is invalid
        """
        path = Path(path)
        if not path.exists():
            raise FileNotFoundError(f"Configuration file not found: {path}")

        try:
            with path.open() as f:
                if path.suffix in (".yaml", ".yml"):
                    document = safe_load_yaml(f)
                    data = document or {}
                elif path.suffix == ".json":
                    import json

                    data = document = json.load(f)
                else:
                    raise ValueError(f"Unsupported format: {path.suffix}")
        except yaml.YAMLError as exc:
            # A syntax error is an UNREADABLE CONFIG, the same outcome as an
            # unsupported suffix, so it leaves by the same door. `yaml.YAMLError`
            # derives from `Exception` rather than `ValueError`, so callers that
            # reasonably catch "the config could not be read" as `ValueError`
            # were still hit by it — including a boundary documented as never
            # raising (Plan 00407 N9). `json.JSONDecodeError` already IS a
            # `ValueError`, so the two formats now agree.
            raise ValueError(f"Invalid YAML in {path}: {exc}") from exc
        except RecursionError as exc:
            # A pathologically nested config (e.g. thousands of nested flow
            # sequences) drives PyYAML's recursive-descent parser past the
            # interpreter's recursion limit (Ledger 00466 RV9-n1). The same
            # bytes always fail the same way, so this is exactly the
            # deterministic-failure shape `ValueError` already covers here —
            # converting it makes the failure cacheable by
            # `utils.config_cache.load_config_cached` instead of escaping as a
            # bare `RuntimeError` past callers whose `except` clauses only
            # list `ValueError`.
            raise ValueError(f"Config nested too deeply to parse: {path}: {exc}") from exc

        config = cls.model_validate(data)
        config._source_path = path.resolve()
        config._source_document = document
        config._release_call, config._release_call_error = read_release_call(
            project_root_of(path), data if isinstance(data, dict) else {}
        )
        return config

    @property
    def release_call(self) -> ReleaseCallConfig:
        """The coordinator release-call gate; disabled unless its own file enables it."""
        return self._release_call

    @property
    def release_call_error(self) -> str | None:
        """Why ``load`` refused the release-call block (the gate is then off), else None."""
        return self._release_call_error

    @property
    def source_document(self) -> Any:
        """The raw parsed document ``load`` read this config from (None if never loaded)."""
        return self._source_document

    def was_loaded_from(self, path: str | Path) -> bool:
        """Whether ``path`` is the file this config stands for.

        True for a config ``load`` read from that file. A config built without a
        file (the defaults ``find_and_load`` returns when none exists) stands for
        any path where no file exists.

        Args:
            path: A config file path.

        Returns:
            True when reading ``path`` would give this same config.
        """
        path = Path(path)
        if self._source_path is None:
            return not path.exists()
        return self._source_path == path.resolve()

    @classmethod
    def load_or_default(cls, path: str | Path | None = None) -> "Config":
        """Load configuration from file or return defaults.

        Args:
            path: Optional path to config file

        Returns:
            Config instance (from file or defaults)
        """
        if path:
            try:
                return cls.load(path)
            except FileNotFoundError:
                pass
        return cls()

    @staticmethod
    def project_config_path(project_root: str | Path) -> Path:
        """The config file under ``project_root/.claude``: ``.yaml``, else ``.yml`` if only it exists.

        Single resolver for a known project root (no upward search). When
        neither exists the ``.yaml`` path is returned, so a caller's
        ``load_or_default`` falls back to the defaults.
        """
        claude_dir = Path(project_root) / ".claude"
        for filename in PROJECT_CONFIG_FILE_NAMES:
            candidate = claude_dir / filename
            if candidate.exists():
                return candidate
        return claude_dir / PROJECT_CONFIG_FILE_NAMES[0]

    @classmethod
    def load_project(cls, project_root: str | Path) -> "Config":
        """``project_root``'s own config, defaults when it has none; a failure to read raises.

        Only ``project_root/.claude`` is searched, never a parent: the root was named
        explicitly. A path that cannot be examined counts as present, so the load
        fails and the caller refuses rather than act on defaults.

        Raises:
            OSError: The config file could not be read.
            ValueError: The config file is not valid.
        """
        from claude_code_hooks_daemon.utils.path_predicates import path_exists

        for name in PROJECT_CONFIG_FILE_NAMES:
            path = Path(project_root) / ".claude" / name
            if path_exists(path, unreadable_means=True):
                return cls.load(path)
        return cls()

    @classmethod
    def find_and_load(cls, start_dir: str | Path = ".") -> "Config":
        """Find and load configuration by searching upward.

        Looks for .claude/hooks-daemon.yaml or .claude/hooks-daemon.yml.

        Args:
            start_dir: Directory to start search from

        Returns:
            Config instance (from file or defaults)
        """
        current = Path(start_dir).resolve()

        for parent in [current, *current.parents]:
            for filename in PROJECT_CONFIG_FILE_NAMES:
                config_path = parent / ".claude" / filename
                if config_path.exists():
                    return cls.load(config_path)

        # Return default config if not found
        return cls()

    def to_yaml(self) -> str:
        """Serialise configuration to YAML string.

        Returns:
            YAML string representation
        """
        return yaml.safe_dump(
            self.model_dump(exclude_none=True, exclude_unset=True, mode="json"),
            default_flow_style=False,
            sort_keys=False,
        )

    def save(self, path: str | Path) -> None:
        """Save configuration to file.

        Args:
            path: Path to save configuration to
        """
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)

        with path.open("w") as f:
            if path.suffix in (".yaml", ".yml"):
                f.write(self.to_yaml())
            elif path.suffix == ".json":
                import json

                json.dump(
                    self.model_dump(exclude_none=True, mode="json"),
                    f,
                    indent=2,
                )
            else:
                raise ValueError(f"Unsupported format: {path.suffix}")

    def get_handler_config(self, event_type: str, handler_name: str) -> HandlerConfig:
        """Get configuration for a specific handler.

        Args:
            event_type: Event type (e.g., 'pre_tool_use')
            handler_name: Handler name (snake_case)

        Returns:
            Handler configuration (defaults if not specified)
        """
        return self.handlers.get_handler_config(event_type, handler_name)
