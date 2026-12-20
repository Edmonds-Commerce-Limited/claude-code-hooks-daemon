"""The daemon writes no log file, so nothing may name one (GitHub #999, option C).

Logs live in the daemon's in-memory buffer, read with ``hooks-daemon logs``. A
helper computed a ``daemon-<host>.log`` path that no handler ever wrote, and the
docs sent a seat whose CLI was refused to read that file: it found nothing. The
durable record of a deny's cause is ``verdicts.jsonl``.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from claude_code_hooks_daemon.constants.paths import DaemonPath
from claude_code_hooks_daemon.daemon import paths

_REPO = Path(__file__).resolve().parents[3]
_DEAD_LOG = re.compile(
    r"daemon-(?:\{hostname\}|\{host\}|\*|laptop|wt)\.log"
    r"|/daemon\.log"
    r"|log\s*\|\s*`[^`]*daemon-\{host\}\.\*`"
    r"|CLAUDE_HOOKS_LOG_PATH"
)
_SHIPPED_DOCS = (
    "CLAUDE/UPGRADES/README.md",
    "CLAUDE/UPGRADES/upgrade-template/README.md",
    "CLAUDE/development/CLIENT-MODE-TESTING.md",
    "docs/guides/CONFIGURATION.md",
    "docs/guides/TROUBLESHOOTING.md",
    "CLAUDE/AgentTeam.md",
    "CLAUDE/core/Worktree.core.md",
    "src/claude_code_hooks_daemon/install/templates/core/Worktree.core.md",
    "src/claude_code_hooks_daemon/skills/hooks-daemon/references/troubleshooting.md",
    ".claude/skills/hooks-daemon/references/troubleshooting.md",
)


def test_no_helper_computes_a_log_file_path() -> None:
    assert not hasattr(paths, "get_log_path")


@pytest.mark.parametrize("name", ["LOG_FILE_PATTERN", "ERROR_LOG_FILE"])
def test_no_constant_names_a_log_file(name: str) -> None:
    assert not hasattr(DaemonPath, name)


@pytest.mark.parametrize("doc", _SHIPPED_DOCS)
def test_no_doc_names_the_log_file_nothing_writes(doc: str) -> None:
    found = [
        number
        for number, line in enumerate((_REPO / doc).read_text().splitlines(), 1)
        if _DEAD_LOG.search(line)
    ]
    assert found == [], f"{doc} names a daemon log file at lines {found}"
