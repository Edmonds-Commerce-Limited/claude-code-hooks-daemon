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


_HEADING = re.compile(r"^#{2,4} ")
_REMOVED_HEADING = re.compile(r"^### Removed\b")
_BULLET = re.compile(r"^\s*[-*] ")

#: Backticked names in a removal bullet that are not handler config keys.
_NOT_HANDLER_KEYS = {
    "command_redirection": "a handler OPTION removed in v3.0.0, not a handler",
    "stale_file_days": "a `daemon.*` config item named beside a handler in v2.28.0",
}


_HANDLER_ONLY = re.compile(r"handler", re.IGNORECASE)


def _names_released_as_removed(releases_dir: Path = RELEASES_DIR) -> dict[str, str]:
    """Names the release notes announce as removed handlers, mapped to where they were read.

    Three shapes count: a bullet whose headline says a handler or segment was
    removed or retired, any handler-related bullet under a ``### Removed``
    heading, and any bullet, under any heading, whose line says "removed" or
    "retired" and "handler" (the lead is not always bold or worded the same way).
    """
    live = {ref.config_key for ref in iter_builtin_handler_classes()}
    found: dict[str, str] = {}
    for notes in sorted(releases_dir.glob("v*.md")):
        in_removed = False
        for number, line in enumerate(notes.read_text(encoding="utf-8").splitlines(), start=1):
            if _HEADING.match(line):
                in_removed = bool(_REMOVED_HEADING.match(line))
            head = _BULLET_HEAD.match(line)
            headline_says_removed = bool(
                head and _REMOVAL.search(head.group(1)) and _HANDLER_WORD.search(head.group(1))
            )
            is_bullet = bool(_BULLET.match(line))
            under_removed = in_removed and is_bullet and bool(_HANDLER_WORD.search(line))
            line_says_removed = (
                is_bullet and bool(_REMOVAL.search(line)) and bool(_HANDLER_ONLY.search(line))
            )
            if not (headline_says_removed or under_removed or line_says_removed):
                continue
            searched = (head.group(1) if headline_says_removed and head else "") + line
            for name in _BACKTICKED.findall(searched):
                if "_" in name and name not in live and name not in _NOT_HANDLER_KEYS:
                    found.setdefault(name, f"{notes.name}:{number}")
    return found


def test_a_removal_bullet_outside_a_removed_heading_is_found(tmp_path: Path) -> None:
    (tmp_path / "v9.9.9.md").write_text(
        "### Changed\n\n- **Removed** the `x_gone_handler` handler, folded into another.\n",
        encoding="utf-8",
    )

    assert _names_released_as_removed(tmp_path) == {"x_gone_handler": "v9.9.9.md:3"}


def test_the_release_notes_scan_finds_the_known_removals() -> None:
    names = _names_released_as_removed()

    assert {"thinking_mode", "workflow_state_pre_compact", "workflow_state_restoration"} <= set(
        names
    ), "the scan no longer understands the notes' format"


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
