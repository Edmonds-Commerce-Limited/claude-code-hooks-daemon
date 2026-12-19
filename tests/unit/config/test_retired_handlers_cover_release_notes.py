"""Issue #900: every handler the release notes call removed is a retired name.

A handler removal is the daemon's decision, so a client config that still has
its block must not put the daemon in degraded mode. The release notes are where
removals are announced; this test reads them and requires each handler they
name as removed or retired to be a key of ``RETIRED_HANDLERS``.
"""

from __future__ import annotations

import re
from pathlib import Path

from claude_code_hooks_daemon.config.validator import ConfigValidator
from claude_code_hooks_daemon.constants.handlers import RETIRED_HANDLERS
from claude_code_hooks_daemon.handlers.registry import iter_builtin_handler_classes

RELEASES_DIR = Path(__file__).resolve().parents[3] / "RELEASES"

#: A bullet whose bold lead (or whole line) is "<name> ... handler|segment removed|retired".
_BULLET_HEAD = re.compile(r"^\s*[-*] (?:\*\*)?(.*?)(?:\*\*|$)")
_REMOVAL = re.compile(r"\b(removed|retired)\b", re.IGNORECASE)
_HANDLER_WORD = re.compile(r"handler|segment", re.IGNORECASE)
_BACKTICKED = re.compile(r"`([a-z][a-z0-9_]+)`")


def _names_released_as_removed() -> dict[str, str]:
    """Backticked names in removal bullet headlines, mapped to where they were read."""
    live = {ref.config_key for ref in iter_builtin_handler_classes()}
    found: dict[str, str] = {}
    for notes in sorted(RELEASES_DIR.glob("v*.md")):
        for number, line in enumerate(notes.read_text(encoding="utf-8").splitlines(), start=1):
            head = _BULLET_HEAD.match(line)
            if not head or not _REMOVAL.search(head.group(1)):
                continue
            if not _HANDLER_WORD.search(head.group(1)):
                continue
            for name in _BACKTICKED.findall(head.group(1)):
                if name not in live:
                    found.setdefault(name, f"{notes.name}:{number}")
    return found


def test_the_release_notes_scan_finds_the_known_removals() -> None:
    names = _names_released_as_removed()

    assert "thinking_mode" in names, "the scan no longer understands the notes' format"


def test_every_handler_the_release_notes_remove_is_retired() -> None:
    missing = {
        name: where
        for name, where in _names_released_as_removed().items()
        if name not in RETIRED_HANDLERS
    }

    assert not missing, f"removed in the release notes but not in RETIRED_HANDLERS: {missing}"


def test_a_leftover_thinking_mode_block_is_not_an_unknown_handler_error() -> None:
    config = {
        "version": "2.0",
        "daemon": {"log_level": "INFO", "idle_timeout_seconds": 600},
        "handlers": {"status_line": {"thinking_mode": {"enabled": True}}},
    }

    ConfigValidator.validate_and_raise(config)
