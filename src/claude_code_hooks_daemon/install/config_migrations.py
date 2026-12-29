"""Config migration manifest loading and advisory generation.

Provides a machine-readable manifest system for config changes per version,
plus advisory generation that compares manifests against a user's config to
report what's new or renamed since their previous version.

Manifest files live at:
  {project_root}/CLAUDE/UPGRADES/config-changes/v{X.Y.Z}.yaml

This path is resolved relative to this module file (4 levels up = project root).
Works in both self-install mode (workspace root) and normal installations
(.claude/hooks-daemon/ root).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

import yaml

from claude_code_hooks_daemon.config.pin_advice import upgrade_first
from claude_code_hooks_daemon.config.pin_report import pin_of
from claude_code_hooks_daemon.install.handler_key_audit import (
    HandlerKeyFinding,
    audit_handler_keys,
    handler_key_is_gone,
)
from claude_code_hooks_daemon.install.install_stamp import is_branch_install
from claude_code_hooks_daemon.install.report_offload import (
    SUMMARY_MAX_BYTES,
    bound_summary,
)
from claude_code_hooks_daemon.install.version_parse import parse_version_tuple

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_MANIFESTS_SUBPATH = Path("CLAUDE") / "UPGRADES" / "config-changes"
_UNRELEASED_DIRNAME = "UNRELEASED"
_MANIFEST_PREFIX = "v"
_MANIFEST_SUFFIX = ".yaml"
_KEY_SEPARATOR = "."
_VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+$")

_SECTION_HANDLERS = "handlers"
_SECTION_DAEMON = "daemon"

_HANDLER_REFERENCE_DOC = "docs/guides/HANDLER_REFERENCE.md"

_LABEL_ACTION_REQUIRED = "⚠️  Action Required"
_LABEL_STALE_HANDLER_KEYS = "⚠️  Stale handler keys"
_LABEL_RECOMMENDED = "🆕 Recommended — enable these"
_LABEL_NEW_OPTIONS = "💡 New Options Available"
_LABEL_NO_CHANGES = "✅ No Changes Needed"

_VALUE_NOT_SET = "not set"
_BOOL_TRUE = "true"
_BOOL_FALSE = "false"

_FIELD_VERSION = "version"
_FIELD_DATE = "date"
_FIELD_BREAKING = "breaking"
_FIELD_UPGRADE_GUIDE = "upgrade_guide"
_FIELD_CONFIG_CHANGES = "config_changes"
_FIELD_ADDED = "added"
_FIELD_RENAMED = "renamed"
_FIELD_REMOVED = "removed"
_FIELD_CHANGED = "changed"
_FIELD_KEY = "key"
_FIELD_DESCRIPTION = "description"
_FIELD_EXAMPLE_YAML = "example_yaml"
_FIELD_MIGRATION_NOTE = "migration_note"
_FIELD_OLD_KEY = "old_key"
_FIELD_NEW_KEY = "new_key"
_FIELD_RECOMMENDED = "recommended"
_FIELD_DORMANT = "dormant"
_FIELD_RECOMMENDED_VALUE = "recommended_value"
_FIELD_ONLY_IF_SET = "only_if_set"
_FIELD_MAXIMUM = "maximum"


class _Unset:
    """Sentinel type marking an absent value (Plan 00133).

    Distinct from None/False so a manifest's ``recommended_value: false`` or a
    client's ``key: null`` is never confused with "no value provided".
    """

    _instance: _Unset | None = None

    def __new__(cls) -> _Unset:
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "<UNSET>"


# Singleton sentinel for "value not provided" (manifest field absent / key not
# present in user config). See _Unset.
UNSET = _Unset()


# ---------------------------------------------------------------------------
# Dataclasses — Manifest structure
# ---------------------------------------------------------------------------


@dataclass
class ConfigChangeEntry:
    """A single config key that was added, removed, or changed in a version.

    Attributes:
        key: Dotted config path, e.g. 'handlers.post_tool_use.lint_on_edit'
        description: Human-readable description of the change
        example_yaml: Optional YAML snippet showing example usage
        migration_note: Optional note for users migrating from previous version
        recommended: Whether enabling/adopting this is actively recommended
            (promotes it into the "Recommended — enable these" advisory section).
        dormant: Whether the feature is off-by-default and inert until the
            client opts in (used to distinguish a dormant opt-in from a
            default-safe FYI addition).
        recommended_value: The value the client should set this key to. Defaults
            to the UNSET sentinel when not specified. For a ``changed`` entry
            (default flip), the advisory compares the client's current value
            against this and promotes the change when they differ.
        only_if_set: For a ``changed`` entry, restrict the promotion to a
            client whose config holds the key EXPLICITLY. Use it when the
            shipped default already equals ``recommended_value``, so a config
            that never set the key needs no advice and only an explicit
            override is worth flagging.
        maximum: For a ``changed`` entry, the largest value the key now
            accepts. A client whose config holds a larger number is told to
            set this one; any other value, or none, gets no advice.
    """

    key: str
    description: str
    example_yaml: str | None = None
    migration_note: str | None = None
    recommended: bool = False
    dormant: bool = False
    recommended_value: Any = UNSET
    only_if_set: bool = False
    maximum: int | float | None = None


def _change_entry_from_dict(e: dict[str, Any]) -> ConfigChangeEntry:
    """Build a ConfigChangeEntry from a manifest entry dict (DRY parser).

    ``recommended_value`` defaults to the UNSET sentinel when the field is
    absent or null, so an explicit ``recommended_value: false`` is preserved.
    """
    recommended_value = e.get(_FIELD_RECOMMENDED_VALUE)
    return ConfigChangeEntry(
        key=e[_FIELD_KEY],
        description=e.get(_FIELD_DESCRIPTION, ""),
        example_yaml=e.get(_FIELD_EXAMPLE_YAML),
        migration_note=e.get(_FIELD_MIGRATION_NOTE),
        recommended=bool(e.get(_FIELD_RECOMMENDED, False)),
        dormant=bool(e.get(_FIELD_DORMANT, False)),
        recommended_value=UNSET if recommended_value is None else recommended_value,
        only_if_set=bool(e.get(_FIELD_ONLY_IF_SET, False)),
        maximum=e.get(_FIELD_MAXIMUM),
    )


def _exceeds(value: Any, maximum: int | float) -> bool:
    """True when ``value`` is a number above ``maximum``; a bool is not a number here."""
    return isinstance(value, int | float) and not isinstance(value, bool) and value > maximum


@dataclass
class RenamedEntry:
    """A config key that was renamed from one path to another.

    Attributes:
        old_key: Dotted config path before rename
        new_key: Dotted config path after rename
        migration_note: Optional note for users still using the old key
    """

    old_key: str
    new_key: str
    migration_note: str | None = None


@dataclass
class ConfigChanges:
    """All config changes for a single version.

    Attributes:
        added: New config keys introduced in this version
        renamed: Keys renamed from one path to another
        removed: Keys removed (no longer valid)
        changed: Keys with changed semantics or defaults
    """

    added: list[ConfigChangeEntry] = field(default_factory=list)
    renamed: list[RenamedEntry] = field(default_factory=list)
    removed: list[ConfigChangeEntry] = field(default_factory=list)
    changed: list[ConfigChangeEntry] = field(default_factory=list)

    @property
    def has_changes(self) -> bool:
        """Return True if any config changes exist in this version."""
        return bool(self.added or self.renamed or self.removed or self.changed)


@dataclass
class ConfigMigrationManifest:
    """Migration manifest for a single daemon version.

    Attributes:
        version: Version string, e.g. '2.12.0'
        date: Release date in ISO format, e.g. '2026-02-12'
        breaking: Whether this version contains breaking changes
        config_changes: Structured list of config changes
        upgrade_guide: Optional path to upgrade guide directory
    """

    version: str
    date: str
    breaking: bool
    config_changes: ConfigChanges
    upgrade_guide: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ConfigMigrationManifest:
        """Parse a manifest from a YAML-loaded dictionary.

        Args:
            data: Dictionary loaded from manifest YAML file

        Returns:
            ConfigMigrationManifest instance

        Raises:
            KeyError: If required fields (version, date) are missing
            ValueError: If field types are invalid
        """
        version = data[_FIELD_VERSION]
        date = data[_FIELD_DATE]
        breaking = bool(data.get(_FIELD_BREAKING, False))
        upgrade_guide: str | None = data.get(_FIELD_UPGRADE_GUIDE)

        changes_data: dict[str, Any] = data.get(_FIELD_CONFIG_CHANGES) or {}

        added = [_change_entry_from_dict(e) for e in (changes_data.get(_FIELD_ADDED) or [])]
        renamed = [
            RenamedEntry(
                old_key=e[_FIELD_OLD_KEY],
                new_key=e[_FIELD_NEW_KEY],
                migration_note=e.get(_FIELD_MIGRATION_NOTE),
            )
            for e in (changes_data.get(_FIELD_RENAMED) or [])
        ]
        removed = [_change_entry_from_dict(e) for e in (changes_data.get(_FIELD_REMOVED) or [])]
        changed = [_change_entry_from_dict(e) for e in (changes_data.get(_FIELD_CHANGED) or [])]

        config_changes = ConfigChanges(
            added=added,
            renamed=renamed,
            removed=removed,
            changed=changed,
        )

        return cls(
            version=version,
            date=date,
            breaking=breaking,
            config_changes=config_changes,
            upgrade_guide=upgrade_guide,
        )


# ---------------------------------------------------------------------------
# Dataclasses — Advisory structure
# ---------------------------------------------------------------------------


@dataclass
class AdvisoryWarning:
    """A warning about a config key that requires user action.

    Typically: user still has an old key that was renamed or removed.

    Attributes:
        key: The problematic config key in user's config
        message: Human-readable description of the issue
        version: Version where this change was introduced
        migration_note: Optional migration guidance
    """

    key: str
    message: str
    version: str
    migration_note: str | None = None


@dataclass
class AdvisorySuggestion:
    """A suggestion about a new config option the user hasn't configured.

    Attributes:
        key: The new config key available since this version
        description: What the option does
        version: Version where this option was introduced
        example_yaml: Optional YAML snippet showing example usage
        recommended: Whether this suggestion is actively recommended (promotes
            it into the "Recommended — enable these" section).
        dormant: Whether the feature is off until the client opts in.
        recommended_value: The value the client should set (UNSET if N/A).
        current_value: The client's current value (UNSET if not set).
        migration_note: Optional migration guidance (e.g. "migrate memory first").
        upgrade_first: What to do before setting it, when the release the
            project pins does not know the key (Plan 00645).
    """

    key: str
    description: str
    version: str
    example_yaml: str | None = None
    recommended: bool = False
    dormant: bool = False
    recommended_value: Any = UNSET
    current_value: Any = UNSET
    migration_note: str | None = None
    upgrade_first: str | None = None


@dataclass
class MigrationAdvisory:
    """Advisory report comparing manifests against user config.

    Attributes:
        warnings: Breaking/rename issues requiring user action
        suggestions: New options the user might want to configure
        from_version: Version user is upgrading from
        to_version: Version user is upgrading to
        stale_handler_keys: ``handlers.<event>.<key>`` entries the registry
            does not know for that event (Plan 00362). Not version-gated:
            a manifest can only describe the release that made a change,
            while a stale key is stale against the code that is installed.
    """

    warnings: list[AdvisoryWarning]
    suggestions: list[AdvisorySuggestion]
    from_version: str
    to_version: str
    stale_handler_keys: list[HandlerKeyFinding] = field(default_factory=list)

    @property
    def has_warnings(self) -> bool:
        """Whether anything needs the user's attention (not merely their interest)."""
        return bool(self.warnings or self.stale_handler_keys)


# ---------------------------------------------------------------------------
# Version utilities
# ---------------------------------------------------------------------------


def _parse_version(version: str) -> tuple[int, ...]:
    """Parse a version string into a sortable tuple.

    Args:
        version: Version string like '2.10.1' or 'v2.10.1'

    Returns:
        Tuple of ints like (2, 10, 1) for numeric comparison

    Raises:
        ValueError: If version string is not parseable
    """
    return parse_version_tuple(version)


# ---------------------------------------------------------------------------
# Manifest path resolution
# ---------------------------------------------------------------------------


def _default_manifests_dir() -> Path:
    """Return default path to config-changes manifest directory.

    Resolves relative to this module file: 4 levels up = project root,
    then CLAUDE/UPGRADES/config-changes/.

    Works for both self-install mode and normal installations.
    """
    # install/ → claude_code_hooks_daemon/ → src/ → project_root
    project_root = Path(__file__).parent.parent.parent.parent
    return project_root / _MANIFESTS_SUBPATH


def unreleased_manifests_dir(manifests_dir: Path) -> Path:
    """Return the UNRELEASED staging twin of a released manifest directory.

    ``CLAUDE/UPGRADES/config-changes`` stages at
    ``CLAUDE/UPGRADES/UNRELEASED/config-changes``; the rule is the same for a
    test override, so an override carries its own staging directory.
    """
    return manifests_dir.parent / _UNRELEASED_DIRNAME / manifests_dir.name


def _manifest_dirs(base_dir: Path, include_unreleased: bool | None) -> list[Path]:
    """The directories a loader reads: the released one, plus staging when due.

    Plan 00291 Task 2.3: ``include_unreleased`` left as ``None`` means "ask the
    install stamp" -- a branch install is ahead of the last release, so the
    manifests it is ahead on are the staged ones. A release install never
    sees them.
    """
    if include_unreleased is None:
        include_unreleased = is_branch_install()
    dirs = [base_dir]
    if include_unreleased:
        dirs.append(unreleased_manifests_dir(base_dir))
    return [d for d in dirs if d.exists()]


def _manifest_files(base_dir: Path, include_unreleased: bool | None) -> list[tuple[str, Path]]:
    """Every ``v{X.Y.Z}.yaml`` in the directories a loader reads, as (version, path)."""
    found: list[tuple[str, Path]] = []
    for directory in _manifest_dirs(base_dir, include_unreleased):
        for yaml_file in directory.glob(f"{_MANIFEST_PREFIX}*{_MANIFEST_SUFFIX}"):
            version_str = yaml_file.stem[len(_MANIFEST_PREFIX) :]
            if not _VERSION_PATTERN.match(version_str):
                continue
            found.append((version_str, yaml_file))
    return found


# ---------------------------------------------------------------------------
# Public API — Manifest loading
# ---------------------------------------------------------------------------


def load_manifest(
    version: str,
    manifests_dir: Path | None = None,
) -> ConfigMigrationManifest | None:
    """Load a single version manifest from disk.

    Args:
        version: Version string like '2.12.0'
        manifests_dir: Override default manifest directory (for testing)

    Returns:
        Parsed ConfigMigrationManifest, or None if no manifest exists for
        this version
    """
    base_dir = manifests_dir if manifests_dir is not None else _default_manifests_dir()
    manifest_path = base_dir / f"{_MANIFEST_PREFIX}{version}{_MANIFEST_SUFFIX}"

    if not manifest_path.exists():
        return None

    with manifest_path.open() as f:
        data: dict[str, Any] = yaml.safe_load(f)

    return ConfigMigrationManifest.from_dict(data)


def load_manifests_between(
    from_version: str,
    to_version: str,
    manifests_dir: Path | None = None,
    include_unreleased: bool | None = None,
) -> list[ConfigMigrationManifest]:
    """Load all manifests for versions strictly after from_version up to to_version.

    The range is (from_version, to_version] — from_version is excluded,
    to_version is included.

    Args:
        from_version: Start of range (exclusive) — the version being upgraded from
        to_version: End of range (inclusive) — the version being upgraded to
        manifests_dir: Override default manifest directory (for testing)
        include_unreleased: Also read the UNRELEASED staging directory. ``None``
            (the default) includes it exactly when the running install is a
            branch install.

    Returns:
        List of manifests sorted by version (oldest first)

    Raises:
        ValueError: If from_version > to_version
    """
    from_v = _parse_version(from_version)
    to_v = _parse_version(to_version)

    if from_v > to_v:
        raise ValueError(f"from_version ({from_version}) must be <= to_version ({to_version})")

    if from_v == to_v:
        return []

    base_dir = manifests_dir if manifests_dir is not None else _default_manifests_dir()

    manifests: list[ConfigMigrationManifest] = []

    for version_str, yaml_file in _manifest_files(base_dir, include_unreleased):
        v = _parse_version(version_str)

        if from_v < v <= to_v:
            with yaml_file.open() as f:
                data: dict[str, Any] = yaml.safe_load(f)
            manifests.append(ConfigMigrationManifest.from_dict(data))

    manifests.sort(key=lambda m: _parse_version(m.version))
    return manifests


# ---------------------------------------------------------------------------
# Public API — Advisory generation
# ---------------------------------------------------------------------------


def _key_present_in_config(key: str, config: dict[str, Any]) -> bool:
    """Check whether a dotted key path exists in the config dict.

    For example, 'handlers.post_tool_use.lint_on_edit' navigates
    config['handlers']['post_tool_use']['lint_on_edit'].

    Args:
        key: Dotted key path like 'handlers.post_tool_use.lint_on_edit'
        config: User config dictionary

    Returns:
        True if the key path resolves to an existing value
    """
    parts = key.split(_KEY_SEPARATOR)
    current: Any = config
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return False
        current = current[part]
    return True


def _get_value_at_key(key: str, config: dict[str, Any]) -> Any:
    """Return the value at a dotted key path, or UNSET if absent.

    Distinct from _key_present_in_config because a default-flip advisory must
    compare the client's *value* against a recommended value — and a present
    key holding ``false``/``null`` must be distinguishable from an absent key.
    """
    parts = key.split(_KEY_SEPARATOR)
    current: Any = config
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return UNSET
        current = current[part]
    return current


def _changed_suggestion(
    changed: ConfigChangeEntry, version: str, recommended_value: Any, current_value: Any
) -> AdvisorySuggestion:
    """The suggestion a ``changed`` entry makes to a config holding ``current_value``."""
    return AdvisorySuggestion(
        key=changed.key,
        description=changed.description,
        version=version,
        example_yaml=changed.example_yaml,
        recommended=changed.recommended,
        dormant=changed.dormant,
        recommended_value=recommended_value,
        current_value=current_value,
        migration_note=changed.migration_note,
    )


def _removals(manifests: list[ConfigMigrationManifest]) -> dict[str, int]:
    """Each key a manifest removes, with the place of the last one that does."""
    return {
        removed.key: place
        for place, manifest in enumerate(manifests)
        for removed in manifest.config_changes.removed
    }


def _is_removed_after(key: str, place: int, removals: dict[str, int]) -> bool:
    """True when a manifest behind ``place`` removes ``key`` or a key above it."""
    parts = key.split(_KEY_SEPARATOR)
    return any(
        removals.get(_KEY_SEPARATOR.join(parts[:length]), place) > place
        for length in range(1, len(parts) + 1)
    )


def generate_migration_advisory(
    from_version: str,
    to_version: str,
    user_config_path: Path,
    manifests_dir: Path | None = None,
    include_unreleased: bool | None = None,
    pin_is_replaced: bool = False,
) -> MigrationAdvisory:
    """Generate a config migration advisory for the given version range.

    Loads all manifests between from_version and to_version, then compares
    against the user's actual config to:
    - Warn about renamed/removed keys still present in user config
    - Suggest new options not yet configured by the user

    Args:
        from_version: Version user is upgrading from (excluded from range)
        to_version: Version user is upgrading to (included in range)
        user_config_path: Path to user's hooks-daemon.yaml
        manifests_dir: Override default manifest directory (for testing)
        include_unreleased: Passed through to :func:`load_manifests_between`.
        pin_is_replaced: The caller is about to record a new
            ``daemon.expected_version``, so the one in the config judges nothing.

    Returns:
        MigrationAdvisory with warnings and suggestions
    """
    with user_config_path.open() as f:
        user_config: dict[str, Any] = yaml.safe_load(f) or {}

    manifests = load_manifests_between(
        from_version,
        to_version,
        manifests_dir=manifests_dir,
        include_unreleased=include_unreleased,
    )

    warnings: list[AdvisoryWarning] = []
    suggestions: list[AdvisorySuggestion] = []

    removals = _removals(manifests)
    for place, manifest in enumerate(manifests):
        # Renamed keys: warn if user still has the old key
        for renamed in manifest.config_changes.renamed:
            if _key_present_in_config(renamed.old_key, user_config):
                warnings.append(
                    AdvisoryWarning(
                        key=renamed.old_key,
                        message=f"Renamed to {renamed.new_key}",
                        version=manifest.version,
                        migration_note=renamed.migration_note,
                    )
                )

        # Added keys: suggest if user doesn't have them yet
        # A handler a later release retired, relocated or moved to another event is not
        # recommended: the manifest is history, the registry is the present. The same
        # holds for a key that a later manifest of the range removes.
        for added in manifest.config_changes.added:
            if handler_key_is_gone(added.key) or _is_removed_after(added.key, place, removals):
                continue
            if not _key_present_in_config(added.key, user_config):
                suggestions.append(
                    AdvisorySuggestion(
                        key=added.key,
                        description=added.description,
                        version=manifest.version,
                        example_yaml=added.example_yaml,
                        recommended=added.recommended,
                        dormant=added.dormant,
                        recommended_value=added.recommended_value,
                        current_value=UNSET,
                        migration_note=added.migration_note,
                    )
                )

        # Changed keys (default flips): promote when the client's current value
        # differs from the recommended value. Covers BOTH a client who never set
        # the key (silently inherits the new default) and one who explicitly
        # holds the old value. Entries without a recommended_value are
        # documentation-only and produce no suggestion. An only_if_set entry
        # skips the absent-key case: its default already matches, so only an
        # explicit override is worth a nudge. An entry with a maximum (a new
        # upper bound) tells only a config holding a larger number.
        for changed in manifest.config_changes.changed:
            if handler_key_is_gone(changed.key) or _is_removed_after(changed.key, place, removals):
                continue
            current_value = _get_value_at_key(changed.key, user_config)
            if changed.maximum is not None:
                if _exceeds(current_value, changed.maximum):
                    suggestions.append(
                        _changed_suggestion(
                            changed, manifest.version, changed.maximum, current_value
                        )
                    )
                continue
            if changed.recommended_value is UNSET:
                continue
            if changed.only_if_set and current_value is UNSET:
                continue
            if current_value != changed.recommended_value:
                suggestions.append(
                    _changed_suggestion(
                        changed, manifest.version, changed.recommended_value, current_value
                    )
                )

    pin = None if pin_is_replaced else pin_of(user_config)
    return MigrationAdvisory(
        warnings=warnings,
        suggestions=[
            replace(entry, upgrade_first=upgrade_first(pin, entry.key, since=entry.version))
            for entry in suggestions
        ],
        from_version=from_version,
        to_version=to_version,
        stale_handler_keys=audit_handler_keys(user_config),
    )


# ---------------------------------------------------------------------------
# Public API — Formatting
# ---------------------------------------------------------------------------


def list_known_versions(
    manifests_dir: Path | None = None,
    include_unreleased: bool | None = None,
) -> list[str]:
    """Return sorted list of versions that have manifest files.

    Args:
        manifests_dir: Override default manifest directory (for testing)
        include_unreleased: Also list the UNRELEASED staging directory; ``None``
            asks the install stamp, as in :func:`load_manifests_between`.

    Returns:
        Sorted list of version strings (oldest first)
    """
    base_dir = manifests_dir if manifests_dir is not None else _default_manifests_dir()

    versions = [version for version, _ in _manifest_files(base_dir, include_unreleased)]
    versions.sort(key=_parse_version)
    return versions


def format_advisory_for_llm(advisory: MigrationAdvisory) -> str:
    """Format a MigrationAdvisory as structured text for LLM consumption.

    Output sections:
    - Header with version range
    - ⚠️  Action Required: renamed/removed keys still in user config
    - 💡 New Options Available: new options not yet configured
    - ✅ No Changes Needed: when no warnings or suggestions

    Args:
        advisory: MigrationAdvisory to format

    Returns:
        Multi-line string suitable for display or LLM context injection
    """
    lines: list[str] = []
    lines.append(f"Config Migration Advisory: v{advisory.from_version} → v{advisory.to_version}")
    lines.append("")

    if not advisory.has_warnings and not advisory.suggestions:
        lines.append(_LABEL_NO_CHANGES)
        lines.append("")
        lines.append("Your config is up to date for this version range.")
        lines.append("")
        lines.append(f"See {_HANDLER_REFERENCE_DOC} for full option details.")
        return "\n".join(lines)

    if advisory.stale_handler_keys:
        stale_count = len(advisory.stale_handler_keys)
        key_word = "key" if stale_count == 1 else "keys"
        lines.append(f"{_LABEL_STALE_HANDLER_KEYS} ({stale_count} {key_word})")
        lines.append("")
        lines.append("  These handlers: entries do nothing on the installed version:")
        for finding in advisory.stale_handler_keys:
            lines.append(f"    - {finding.message}")
        lines.append("")

    if advisory.warnings:
        issue_count = len(advisory.warnings)
        issue_word = "issue" if issue_count == 1 else "issues"
        lines.append(f"{_LABEL_ACTION_REQUIRED} ({issue_count} {issue_word})")
        lines.append("")
        for w in advisory.warnings:
            lines.append("  Your config references a renamed key:")
            lines.append(f"    {w.key} → (since v{w.version})")
            lines.append(f"    {w.message}")
            if w.migration_note:
                lines.append(f"    Update: {w.migration_note}")
        lines.append("")

    recommended = [s for s in advisory.suggestions if s.recommended]
    informational = [s for s in advisory.suggestions if not s.recommended]

    if recommended:
        lines.append(_LABEL_RECOMMENDED)
        lines.append("")
        for s in recommended:
            _append_suggestion_lines(lines, s, show_recommended_value=True)
        lines.append("")

    if informational:
        lines.append(
            f"{_LABEL_NEW_OPTIONS} (since v{advisory.from_version} → v{advisory.to_version})"
        )
        lines.append("")
        for s in informational:
            _append_suggestion_lines(lines, s, show_recommended_value=False)
        lines.append("")

    lines.append(f"See {_HANDLER_REFERENCE_DOC} for full option details.")
    return "\n".join(lines)


def format_advisory_summary(advisory: MigrationAdvisory, report_path: Path) -> str:
    """The bounded stdout form of an advisory (Plan 00329).

    Keeps every ACTIONABLE line inline — stale keys, renamed keys still in use,
    and each recommended key with its recommended and current value — and
    replaces the descriptions, notes, examples and the whole informational
    section with a count plus the path of the full advisory. Bounded by
    ``SUMMARY_MAX_BYTES``; past that the item list is cut with a line naming
    how many more the file holds.
    """
    head = [
        f"Config Migration Advisory: v{advisory.from_version} → v{advisory.to_version}",
        "",
        f"Full advisory (every description, note and example): {report_path}",
    ]
    items: list[str] = []
    if advisory.stale_handler_keys:
        stale_count = len(advisory.stale_handler_keys)
        items.append(f"{_LABEL_STALE_HANDLER_KEYS} ({stale_count} {_plural(stale_count, 'key')})")
        items.extend(f"  - {finding.message}" for finding in advisory.stale_handler_keys)
    if advisory.warnings:
        issue_count = len(advisory.warnings)
        items.append(f"{_LABEL_ACTION_REQUIRED} ({issue_count} {_plural(issue_count, 'issue')})")
        items.extend(
            f"  - {w.key} → renamed since v{w.version}: {w.message}" for w in advisory.warnings
        )
    recommended = [s for s in advisory.suggestions if s.recommended]
    informational = [s for s in advisory.suggestions if not s.recommended]
    if recommended:
        items.append(f"{_LABEL_RECOMMENDED} ({len(recommended)})")
        items.extend(_recommended_summary_line(s) for s in recommended)
    tail = [
        f"{_LABEL_NEW_OPTIONS}: {len(informational)} informational "
        f"{_plural(len(informational), 'option')}, listed with examples in the full advisory.",
        f"See {_HANDLER_REFERENCE_DOC} for full option details.",
    ]
    return bound_summary(
        head=head,
        items=items,
        tail=tail,
        max_bytes=SUMMARY_MAX_BYTES,
        overflow=lambda n: f"  ... {n} more lines, all in {report_path.name}",
    )


def _recommended_summary_line(suggestion: AdvisorySuggestion) -> str:
    line = f"  - v{suggestion.version}: {suggestion.key}"
    if suggestion.recommended_value is not UNSET:
        line += (
            f" = {_format_config_value(suggestion.recommended_value)}"
            f"  (your config: {_format_config_value(suggestion.current_value)})"
        )
    if suggestion.upgrade_first:
        line += f" — {suggestion.upgrade_first}"
    if suggestion.migration_note:
        line += " — has a migration Note; read it in the full advisory before enabling"
    return line


def _plural(count: int, singular: str) -> str:
    return singular if count == 1 else f"{singular}s"


def _format_config_value(value: Any) -> str:
    """Render a config value for advisory display (YAML-style booleans)."""
    if value is UNSET:
        return _VALUE_NOT_SET
    if value is True:
        return _BOOL_TRUE
    if value is False:
        return _BOOL_FALSE
    return str(value)


def _append_suggestion_lines(
    lines: list[str],
    suggestion: AdvisorySuggestion,
    *,
    show_recommended_value: bool,
) -> None:
    """Append the formatted lines for a single suggestion to ``lines``."""
    lines.append(f"  v{suggestion.version}: {suggestion.key}")
    lines.append(f"    {suggestion.description}")
    if suggestion.upgrade_first:
        lines.append(f"    ⚠️  {suggestion.upgrade_first}")
    if show_recommended_value and suggestion.recommended_value is not UNSET:
        lines.append(
            f"    Recommended: {suggestion.key.split(_KEY_SEPARATOR)[-1]} = "
            f"{_format_config_value(suggestion.recommended_value)}  "
            f"(your config: {_format_config_value(suggestion.current_value)})"
        )
    if suggestion.migration_note:
        lines.append(f"    Note: {suggestion.migration_note}")
    if suggestion.example_yaml:
        example_line = suggestion.example_yaml.strip().replace("\n", "\n    ")
        lines.append(f"    Example: {example_line}")
