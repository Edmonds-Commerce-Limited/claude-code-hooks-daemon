"""Every scratch path the project tells an agent to write names a time-limit folder (Plan 00665 DESIGN-scratch-ttl.md).

Once an entry outside ``ttl-1m/``, ``ttl-5m/``, ``ttl-60m/`` or ``ttl-24h/`` is refused at write
time, a doc or guidance string that still names ``untracked/scratch/<something>`` sends agents
straight into the refusal. The docs move in the same release as the guard; this test holds them.
A bare mention of the root (``untracked/scratch/`` followed by nothing) is a name, not a path, and
is allowed. Plan folders are history and are not shipped guidance.
"""

from __future__ import annotations

import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[3]

_SCANNED = (
    ("CLAUDE", "*.md"),
    ("docs", "*.md"),
    (".claude/agents", "*.md"),
    (".claude/skills", "*.md"),
    ("src/claude_code_hooks_daemon", "*.md"),
    ("src/claude_code_hooks_daemon", "*.py"),
    ("src/claude_code_hooks_daemon/install/templates", "*"),
    ("scripts", "*"),
    ("bin", "*"),
)
_NOT_GUIDANCE = ("CLAUDE/Plan/", "CLAUDE/Routine/", "/tests/fixtures/")

_A_SCRATCH_PATH = re.compile(r"untracked/scratch/(?P<rest>[^\s`'\")\]]+)")
_A_TTL_FOLDER = re.compile(r"ttl-(?:1m|5m|60m|24h)/")


def _guidance_files() -> list[Path]:
    found: set[Path] = set()
    for base, pattern in _SCANNED:
        root = _REPO / base
        if root.is_dir():
            found.update(root.rglob(pattern))
    return sorted(
        path
        for path in found
        if path.is_file()
        and "__pycache__" not in path.parts
        and not any(part in path.relative_to(_REPO).as_posix() for part in _NOT_GUIDANCE)
    )


def _offenders() -> list[str]:
    offenders: list[str] = []
    for path in _guidance_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            for match in _A_SCRATCH_PATH.finditer(line):
                if not _A_TTL_FOLDER.match(match.group("rest")):
                    offenders.append(
                        f"{path.relative_to(_REPO).as_posix()}:{number}: "
                        f"untracked/scratch/{match.group('rest')}"
                    )
    return offenders


def test_the_scan_reads_the_shipped_guidance() -> None:
    names = {path.relative_to(_REPO).as_posix() for path in _guidance_files()}

    assert "CLAUDE/QA.md" in names
    assert not any(name.startswith("CLAUDE/Plan/") for name in names)


def test_no_shipped_guidance_names_a_scratch_path_outside_a_ttl_folder() -> None:
    offenders = _offenders()

    assert offenders == [], f"{len(offenders)} scratch paths name no ttl folder:\n" + "\n".join(
        offenders[:40]
    )
