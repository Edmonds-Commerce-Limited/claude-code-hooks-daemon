"""What to say about a config text and the release it pins (Plan 00645).

:mod:`claude_code_hooks_daemon.config.pin_check` judges a parsed config against
a given pin. This takes the text of a ``hooks-daemon.yaml``, reads the pin from
that same text, and words the result once for every place that reports it.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Any, Final

import yaml

from claude_code_hooks_daemon.config.pin_check import (
    PinCheckResult,
    PinFinding,
    check_against_pin,
)
from claude_code_hooks_daemon.config.yaml_loading import safe_load_yaml
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue

logger = logging.getLogger(__name__)

_DAEMON_KEY: Final[str] = "daemon"
_PIN_KEY: Final[str] = "expected_version"
#: Findings named one by one; the rest are counted.
MOST_NAMED: Final[int] = 10


class PinState(Enum):
    """Whether the config could be judged against its pin."""

    #: Not a YAML mapping.
    UNREADABLE = "unreadable"
    #: ``daemon.expected_version`` is absent, so there is nothing to judge against.
    NO_PIN = "no-pin"
    #: What the pinned release accepts is not known here.
    UNJUDGED = "unjudged"
    JUDGED = "judged"


@dataclass(frozen=True)
class PinReport:
    """One config text against its own pin; findings only when ``JUDGED``."""

    state: PinState
    pin: str | None = None
    fatal: tuple[PinFinding, ...] = ()
    degraded: tuple[PinFinding, ...] = ()
    ignored: tuple[PinFinding, ...] = ()

    @property
    def findings(self) -> tuple[PinFinding, ...]:
        """Every finding, the ones that stop the pinned daemon first."""
        return self.fatal + self.degraded + self.ignored


def report_on(text: str) -> PinReport:
    """Judge the config ``text`` against the ``daemon.expected_version`` in it."""
    config = _parsed(text)
    if config is None:
        return PinReport(PinState.UNREADABLE)
    pin = pin_of(config)
    if pin is None:
        return PinReport(PinState.NO_PIN)
    checked = _checked(config, pin)
    if not checked.judgeable:
        return PinReport(PinState.UNJUDGED, pin)
    return PinReport(
        PinState.JUDGED,
        pin,
        fatal=checked.fatal,
        degraded=checked.degraded,
        ignored=checked.ignored,
    )


def pin_of(config: Mapping[str, Any]) -> str | None:
    """The release ``daemon.expected_version`` names in a parsed config, else None."""
    daemon = config.get(_DAEMON_KEY)
    value = daemon.get(_PIN_KEY) if isinstance(daemon, Mapping) else None
    return None if value is None else str(value)


def ahead_lines(report: PinReport) -> list[str]:
    """The notice for a config the pinned daemon does not start with; empty otherwise."""
    if not report.fatal:
        return []
    return [
        f"The config is ahead of `daemon.expected_version: {report.pin}`: the daemon of that "
        "release does not start with:",
        listed(report.fatal),
        "Take these keys out of .claude/hooks-daemon.yaml, or upgrade the project's daemon "
        "(the hooks-daemon skill, args `upgrade`), which moves expected_version.",
    ]


def note_lines(
    pin: str | None, degraded: Sequence[PinFinding], ignored: Sequence[PinFinding]
) -> list[str]:
    """What the pinned daemon does with the keys it starts with but does not know."""
    lines: list[str] = []
    if degraded:
        lines.append(
            f"The daemon of the pinned release {pin} starts in degraded mode with:\n"
            f"{listed(degraded)}"
        )
    if ignored:
        lines.append(f"These keys have no effect in the pinned release {pin}:\n{listed(ignored)}")
    return lines


def status_lines(report: PinReport) -> list[str]:
    """The whole judgement in words, for a command that was asked for it."""
    if report.state is PinState.UNREADABLE:
        return ["The config is not a YAML mapping, so it is not judged."]
    if report.state is PinState.NO_PIN:
        return ["The config has no `daemon.expected_version`, so there is no pin to judge it by."]
    if report.state is PinState.UNJUDGED:
        return [
            f"This daemon does not know what release {report.pin} accepts, so the config is "
            "not judged against it."
        ]
    first = ahead_lines(report) or [
        f"The daemon of the pinned release {report.pin} starts with this config."
    ]
    return first + note_lines(report.pin, report.degraded, report.ignored)


def listed(findings: Sequence[PinFinding]) -> str:
    """The findings one to a line, the ones past ``MOST_NAMED`` counted."""
    lines = [f"  - {finding.path}: {finding.detail}" for finding in findings[:MOST_NAMED]]
    rest = len(findings) - MOST_NAMED
    if rest > 0:
        lines.append(f"  - and {rest} more")
    return "\n".join(lines)


def _parsed(text: str) -> Mapping[str, Any] | None:
    """The config as a mapping, or None when it is not one."""
    try:
        config = safe_load_yaml(text)
    except (yaml.YAMLError, RecursionError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="a config that is not readable YAML is reported as UNREADABLE",
            level=logging.DEBUG,
        )
        config = None
    return config if isinstance(config, Mapping) else None


def _checked(config: Mapping[str, Any], pin: str) -> PinCheckResult:
    """The config against ``pin``; one that is no release number is not judged."""
    try:
        return check_against_pin(config, pin)
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason="a pin that is not a release number is reported as UNJUDGED",
            level=logging.DEBUG,
        )
    return PinCheckResult(pin=pin, judgeable=False, findings=())
