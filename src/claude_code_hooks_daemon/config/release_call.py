"""The protected ``release_call`` config block (Plan 00643 Task 1.1).

The coordinator release route ships disabled. Its block is read from its own
file, ``.claude/release-call/release-call.yaml``, never from
``.claude/hooks-daemon.yaml``: ``write_protected_paths`` keeps whole files
read-only for agents, and the main config is edited by agents routinely, so
the gate's settings need a file of their own that a project can protect
without freezing the rest of its config.

``enabled: true`` is refused, fail closed, unless both preconditions of
DESIGN.md sections 6 and 7 are regular files in the project (the GitHub tag
ruleset kept as code, and the marker recording that Task 0.4 closed every
fail-open forwarder state) AND the main config's ``write_protected_paths``
guard is in force over every gate path. The protected-path list lives in the
unprotected main config, so removing an entry from it switches the route
off rather than opening the gate. A config with no known project root is
never enabled.

These checks run when the config is loaded. They are not a proof at the
moment of use: the consumers of the block (Tasks 1.5 and 1.6) call
:func:`load_release_call` again when they act.
"""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from typing import Annotated, Any, Final, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from claude_code_hooks_daemon.config.yaml_loading import safe_load_yaml
from claude_code_hooks_daemon.constants import ConfigKey, EventID
from claude_code_hooks_daemon.constants.handlers import HandlerID
from claude_code_hooks_daemon.core.handler_scope import HandlerScope
from claude_code_hooks_daemon.utils.path_containment import path_relative_to

#: The key the block would have in the main config, where it is refused.
RELEASE_CALL_KEY: Final[str] = "release_call"

#: The block's own file, repository-relative; write-protected by the project.
RELEASE_CALL_CONFIG_PATH: Final[str] = ".claude/release-call/release-call.yaml"

#: The GitHub ``v*`` tag ruleset kept as code (DESIGN.md section 6).
RELEASE_TAG_RULESET_PATH: Final[str] = ".github/rulesets/release-tags.json"

#: Written by a human once Task 0.4 closes every fail-open forwarder state
#: (DESIGN.md section 7); its presence is what the enable check reads.
FAIL_OPEN_CLOSURE_MARKER_PATH: Final[str] = ".claude/release-call/fail-open-states-closed"

#: Every precondition of ``enabled: true``, in the order a refusal names them.
ENABLE_PRECONDITION_PATHS: Final[tuple[str, ...]] = (
    RELEASE_TAG_RULESET_PATH,
    FAIL_OPEN_CLOSURE_MARKER_PATH,
)

#: Preconditions that must also hold content. The ruleset's real proof (the
#: ``gh api`` comparison of DESIGN.md section 6) is a later task; an empty file
#: is refused here. The marker records a fact by existing and may be empty.
_NON_EMPTY_PRECONDITIONS: Final[frozenset[str]] = frozenset({RELEASE_TAG_RULESET_PATH})

#: The gate files ``write_protected_paths`` must list for ``enabled: true``.
#: This module is added by :func:`gate_protected_paths` when it sits inside the
#: project (the daemon's own repository); later tasks add their own sources.
GATE_FILE_PATHS: Final[tuple[str, ...]] = (
    RELEASE_CALL_CONFIG_PATH,
    FAIL_OPEN_CLOSURE_MARKER_PATH,
    RELEASE_TAG_RULESET_PATH,
)

DEFAULT_WINDOW_SECONDS: Final[int] = 14400
#: A call older than a day is never fresh enough to start a release.
MAX_WINDOW_SECONDS: Final[int] = 86400

_CONFIG_DIR_NAME: Final[str] = ".claude"
_THIS_MODULE: Final[Path] = Path(__file__).resolve()


class ReleaseCallConfig(BaseModel):
    """Who may call a minor or patch release, and for how long a call is valid.

    Attributes:
        enabled: Whether the coordinator route is on; refused without the
            ruleset file, the Task 0.4 marker and the write protection
        teams: The teamchat teams whose verified coordinator may call one
        window_seconds: How old a call may be when the release starts
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    enabled: StrictBool = Field(default=False, description="Coordinator release route on")
    teams: list[str] = Field(
        default_factory=list, description="Teams whose verified coordinator may call a release"
    )
    window_seconds: Annotated[StrictInt, Field(ge=1, le=MAX_WINDOW_SECONDS)] = Field(
        default=DEFAULT_WINDOW_SECONDS, description="Seconds a release call stays valid"
    )

    @model_validator(mode="after")
    def require_usable_teams(self) -> Self:
        """Teams are distinct, non-blank names; an enabled route names at least one."""
        if any(not team.strip() for team in self.teams):
            raise ValueError("teams entries must be non-blank team names")
        if len(set(self.teams)) != len(self.teams):
            raise ValueError("teams entries must be distinct")
        if self.enabled and not self.teams:
            raise ValueError("enabled: true needs at least one entry in teams")
        return self


def _passes_through_a_symlink(project_root: Path, relative: str) -> bool:
    """Is any component of ``relative`` below ``project_root`` a symlink?"""
    current = project_root
    for part in Path(relative).parts:
        current = current / part
        if current.is_symlink():
            return True
    return False


def missing_enable_preconditions(project_root: Path) -> list[str]:
    """The preconditions of ``enabled: true`` that are not usable regular files.

    A symlink anywhere on the path does not count, even to a regular file: the
    marker and the ruleset must be the project's own tracked files. An empty
    ruleset file does not count either.

    Args:
        project_root: The project the config belongs to.

    Returns:
        Repository-relative paths, empty when every precondition is present.
    """
    missing: list[str] = []
    for relative in ENABLE_PRECONDITION_PATHS:
        path = project_root / relative
        if (
            _passes_through_a_symlink(project_root, relative)
            or not path.is_file()
            or (relative in _NON_EMPTY_PRECONDITIONS and path.stat().st_size == 0)
        ):
            missing.append(relative)
    return missing


def gate_protected_paths(project_root: Path) -> tuple[str, ...]:
    """Every path ``write_protected_paths`` must list before the route may be enabled.

    The gate files, plus this module's own source whenever it sits inside the
    project: ``src/claude_code_hooks_daemon/config/release_call.py`` in the
    daemon's own repository, and in a client the installed copy, which
    ``install.sh`` puts at ``.claude/hooks-daemon/src/claude_code_hooks_daemon/
    config/release_call.py``. Nothing protects that installed tree by default,
    so an agent could edit the check that guards the route; the client lists
    it before enabling. A module outside the project (a site-packages install)
    is not the project's to protect and is not required.
    """
    try:
        own = path_relative_to(_THIS_MODULE, project_root.resolve()).as_posix()
    except ValueError:
        return GATE_FILE_PATHS
    return (*GATE_FILE_PATHS, own)


def unprotected_gate_paths(project_root: Path, main_config: Mapping[str, Any]) -> list[str]:
    """The gate paths the main config's ``write_protected_paths`` does not protect.

    The guard must be registered as dispatch would register it (present, not
    disabled, not excluded by a tag filter, ``scope`` resolving to ``ALL`` so
    the main thread and every subagent are both judged) with a ``paths``
    option the handler accepts, and every gate path must be listed literally. A glob that
    happens to cover a path does not count: the check stays a plain reading
    of the list. Every gate path is returned when the guard is not in force.

    Args:
        project_root: The project the config belongs to.
        main_config: The raw ``.claude/hooks-daemon.yaml`` mapping.

    Returns:
        Repository-relative paths, empty when every gate path is protected.
    """
    # Imported here: the handler and registry modules import the config
    # models, which import this module.
    from claude_code_hooks_daemon.config.models import handler_options
    from claude_code_hooks_daemon.handlers.pre_tool_use.write_protected_paths import (
        PATHS_OPTION,
        WriteProtectedPathsHandler,
    )
    from claude_code_hooks_daemon.handlers.registry import (
        apply_handler_config,
        handler_is_enabled,
    )

    required = list(gate_protected_paths(project_root))
    handlers = main_config.get(ConfigKey.HANDLERS)
    event = handlers.get(EventID.PRE_TOOL_USE.config_key) if isinstance(handlers, Mapping) else None
    if not isinstance(event, Mapping):
        return required
    key = HandlerID.WRITE_PROTECTED_PATHS.config_key
    handler_config = event.get(key)
    options = handler_options(handler_config)
    if WriteProtectedPathsHandler.validate_options(options):
        return required
    guard = WriteProtectedPathsHandler()
    try:
        apply_handler_config(
            guard, handler_config if isinstance(handler_config, Mapping) else {}, options
        )
    except ValueError:
        # An unknown scope or priority: config load refuses it, so the guard
        # would not run as configured; the route stays off.
        return required
    if not handler_is_enabled(event, key, guard.tags, default_enabled=guard.get_default_enabled()):
        return required
    # A guard scoped to MAIN or SUB leaves the other thread free to write.
    if guard.scope is not HandlerScope.ALL:
        return required
    listed = options.get(PATHS_OPTION)
    if not isinstance(listed, list):
        return required
    return [path for path in required if path not in listed]


def project_root_of(config_path: Path) -> Path | None:
    """The project a ``<root>/.claude/hooks-daemon.yaml`` belongs to, else None."""
    resolved = config_path.resolve()
    if resolved.parent.name != _CONFIG_DIR_NAME:
        return None
    return resolved.parent.parent


def _read_block_document(path: Path) -> Any:
    """Parse the block's file; every way it can fail is the same ``ValueError``."""
    try:
        text = path.read_bytes().decode("utf-8")
        return safe_load_yaml(text)
    except OSError as exc:
        raise ValueError(f"{RELEASE_CALL_CONFIG_PATH}: cannot be read: {exc}") from exc
    except UnicodeDecodeError as exc:
        raise ValueError(f"{RELEASE_CALL_CONFIG_PATH}: is not UTF-8 text: {exc}") from exc
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError(f"{RELEASE_CALL_CONFIG_PATH}: invalid YAML: {exc}") from exc


def load_release_call(
    project_root: Path | None, main_config: Mapping[str, Any]
) -> ReleaseCallConfig:
    """Read and check the block from its own file in ``project_root``.

    Args:
        project_root: The project root, or None when it is unknown.
        main_config: The raw main config mapping, read for the write
            protection an enabled route requires.

    Returns:
        The block; the disabled default when the root is unknown or the
        file is absent or empty.

    Raises:
        ValueError: If the file cannot be read or parsed, is not a mapping,
            holds an invalid block, or enables the route without its
            preconditions or without the write protection in force.
    """
    if project_root is None:
        return ReleaseCallConfig()
    path = project_root / RELEASE_CALL_CONFIG_PATH
    if not path.exists() and not path.is_symlink():
        return ReleaseCallConfig()
    document = _read_block_document(path)
    if document is None:
        return ReleaseCallConfig()
    if not isinstance(document, dict):
        raise ValueError(f"{RELEASE_CALL_CONFIG_PATH}: must be a mapping of release_call settings")
    try:
        config = ReleaseCallConfig.model_validate(document)
    except ValueError as exc:
        raise ValueError(f"{RELEASE_CALL_CONFIG_PATH}: {exc}") from exc
    if not config.enabled:
        return config
    missing = missing_enable_preconditions(project_root)
    if missing:
        raise ValueError(
            f"{RELEASE_CALL_CONFIG_PATH}: release_call.enabled: true is refused: "
            f"missing {', '.join(missing)} (the GitHub tag ruleset kept as code, non-empty, "
            "and the Task 0.4 fail-open closure marker must both be regular files; Plan 00643)"
        )
    unprotected = unprotected_gate_paths(project_root, main_config)
    if unprotected:
        raise ValueError(
            f"{RELEASE_CALL_CONFIG_PATH}: release_call.enabled: true is refused: "
            "handlers.pre_tool_use.write_protected_paths is not in force over "
            f"{', '.join(unprotected)} (each gate path must be listed literally in its "
            "paths option with the guard enabled and scope ALL; lifting an entry turns "
            "the route off; Plan 00643)"
        )
    return config


def read_release_call(
    project_root: Path | None, main_config: Mapping[str, Any]
) -> tuple[ReleaseCallConfig, str | None]:
    """The block, or the disabled default and why the block was refused.

    For a caller that must not stop on a bad block (loading the daemon's
    config): the route stays off, which is the fail-closed outcome, and the
    problem is returned for the validators to report.
    """
    try:
        return load_release_call(project_root, main_config), None
    except ValueError as exc:
        return ReleaseCallConfig(), str(exc)
