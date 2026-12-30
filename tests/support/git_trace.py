"""What git's own trace (``GIT_TRACE``) says about the upkeep a command started."""

from __future__ import annotations

import subprocess
from pathlib import Path

from claude_code_hooks_daemon.constants.timeout import Timeout

_UPKEEP = ("maintenance run", "gc --auto")


def upkeep_in(trace: Path, command: str) -> list[str]:
    """The lines of ``trace`` that start git's upkeep; ``command`` must have been traced."""
    lines = trace.read_text(encoding="utf-8").splitlines()
    assert any(f"git {command}" in line for line in lines), f"no git {command} in {trace}"
    return [line for line in lines if any(word in line for word in _UPKEEP)]


def git_version() -> str:
    """The version of the git on PATH, for a message."""
    return subprocess.run(
        ["git", "--version"], capture_output=True, text=True, check=True, timeout=Timeout.GIT_COMMIT
    ).stdout.strip()
