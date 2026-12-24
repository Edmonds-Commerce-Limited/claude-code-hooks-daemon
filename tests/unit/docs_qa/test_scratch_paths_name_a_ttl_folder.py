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

import pytest

_REPO = Path(__file__).resolve().parents[3]

_SCANNED = (
    (".", "CLAUDE.md"),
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
#: Shipped upgrade notes are history too; this release's callout supersedes their scratch
#: instructions (test_the_callout_supersedes_every_earlier_notes_scratch_instructions). The
#: template and the pending holding area are live.
_NOT_GUIDANCE = ("CLAUDE/Plan/", "CLAUDE/Routine/", "/tests/fixtures/", "CLAUDE/UPGRADES/")
_STILL_GUIDANCE = ("CLAUDE/UPGRADES/upgrade-template/", "CLAUDE/UPGRADES/UNRELEASED/")

#: Also the f-string spelling the handlers build the same text with.
_A_SCRATCH_PATH = re.compile(
    r"(?:untracked/scratch|\{(?:ProjectPath\.)?SCRATCH_DIR\})/(?P<rest>[^\s`'\")\]\\]+)"
)
#: An instruction to write a file in the root, with no name after it: the guard refuses that file.
_A_FILE_IN_THE_ROOT = re.compile(
    r"(?i)(?:\bwrite (?:it|one|them)|\bfile) (?:under|in|to) `?untracked/scratch/`?(?!ttl-)"
)
#: ``scratch new`` refuses a call with no ``--ttl``, so advice that leaves it out fails when followed.
_NEW_WITHOUT_A_LIMIT = re.compile(r"scratch new <name>(?! --ttl)")
#: A named folder, or the placeholder that stands for one of them, alone or with a path below.
_A_TTL_FOLDER = re.compile(r"ttl-(?:1m|5m|60m|24h|<limit>)(?:/|$)")
#: The root itself followed by punctuation or a glob of everything under it: a name, not a path.
_THE_BARE_ROOT = re.compile(r"(?:\*\*|[,;:.])")

_CALLOUT = (
    _REPO / "CLAUDE/UPGRADES/v3/v3.80.17-to-v3.81.0/release-notes/scratch-by-declared-time-limit.md"
)


def _is_guidance(relative: str) -> bool:
    if any(relative.startswith(kept) for kept in _STILL_GUIDANCE):
        return True
    return not any(part in relative for part in _NOT_GUIDANCE)


def _guidance_files() -> list[Path]:
    found: set[Path] = set()
    for base, pattern in _SCANNED:
        root = _REPO / base
        if root.is_dir():
            found.update(root.glob(pattern) if base == "." else root.rglob(pattern))
    return sorted(
        path
        for path in found
        if path.is_file()
        and "__pycache__" not in path.parts
        and _is_guidance(path.relative_to(_REPO).as_posix())
    )


def _offenders() -> list[str]:
    offenders: list[str] = []
    for path in _guidance_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), start=1):
            for match in _A_SCRATCH_PATH.finditer(line):
                rest = match.group("rest")
                if not _A_TTL_FOLDER.match(rest) and not _THE_BARE_ROOT.fullmatch(rest):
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


def test_no_shipped_guidance_sends_a_file_to_the_scratch_root() -> None:
    offenders = [
        f"{path.relative_to(_REPO).as_posix()}:{number}"
        for path in _guidance_files()
        for number, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
        )
        if _A_FILE_IN_THE_ROOT.search(line)
    ]

    assert offenders == []


def test_no_shipped_guidance_gives_scratch_new_without_its_limit() -> None:
    offenders = [
        f"{path.relative_to(_REPO).as_posix()}:{number}"
        for path in _guidance_files()
        for number, line in enumerate(
            path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1
        )
        if _NEW_WITHOUT_A_LIMIT.search(line)
    ]

    assert offenders == []


@pytest.mark.parametrize(
    ("line", "found"),
    [
        ('f"{ProjectPath.SCRATCH_DIR}/out.txt"', "out.txt"),
        ('f"{SCRATCH_DIR}/s-<id>/"', "s-<id>/"),
        ("untracked/scratch/notes.txt", "notes.txt"),
    ],
)
def test_the_scan_sees_both_spellings_of_a_scratch_path(line: str, found: str) -> None:
    match = _A_SCRATCH_PATH.search(line)

    assert match is not None
    assert match.group("rest") == found


@pytest.mark.parametrize(
    ("relative", "scanned"),
    [
        ("CLAUDE/UPGRADES/v3/v3.76.0-to-v3.77.0/release-notes/x.md", False),
        ("CLAUDE/UPGRADES/upgrade-template/README.md", True),
        ("CLAUDE/UPGRADES/UNRELEASED/release-notes/x.md", True),
        ("CLAUDE/QA.md", True),
    ],
)
def test_shipped_notes_are_history_and_the_template_and_holding_area_are_live(
    relative: str, scanned: bool
) -> None:
    assert _is_guidance(relative) is scanned


@pytest.mark.parametrize(
    ("rest", "named"),
    [
        ("ttl-<limit>/<unix>-<name>", True),
        ("ttl-60m/1800000000-x", True),
        ("ttl-60m", True),
        ("ttl-60mx", False),
        (",", True),
        ("**", True),
        ("notes.txt", False),
        ("<session>/<entry>", False),
    ],
)
def test_a_placeholder_folder_and_the_bare_root_are_not_offenders(rest: str, named: bool) -> None:
    accepted = bool(_A_TTL_FOLDER.match(rest)) or bool(_THE_BARE_ROOT.fullmatch(rest))

    assert accepted is named


class TestTheCallout:
    """A seat upgrading across versions reads every older note; this one must override them."""

    @staticmethod
    def _text() -> str:
        assert _CALLOUT.is_file(), f"missing callout {_CALLOUT.relative_to(_REPO)}"
        return _CALLOUT.read_text(encoding="utf-8")

    def test_the_callout_supersedes_every_earlier_notes_scratch_instructions(self) -> None:
        head = "\n".join(self._text().splitlines()[:12])

        assert "supersede" in head
        assert "--ttl-hours" in head
        assert "scratch-sweep-apply" in head
        assert "scratch new <name> --ttl <limit>" in head

    def test_the_callout_names_the_four_limits_and_the_way_back_from_block(self) -> None:
        text = self._text()

        assert "1m, 5m, 60m, 24h" in text
        assert "unowned_entry: advise" in text
        assert "**Audience**: everyone" in text
