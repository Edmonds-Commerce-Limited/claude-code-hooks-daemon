"""Check ``niggle-number-unique`` (Stage 2/3, block; sin D1; Plan 00649 T10a).

A niggles ledger numbers its entries ``N1``, ``N2``, ... in an index table
(``PLAN.md`` in the early ledgers, ``STATUS-INDEX.md`` later). Two clones that
append a niggle at the same time pick the same number, and the union merge on
the plans branch keeps both rows, so nothing else notices. Numbering restarted
across the early ledgers, so the rule is per ledger: within one ledger folder a
niggle number heads at most one index row, and at most one write-up heading
(``### N<n> —`` in ``NIGGLES.md`` or ``PLAN.md``, with an em dash, en dash,
colon or hyphen as the separator). A reopen keeps its number under its own heading shape,
``### N<n> reopened —``, which is not counted, nor is a range heading.
"""

import re
from collections import defaultdict
from typing import Final

from claude_code_hooks_daemon.plan_qa.checks.common import (
    commit_scoped_level,
    commit_touches_plan,
)
from claude_code_hooks_daemon.plan_qa.model import PlanFolder
from claude_code_hooks_daemon.plan_qa.types import CheckContext, CheckSpec, Finding, Level, Stage

CHECK_ID: Final[str] = "niggle-number-unique"
STATEMENT: Final[str] = (
    "A niggles ledger must not number two entries the same. Renumber the newer entry."
)

_REMEDIATION: Final[str] = (
    "Give the newer entry the next free number in this ledger, in its index row and its "
    "write-up heading; a concurrent append on another clone is the usual cause."
)
_LEDGER_MARKER: Final[str] = "-niggles-ledger-"
_INDEX_FILES: Final[tuple[str, ...]] = ("PLAN.md", "STATUS-INDEX.md")
_ROW_NUMBER: Final[re.Pattern[str]] = re.compile(r"^\|\s*N(\d+)\s*\|")
_WRITE_UP_FILES: Final[tuple[str, ...]] = ("NIGGLES.md", "PLAN.md")
# An em dash, en dash, colon or hyphen after the number, but not a range (``N12-N15``,
# ``N12 to N15``), which heads a batch rather than its first number; a ``reopened``
# heading has no separator after the number.
_EN_DASH: Final[str] = chr(0x2013)
_HEADING_NUMBER: Final[re.Pattern[str]] = re.compile(
    rf"^#{{2,4}}\s+N(\d+)\s*[—{_EN_DASH}:-](?!\s*N\d)"
)


def _counts(
    context: CheckContext, folder: PlanFolder, names: tuple[str, ...], pattern: re.Pattern[str]
) -> dict[int, int]:
    tree = context.tree
    counts: dict[int, int] = defaultdict(int)
    if tree is None:
        return counts
    for name in names:
        path = folder.path / name
        if not tree.view.is_file(path):
            continue
        for line in tree.view.read_text(path).splitlines():
            match = pattern.match(line)
            if match is not None:
                counts[int(match.group(1))] += 1
    return counts


def _repeated(context: CheckContext, folder: PlanFolder) -> list[int]:
    """Numbers on two index rows, or under two write-up headings, of one ledger."""
    rows = _counts(context, folder, _INDEX_FILES, _ROW_NUMBER)
    headings = _counts(context, folder, _WRITE_UP_FILES, _HEADING_NUMBER)
    return sorted({n for counts in (rows, headings) for n, count in counts.items() if count > 1})


def _run(context: CheckContext) -> list[Finding]:
    if context.tree is None:
        return []
    findings: list[Finding] = []
    for folder in context.tree.folders:
        if _LEDGER_MARKER not in folder.name:
            continue
        repeated = _repeated(context, folder)
        if not repeated:
            continue
        level = commit_scoped_level(
            context, folder.number, pre_existing=not commit_touches_plan(context, folder.number)
        )
        names = ", ".join(f"N{number}" for number in repeated)
        findings.append(
            Finding(
                check_id=CHECK_ID,
                level=level,
                message=f"Niggles ledger {folder.name} numbers more than one entry {names}",
                remediation=_REMEDIATION,
                path=None,
            )
        )
    return findings


CHECKS: Final[tuple[CheckSpec, CheckSpec]] = (
    CheckSpec(check_id=CHECK_ID, stage=Stage.COMMIT, level=Level.BLOCK, sins=("D1",), run=_run),
    CheckSpec(check_id=CHECK_ID, stage=Stage.SWEEP, level=Level.BLOCK, sins=("D1",), run=_run),
)
