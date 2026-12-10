"""Check ``linear-history-guidance`` (EDIT + STAGED + SWEEP; issue #629).

Owner rule: a landing on the default branch is a merge commit, and shipped
guidance that recommends fast-forward landings or a linear history must go.
The daemon's own process docs are readable in every client install, so a
recipe that says "fast-forward main to the parent" reads, copied out of
context, as "main moves only by fast-forward" -- the advice the
``ancestry_preserving_merge`` guards now refuse.

A line is ADVICE when it recommends fast-forwarding the default branch,
``git merge --ff-only`` onto it, a linear history, or main moving by
fast-forward. It is NOT advice when the line forbids or describes the shape
it names (``never``, ``blocked``, ``banned``, ``instead of``...), or when its
heading or paragraph is about a reference clone, upstream sync or the plans
meta branch: those pulls update a read-only copy and land nothing.

Historical records are not judged: plans, upgrade guides, release notes and
the changelog record what was true when they were written.

Every instance blocks at edit and at commit; the sweep reports every instance
as advisory, as every sweep does (R13).
"""

from __future__ import annotations

import re
from typing import Final

from claude_code_hooks_daemon.docs_qa.types import (
    CheckContext,
    CheckSpec,
    CheckStage,
    Finding,
    Severity,
)
from claude_code_hooks_daemon.utils.authored_paths import authored_path
from claude_code_hooks_daemon.utils.path_containment import path_relative_to

CHECK_ID: Final[str] = "linear-history-guidance"
STATEMENT: Final[str] = (
    "Shipped guidance must not recommend fast-forward landings or a linear history. "
    "Land with git merge --no-ff or gh pr merge --merge."
)

_DEFAULT_BRANCH: Final[str] = r"(?:`?main`?|`?master`?|(?:the\s+)?default\s+branch)"
_ADVICE_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(
        rf"\bfast[- ]forward(?:s|ed|ing)?\s+(?:the\s+)?{_DEFAULT_BRANCH}\b", re.IGNORECASE
    ),
    re.compile(r"\bhistory\s+linear\b|\blinear\s+history\b", re.IGNORECASE),
    re.compile(r"\bmoves?\s+(?:only\s+)?by\s+fast[- ]forward", re.IGNORECASE),
)
_FF_ONLY_MERGE: Final[re.Pattern[str]] = re.compile(r"\bmerge\s+--ff-only\b", re.IGNORECASE)
_NAMES_DEFAULT_BRANCH: Final[re.Pattern[str]] = re.compile(
    r"\b(?:main|master|default\s+branch)\b", re.IGNORECASE
)
#: A line that forbids the shape it names is not advice. These words forbid it
#: only BEFORE the shape ("never fast-forward main"); after it they qualify
#: something else ("fast-forward main to the SHA, never the branch name").
_NEGATION_BEFORE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:never|not|no|don't|cannot|instead\s+of|rather\s+than)\b", re.IGNORECASE
)
#: These describe the shape as refused wherever they sit on the line.
_REFUSAL_ANYWHERE: Final[re.Pattern[str]] = re.compile(
    r"\b(?:blocks?|blocked|den(?:y|ies|ied)|refuses?|refused|bann?(?:ed|s)?|forbid(?:s|den)?)\b",
    re.IGNORECASE,
)
#: Context in which a fast-forward updates a read-only copy and lands nothing.
_ALLOWED_CONTEXT: Final[re.Pattern[str]] = re.compile(
    r"reference[ _-](?:clone|repo)|reference_repos|git_sync|upstream\s+sync"
    r"|meta[ _-]branch|plans_meta",
    re.IGNORECASE,
)
_HEADING_PREFIX: Final[str] = "#"

#: Root-level historical records, judged by their first path component.
_HISTORY_ROOTS: Final[frozenset[str]] = frozenset({"RELEASES", "CHANGELOG.md"})
#: Historical records inside the agent tree.
_AGENT_HISTORY_DIRS: Final[frozenset[str]] = frozenset({"Plan", "UPGRADES"})


def _is_judged(rel_path: str, agent_tree: str) -> bool:
    parts = rel_path.replace("\\", "/").split("/")
    if parts[0] in _HISTORY_ROOTS:
        return False
    return not (len(parts) > 1 and parts[0] == agent_tree and parts[1] in _AGENT_HISTORY_DIRS)


def _context_of(lines: list[str], index: int) -> str:
    """The nearest heading above ``index`` plus the paragraph holding it."""
    start = index
    while start > 0 and lines[start - 1].strip():
        start -= 1
    end = index
    while end + 1 < len(lines) and lines[end + 1].strip():
        end += 1
    heading = next(
        (lines[i] for i in range(index, -1, -1) if lines[i].lstrip().startswith(_HEADING_PREFIX)),
        "",
    )
    return "\n".join([heading, *lines[start : end + 1]])


def _advice_start(line: str) -> int | None:
    """Where the advice on the line starts, or None when the line gives none."""
    for pattern in _ADVICE_PATTERNS:
        found = pattern.search(line)
        if found is not None:
            return found.start()
    ff_only = _FF_ONLY_MERGE.search(line)
    if ff_only is not None and _NAMES_DEFAULT_BRANCH.search(line):
        return ff_only.start()
    return None


def _is_forbidden(line: str, start: int) -> bool:
    return bool(_REFUSAL_ANYWHERE.search(line) or _NEGATION_BEFORE.search(line[:start]))


def linear_history_lines(content: str) -> list[tuple[int, str]]:
    """``(line_number, line)`` for every line of ``content`` that is linear-history advice."""
    lines = content.splitlines()
    hits: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        start = _advice_start(line)
        if start is None or _is_forbidden(line, start):
            continue
        if _ALLOWED_CONTEXT.search(_context_of(lines, index)):
            continue
        hits.append((index + 1, line.strip()))
    return hits


def _findings_for(rel_path: str, content: str, severity: Severity) -> list[Finding]:
    return [
        Finding(
            check_id=CHECK_ID,
            severity=severity,
            message=f"`{rel_path}:{line_number}` recommends a fast-forward landing or a "
            f"linear history: {line}",
            remediation=(
                "Owner rule (issue #629): landings on the default branch are merge "
                "commits. Rewrite the step to land with `git merge --no-ff` or "
                "`gh pr merge --merge`. A reference-clone pull is fine: say so in the "
                "same paragraph or under a heading that names the reference clone."
            ),
            path=rel_path,
        )
        for line_number, line in linear_history_lines(content)
    ]


def _run_edit(context: CheckContext) -> list[Finding]:
    if context.file_path is None or context.file_content is None:
        return []
    rel_path = str(path_relative_to(context.file_path, context.project_root))
    if not _is_judged(rel_path, context.policy.trees.agent):
        return []
    return _findings_for(rel_path, context.file_content, Severity.BLOCK)


def _run_staged(context: CheckContext) -> list[Finding]:
    if context.staged_documents is None:
        return []
    findings: list[Finding] = []
    for rel_path, content in sorted(context.staged_documents.items()):
        if _is_judged(rel_path, context.policy.trees.agent):
            findings.extend(_findings_for(rel_path, content, Severity.BLOCK))
    return findings


def _run_sweep(context: CheckContext) -> list[Finding]:
    if context.corpus is None:
        return []
    findings: list[Finding] = []
    for rel_path in sorted(context.corpus.documents):
        if not _is_judged(rel_path, context.policy.trees.agent):
            continue
        try:
            content = authored_path(context.project_root, rel_path).read_text(encoding="utf-8")
        except OSError as exc:
            # An unreadable document is reported: a silent skip would count it clean.
            findings.append(
                Finding(
                    check_id=CHECK_ID,
                    severity=Severity.ADVISE,
                    message=f"`{rel_path}` could not be read for the linear-history sweep: {exc}",
                    remediation="Make the document readable and re-run the sweep.",
                    path=rel_path,
                )
            )
            continue
        findings.extend(_findings_for(rel_path, content, Severity.ADVISE))
    return findings


CHECKS: Final[tuple[CheckSpec, CheckSpec, CheckSpec]] = (
    CheckSpec(check_id=CHECK_ID, stage=CheckStage.EDIT, run=_run_edit),
    CheckSpec(check_id=CHECK_ID, stage=CheckStage.STAGED, run=_run_staged),
    CheckSpec(check_id=CHECK_ID, stage=CheckStage.SWEEP, run=_run_sweep),
)
