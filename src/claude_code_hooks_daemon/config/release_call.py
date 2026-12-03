"""The protected ``release_call`` config block (Plan 00643 Task 1.1).

The coordinator release route ships disabled. Its block is read from its own
file, ``.claude/release-call/release-call.yaml``, never from
``.claude/hooks-daemon.yaml``: ``write_protected_paths`` keeps whole files
read-only for agents, and the main config is edited by agents routinely, so
the gate's settings need a file of their own that a project can protect
without freezing the rest of its config.

``enabled: true`` is refused, fail closed, unless both preconditions of
DESIGN.md sections 6 and 7 are regular files in the project: the GitHub tag
ruleset kept as code, and the marker recording that Task 0.4 closed every
fail-open forwarder state. A config with no known project root is never
enabled.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Final, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictInt, model_validator

from claude_code_hooks_daemon.config.yaml_loading import safe_load_yaml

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

#: This plan's gate sources, write-protected with the block (review 3 F7). The
#: handlers of Tasks 1.5, 1.6 and 2.1 are listed before they exist, so an agent
#: cannot create them either: a human lands them.
RELEASE_CALL_SOURCE_PATHS: Final[tuple[str, ...]] = (
    "src/claude_code_hooks_daemon/config/release_call.py",
    "src/claude_code_hooks_daemon/utils/release_call.py",
    "src/claude_code_hooks_daemon/handlers/pre_tool_use/release_state_gate.py",
    "src/claude_code_hooks_daemon/handlers/pre_tool_use/release_outward_gate.py",
)

DEFAULT_WINDOW_SECONDS: Final[int] = 14400
#: A call older than a day is never fresh enough to start a release.
MAX_WINDOW_SECONDS: Final[int] = 86400

_CONFIG_DIR_NAME: Final[str] = ".claude"


class ReleaseCallConfig(BaseModel):
    """Who may call a minor or patch release, and for how long a call is valid.

    Attributes:
        enabled: Whether the coordinator route is on; refused without the
            ruleset file and the Task 0.4 marker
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


def missing_enable_preconditions(project_root: Path) -> list[str]:
    """The preconditions of ``enabled: true`` that are not regular files.

    A symlink does not count, even to a regular file: the marker and the
    ruleset must be the project's own tracked files.

    Args:
        project_root: The project the config belongs to.

    Returns:
        Repository-relative paths, empty when every precondition is present.
    """
    missing: list[str] = []
    for relative in ENABLE_PRECONDITION_PATHS:
        path = project_root / relative
        if path.is_symlink() or not path.is_file():
            missing.append(relative)
    return missing


def project_root_of(config_path: Path) -> Path | None:
    """The project a ``<root>/.claude/hooks-daemon.yaml`` belongs to, else None."""
    resolved = config_path.resolve()
    if resolved.parent.name != _CONFIG_DIR_NAME:
        return None
    return resolved.parent.parent


def load_release_call(project_root: Path | None) -> ReleaseCallConfig:
    """Read and check the block from its own file in ``project_root``.

    Args:
        project_root: The project root, or None when it is unknown.

    Returns:
        The block; the disabled default when the root is unknown or the
        file is absent or empty.

    Raises:
        ValueError: If the file cannot be parsed, is not a mapping, holds an
            invalid block, or enables the route without its preconditions.
    """
    if project_root is None:
        return ReleaseCallConfig()
    path = project_root / RELEASE_CALL_CONFIG_PATH
    if not path.exists():
        return ReleaseCallConfig()
    try:
        document = safe_load_yaml(path.read_text())
    except (yaml.YAMLError, RecursionError) as exc:
        raise ValueError(f"{RELEASE_CALL_CONFIG_PATH}: invalid YAML: {exc}") from exc
    if document is None:
        return ReleaseCallConfig()
    if not isinstance(document, dict):
        raise ValueError(f"{RELEASE_CALL_CONFIG_PATH}: must be a mapping of release_call settings")
    try:
        config = ReleaseCallConfig.model_validate(document)
    except ValueError as exc:
        raise ValueError(f"{RELEASE_CALL_CONFIG_PATH}: {exc}") from exc
    if config.enabled:
        missing = missing_enable_preconditions(project_root)
        if missing:
            raise ValueError(
                f"{RELEASE_CALL_CONFIG_PATH}: release_call.enabled: true is refused: "
                f"missing {', '.join(missing)} (the GitHub tag ruleset kept as code and "
                "the Task 0.4 fail-open closure marker must both exist; Plan 00643)"
            )
    return config
