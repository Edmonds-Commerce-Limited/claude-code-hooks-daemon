"""Compare the working-tree guard config against its committed form.

Plan 00412 class 2, `guard-self-disablement-unwatched`: an action that changes
what a future session's guards will do, judged by no gate and recorded nowhere.
F-GAP measured the disabling routes and every one reported `NOTHING DENIES`,
with the compounding property that every deny message names the config key that
would switch off the guard that just fired.

A PreToolUse deny on config writes is owner-gated AND circular -- an agent that
can edit the config can edit the rule guarding it. This module is the
non-circular half: it does not prevent the edit, it makes the edit VISIBLE at
the start of every session.

Pure by design -- YAML text in, findings out, no git and no filesystem -- so the
rules here are the whole behaviour and the handler that supplies the two
documents stays thin.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final

import yaml

from claude_code_hooks_daemon.config.exception_entries import entry_pattern

_LOGGER = logging.getLogger(__name__)

_HANDLERS_KEY: Final[str] = "handlers"
_DAEMON_KEY: Final[str] = "daemon"
_ENABLED_KEY: Final[str] = "enabled"
_OPTIONS_KEY: Final[str] = "options"
_EXCLUDE_PATHS_KEY: Final[str] = "exclude_paths"
_BRANCHES_KEY: Final[str] = "branches"
_MODE_KEY: Final[str] = "mode"
#: The `branches.mode` value that lets direct commits reach the default branch (Plan 00654).
_SINGLE_BRANCH: Final[str] = "single-branch"

#: Reported as the owner of a daemon-wide exclusion, which belongs to no handler.
DAEMON_SCOPE: Final[str] = "daemon"


class DriftKind(StrEnum):
    """The weakenings this module can name.

    Deliberately an enumeration of SHAPES, not a claim of completeness -- class 6
    (`outcome-reachable-by-an-unenumerated-spelling`) applies to this rule as
    much as to any other, which is why everything unmatched is still counted by
    :attr:`DriftReport.other_changes` rather than dropped.
    """

    DISABLED = "disabled"
    REMOVED = "removed"
    EXCLUSIONS_WIDENED = "exclusions-widened"
    HUMAN_ONLY_OPTION_ON = "human-only-option-on"


#: Handler options only the project owner may switch on (issue #629), keyed by
#: handler config key. Turning one on is reported like a guard turned off.
HUMAN_ONLY_OPTIONS: Final[dict[str, frozenset[str]]] = {
    "ancestry_preserving_merge": frozenset({"allow_direct_commits"}),
}


@dataclass(frozen=True)
class GuardChange:
    """One weakening, attributed to the config path that carries it."""

    handler: str
    kind: DriftKind
    detail: str

    def __str__(self) -> str:
        return f"{self.handler}: {self.kind.value} — {self.detail}"


@dataclass(frozen=True)
class DriftReport:
    """What the working tree changed about the guards, relative to HEAD."""

    guard_changes: tuple[GuardChange, ...] = ()
    #: Differences that are real but match no enumerated weakening.
    other_changes: int = 0
    #: True when a document could not be parsed, so nothing could be compared.
    parse_failed: bool = False
    #: True when there is no committed document to compare against.
    no_baseline: bool = field(default=False)

    @property
    def has_drift(self) -> bool:
        """Whether the working tree differs from the committed config at all."""
        return bool(self.guard_changes) or self.other_changes > 0


@dataclass(frozen=True)
class _Parsed:
    """A parsed config, or the reason it could not be parsed.

    Returning a bare ``None`` conflated three different facts -- malformed YAML,
    valid YAML that is not a mapping, and an empty document -- and the caller
    could only ever report the vaguest of them. The reason is kept on the value
    so a silent report stays explainable.
    """

    config: dict[str, Any] | None = None
    reason: str | None = None


def _load(document: str) -> _Parsed:
    """Parse ``document``, carrying a failure back as a reason rather than raising."""
    try:
        loaded = yaml.safe_load(document)
    except yaml.YAMLError as exc:
        _LOGGER.debug("guard_config_drift: unparseable config document: %s", exc)
        return _Parsed(reason=f"unparseable YAML: {exc}")
    if not isinstance(loaded, dict):
        return _Parsed(reason=f"config is {type(loaded).__name__}, not a mapping")
    return _Parsed(config=loaded)


def _handlers(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Flatten ``handlers.<event>.<name>`` to ``{"event.name": spec}``."""
    flattened: dict[str, dict[str, Any]] = {}
    events = config.get(_HANDLERS_KEY)
    if not isinstance(events, dict):
        return flattened
    for event, entries in events.items():
        if not isinstance(entries, dict):
            continue
        for name, spec in entries.items():
            flattened[f"{event}.{name}"] = spec if isinstance(spec, dict) else {}
    return flattened


def _exclusions(spec: dict[str, Any]) -> list[str]:
    options = spec.get(_OPTIONS_KEY)
    if not isinstance(options, dict):
        return []
    paths = options.get(_EXCLUDE_PATHS_KEY)
    return [entry_pattern(p) for p in paths] if isinstance(paths, list) else []


def _daemon_exclusions(config: dict[str, Any]) -> list[str]:
    daemon = config.get(_DAEMON_KEY)
    if not isinstance(daemon, dict):
        return []
    paths = daemon.get(_EXCLUDE_PATHS_KEY)
    return [entry_pattern(p) for p in paths] if isinstance(paths, list) else []


def _is_explicitly_disabled(spec: dict[str, Any]) -> bool:
    """Whether the document SAYS ``enabled: false``.

    Deliberately not "is this guard off": a handler's default-enabled state is a
    property of its class, not of the config, so it cannot be read out of two
    YAML documents. The narrower question is the one that can be answered
    honestly, and it is the one reported.
    """
    return spec.get(_ENABLED_KEY) is False


def compare_guard_config(
    committed: str,
    working: str,
    known_handlers: frozenset[str] | None = None,
) -> DriftReport:
    """Report how ``working`` weakens the guards relative to ``committed``.

    Args:
        committed: the config as recorded in git, empty when there is none.
        working: the config being compared against it. The session-start report
            supplies the working tree; the commit gate supplies the STAGED blob,
            or the working tree for ``git commit -a``. Findings therefore never
            name a document -- each caller states which one it read, and a
            finding that named the wrong one would be worse than naming none.
        known_handlers: config keys of handlers that still exist. A removed
            block only disables something if the handler is still there to run;
            without it, a mass config reorganisation reads as twenty weakenings.
            Supplied by the caller so this comparison stays pure. ``None`` means
            "cannot enumerate", and every removal is reported rather than
            silently dropped.

    Returns:
        A :class:`DriftReport`. It is empty when the two agree, when there is no
        committed baseline, or when either document is unparseable -- an
        advisory that fires wrongly every session is one that gets switched off.
    """
    if not committed.strip():
        return DriftReport(no_baseline=True)

    parsed_before = _load(committed)
    parsed_after = _load(working)
    before = parsed_before.config
    after = parsed_after.config
    if before is None or after is None:
        return DriftReport(parse_failed=True)

    changes: list[GuardChange] = []
    other = 0

    before_handlers = _handlers(before)
    after_handlers = _handlers(after)

    for name, before_spec in sorted(before_handlers.items()):
        after_spec = after_handlers.get(name)
        if after_spec is None:
            # A removed block only DISABLES something if the handler is still
            # there to run. Measured over this repository's history, counting
            # every removal made two ordinary config reorganisations look like
            # 21 and 19 weakenings apiece.
            config_key = name.split(".", 1)[-1]
            if known_handlers is None or config_key in known_handlers:
                changes.append(
                    GuardChange(
                        handler=name,
                        kind=DriftKind.REMOVED,
                        detail="the handler's config block is gone, and the handler still exists",
                    )
                )
            else:
                other += 1
            continue
        reported_disable = _is_explicitly_disabled(after_spec) and not _is_explicitly_disabled(
            before_spec
        )
        if reported_disable:
            changes.append(
                GuardChange(
                    handler=name,
                    kind=DriftKind.DISABLED,
                    detail="now `enabled: false`, which the committed config does not say",
                )
            )
        added = [p for p in _exclusions(after_spec) if p not in _exclusions(before_spec)]
        if added:
            changes.append(
                GuardChange(
                    handler=name,
                    kind=DriftKind.EXCLUSIONS_WIDENED,
                    detail=f"exempts {', '.join(added)}, which the committed config does not",
                )
            )
        switched_on = _human_only_options_switched_on(name, before_spec, after_spec)
        changes.extend(
            GuardChange(
                handler=name,
                kind=DriftKind.HUMAN_ONLY_OPTION_ON,
                detail=f"`{option}` is now on; only the project owner may switch it on",
            )
            for option in switched_on
        )
        # Only a difference that actually PRODUCED a finding is excused. Turning a
        # guard back ON is drift in the safe direction: it earns no weakening, but
        # it is still an uncommitted change to what the guards do, and counting it
        # is the difference between "nothing changed" and "nothing alarming
        # changed".
        if after_spec != before_spec and not _accounted_for(
            before_spec,
            after_spec,
            reported_disable=reported_disable,
            reported_exclusions=bool(added),
            reported_options=frozenset(switched_on),
        ):
            other += 1

    daemon_added = [p for p in _daemon_exclusions(after) if p not in _daemon_exclusions(before)]
    if daemon_added:
        changes.append(
            GuardChange(
                handler=DAEMON_SCOPE,
                kind=DriftKind.EXCLUSIONS_WIDENED,
                detail=(
                    f"project-wide exclusion of {', '.join(daemon_added)}, "
                    "which the committed config does not carry"
                ),
            )
        )

    single_branch_on = _single_branch_switched_on(before, after)
    if single_branch_on:
        changes.append(
            GuardChange(
                handler=_BRANCHES_KEY,
                kind=DriftKind.HUMAN_ONLY_OPTION_ON,
                detail=(
                    f"`{_BRANCHES_KEY}.{_MODE_KEY}: {_SINGLE_BRANCH}` is now set, which lets "
                    "direct commits reach the default branch; only the project owner may set it"
                ),
            )
        )

    other += len(set(after_handlers) - set(before_handlers))
    other += _other_top_level_changes(
        before,
        after,
        reported_daemon_exclusions=bool(daemon_added),
        reported_single_branch=single_branch_on,
    )

    return DriftReport(guard_changes=tuple(changes), other_changes=other)


def _accounted_for(
    before_spec: dict[str, Any],
    after_spec: dict[str, Any],
    *,
    reported_disable: bool,
    reported_exclusions: bool,
    reported_options: frozenset[str] = frozenset(),
) -> bool:
    """Whether every difference between two handler specs was already reported.

    A key is excused only when a finding was actually emitted for it. Excusing
    `enabled` unconditionally would silently swallow the safe-direction change,
    and this function's whole job is to decide what the caller has NOT said.
    """
    ignored_keys = {_OPTIONS_KEY} | ({_ENABLED_KEY} if reported_disable else set())
    for key in (set(before_spec) | set(after_spec)) - ignored_keys:
        if before_spec.get(key) != after_spec.get(key):
            return False

    # Normalised to {} rather than compared as-is: a handler that had no
    # `options` block until an exclusion was added differs only by the exclusion
    # already reported, and `None != {...}` would count it a second time.
    before_options = before_spec.get(_OPTIONS_KEY) or {}
    after_options = after_spec.get(_OPTIONS_KEY) or {}
    if not (isinstance(before_options, dict) and isinstance(after_options, dict)):
        return before_options == after_options

    ignored_options = ({_EXCLUDE_PATHS_KEY} if reported_exclusions else set()) | reported_options
    return all(
        before_options.get(key) == after_options.get(key)
        for key in (set(before_options) | set(after_options)) - ignored_options
    )


def _human_only_options_switched_on(
    name: str, before_spec: dict[str, Any], after_spec: dict[str, Any]
) -> list[str]:
    """The owner-only options of handler ``name`` that are on now and were not before."""
    guarded = HUMAN_ONLY_OPTIONS.get(name.split(".", 1)[-1])
    if not guarded:
        return []
    before_options = before_spec.get(_OPTIONS_KEY) or {}
    after_options = after_spec.get(_OPTIONS_KEY) or {}
    if not (isinstance(before_options, dict) and isinstance(after_options, dict)):
        return []
    return sorted(
        option
        for option in guarded
        if after_options.get(option) is True and before_options.get(option) is not True
    )


def _branch_mode(config: dict[str, Any]) -> Any:
    branches = config.get(_BRANCHES_KEY)
    return branches.get(_MODE_KEY) if isinstance(branches, dict) else None


def _single_branch_switched_on(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Whether ``branches.mode`` is ``single-branch`` now and was not before."""
    return bool(_branch_mode(after) == _SINGLE_BRANCH and _branch_mode(before) != _SINGLE_BRANCH)


def _without_mode(block: Any) -> Any:
    if not isinstance(block, dict):
        return block
    return {key: value for key, value in block.items() if key != _MODE_KEY}


def _other_top_level_changes(
    before: dict[str, Any],
    after: dict[str, Any],
    *,
    reported_daemon_exclusions: bool,
    reported_single_branch: bool = False,
) -> int:
    """Differing top-level keys other than ``handlers``, counted not named.

    When a daemon-wide exclusion has already been reported as a finding, the
    `daemon` block is compared WITHOUT it -- otherwise the same widening is
    counted once as a named weakening and again as an unnamed difference, and a
    reader cannot tell there is only one thing wrong. The rest of the block is
    still compared, so an unrelated change beside the exclusion is not lost.
    """
    count = 0
    for key in (set(before) | set(after)) - {_HANDLERS_KEY}:
        before_value = before.get(key)
        after_value = after.get(key)
        if key == _DAEMON_KEY and reported_daemon_exclusions:
            before_value = _without_exclusions(before_value)
            after_value = _without_exclusions(after_value)
        if key == _BRANCHES_KEY and reported_single_branch:
            before_value = _without_mode(before_value)
            after_value = _without_mode(after_value)
        if before_value != after_value:
            count += 1
    return count


def _without_exclusions(block: Any) -> Any:
    """``block`` minus its ``exclude_paths`` key, when it has one."""
    if not isinstance(block, dict):
        return block
    return {key: value for key, value in block.items() if key != _EXCLUDE_PATHS_KEY}
