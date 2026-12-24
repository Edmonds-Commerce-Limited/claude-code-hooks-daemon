"""Check ``scratch-reference`` (EDIT + STAGED + SWEEP; Plan 00657, issue 632).

Scratch is deleted when it is due and is never archived, so a tracked file that names a
concrete scratch entry points at something that will be gone. The sweep does not keep an
entry because a document cites it; the document is the thing to fix: move the file into
the plan folder (``evidence/`` or ``subagent-reports/``) and link that, or remove the
reference.

Only a concrete entry name is judged. A bare ``untracked/scratch/``, a time-limit folder, or a path with a
placeholder (``untracked/scratch/ttl-<limit>/<unix time>-<name>``, ``<name>``, ``{entry}``,
``YYYY...``) describes scratch generically and passes; after a ``ttl-*`` folder the entry
is the segment that follows it. A worktree's own
``untracked/scratch/`` is judged the same way. EDIT and STAGED block a reference that is
NEW (absent from the file before the edit, or from HEAD); the SWEEP advises on every
markdown file holding one, which is the periodic check over the plan folders.
"""

import logging
import re
from typing import Final

from claude_code_hooks_daemon.constants.paths import ProjectPath
from claude_code_hooks_daemon.core.scratch_ttl import TTL_FOLDERS
from claude_code_hooks_daemon.docs_qa.types import (
    CheckContext,
    CheckSpec,
    CheckStage,
    Finding,
    Severity,
)
from claude_code_hooks_daemon.utils.authored_paths import contained_authored_path
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_relative_to

_LOG = logging.getLogger(__name__)

CHECK_ID: Final[str] = "scratch-reference"
STATEMENT: Final[str] = (
    "A tracked file must not name a concrete untracked/scratch/ entry: scratch is deleted when due."
)

_MARKDOWN_SUFFIX: Final[str] = ".md"
_UNTRACKED_PREFIX: Final[str] = "untracked/"

_REFERENCE: Final[re.Pattern[str]] = re.compile(
    r"(?<![A-Za-z0-9_])"
    + re.escape(f"{ProjectPath.SCRATCH_DIR}/")
    + r"(?P<name>[A-Za-z0-9][A-Za-z0-9._+@~-]*)(?P<after>[^\s`'\")]*)"
)
#: Whole first segments that only stand for "an entry".
_PLACEHOLDER_NAMES: Final[frozenset[str]] = frozenset(
    {"name", "entry", "file", "dir", "path", "x", "foo", "bar", "example", "session", "id"}
)
_PLACEHOLDER_MARKERS: Final[tuple[str, ...]] = ("YYYY", "NNN", "XXX", "<", "{", "*", "$", "[")
#: The entry segment after a TTL folder: ``/<name><after>``.
_ENTRY_SEGMENT: Final[re.Pattern[str]] = re.compile(
    r"/(?P<name>[A-Za-z0-9<{*$\[][^/\s`'\")]*)(?P<after>[^\s`'\")]*)"
)

REMEDY: Final[str] = (
    "Scratch is deleted when it is due and is never archived, so this reference will resolve "
    "to nothing. Move the file into the plan folder (for example `<plan>/evidence/` or "
    "`<plan>/subagent-reports/`) and link that path, or remove the reference. Text that "
    "describes scratch generically is fine: a bare `untracked/scratch/`, a time-limit folder, "
    "or a path with a placeholder such as `untracked/scratch/ttl-<limit>/<unix time>-<name>`."
)


def _is_placeholder(name: str, after: str) -> bool:
    if name.endswith("-") or name.lower() in _PLACEHOLDER_NAMES:
        return True
    if name.isupper() and name.isalpha():
        return True
    if any(marker in name for marker in _PLACEHOLDER_MARKERS):
        return True
    return bool(after) and after[0] in "<{*$["


def _names_an_entry(name: str, after: str) -> bool:
    """True when ``name`` (then ``after``) names a concrete entry, a TTL folder looked through."""
    if name in TTL_FOLDERS:
        # The folder is the layout; the entry is the segment after it, if any.
        inside = _ENTRY_SEGMENT.match(after)
        if inside is None:
            return False
        return not _is_placeholder(inside.group("name"), inside.group("after"))
    return not _is_placeholder(name, after)


def concrete_references(text: str) -> list[tuple[int, str]]:
    """``(line_number, path)`` for every concrete scratch entry named in ``text``."""
    found: list[tuple[int, str]] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for match in _REFERENCE.finditer(line):
            if _names_an_entry(match.group("name"), match.group("after")):
                found.append((number, match.group(0)))
    return found


def _finding(rel_path: str, line: int, reference: str, severity: Severity) -> Finding:
    return Finding(
        check_id=CHECK_ID,
        severity=severity,
        message=f"`{rel_path}` line {line} names the scratch entry `{reference}`.",
        remediation=REMEDY,
        path=rel_path,
    )


def _new_findings(
    rel_path: str, content: str, before: str | None, severity: Severity
) -> list[Finding]:
    previous = {reference for _, reference in concrete_references(before or "")}
    return [
        _finding(rel_path, line, reference, severity)
        for line, reference in concrete_references(content)
        if reference not in previous
    ]


def _judged(rel_path: str) -> bool:
    return rel_path.endswith(_MARKDOWN_SUFFIX) and not rel_path.startswith(_UNTRACKED_PREFIX)


def _run_edit(context: CheckContext) -> list[Finding]:
    if context.file_path is None or context.file_content is None:
        return []
    rel_path = path_relative_to(context.file_path, context.project_root).as_posix()
    if not _judged(rel_path):
        return []
    return _new_findings(
        rel_path, context.file_content, context.file_content_before, Severity.BLOCK
    )


def _run_staged(context: CheckContext) -> list[Finding]:
    if context.staged_documents is None or context.gitfacts is None:
        return []
    findings: list[Finding] = []
    for rel_path, content in sorted(context.staged_documents.items()):
        if _judged(rel_path):
            before = context.gitfacts.head_file_text(rel_path)
            findings.extend(_new_findings(rel_path, content, before, Severity.BLOCK))
    return findings


def _run_sweep(context: CheckContext) -> list[Finding]:
    findings: list[Finding] = []
    for rel_path in sorted(context.markdown_paths or ()):
        if not _judged(rel_path):
            continue
        path = contained_authored_path(context.project_root, rel_path)
        if path is None:
            _LOG.debug("%s: resolves outside the project, not scanned", rel_path)
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            log_and_continue(
                _LOG, exc, reason=f"{rel_path}: unreadable, not scanned", level=logging.DEBUG
            )
            continue
        findings.extend(
            _finding(rel_path, line, reference, Severity.ADVISE)
            for line, reference in concrete_references(text)
        )
    return findings


CHECKS: Final[tuple[CheckSpec, ...]] = (
    CheckSpec(check_id=CHECK_ID, stage=CheckStage.EDIT, run=_run_edit),
    CheckSpec(check_id=CHECK_ID, stage=CheckStage.STAGED, run=_run_staged),
    CheckSpec(check_id=CHECK_ID, stage=CheckStage.SWEEP, run=_run_sweep),
)
