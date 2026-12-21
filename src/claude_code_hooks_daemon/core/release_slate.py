"""Release slate-clean report (Plan 00359).

Every release gate in RELEASING.md looks at the CODE: QA, review, acceptance.
None looks at the state of the WORK around it. So a release could begin on a
HEAD that CI never passed, over plans mid-work, with unlanded branches and live
worktrees, and every gate would pass. This module puts all of that on one
screen and says whether there is anything for a human to decide.

It REPORTS; it does not rank and it does not touch anything. Which in-flight
item matters is scope, and scope is the human's call.
"""

from __future__ import annotations

import re
import subprocess  # nosec B404 - imported for CompletedProcess/SubprocessError types only; nothing is spawned here
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.worktree_side import (
    WorktreeSide,
    classify_worktree_records,
    resolve_meta_branch,
)
from claude_code_hooks_daemon.plan_qa.model import PlanDoc, PlanStatus
from claude_code_hooks_daemon.utils.git_repo import (
    WorktreeRecord,
    branch_ref,
    parse_worktree_porcelain,
    strip_branch_ref,
)

# A plan that is In Progress ONLY because it is waiting for this very release
# says so in its status line. Recognising that from its own words is a
# heuristic (Plan 00359 Decision 2): the cost of a miss is a plan shown under
# the wrong heading in a report a human reads, never a release proceeding
# unseen, so the heuristic is acceptable.
_RELEASE_GATED_MARKER: Final[str] = "/release"
_ATTENTION_PRIORITY: Final[str] = "high"
_PLAN_FILENAME: Final[str] = "PLAN.md"
_MAIN_BRANCH: Final[str] = "main"
_CI_SUCCESS: Final[str] = "success"
_CI_COMPLETED: Final[str] = "completed"
_CI_SKIPPED: Final[str] = "skipped"
# The full tier is two groups of jobs in qa.yml: the static-check matrix job
# (`QA static (Python3.11)`) and the reusable-workflow caller `Full suite`,
# whose jobs read `Full suite / tests py3.13 ...`. The tier job is
# `QA (docs or code tier)` and the code-tier fallback reads
# `Full suite fallback / ...`, so neither prefix matches them. A skipped static
# job keeps the literal template name and so matches too, which is right: it is
# a full-tier job that did not succeed. tests/integration/test_ci_job_timeouts.py
# ties these prefixes to the jobs declared in qa.yml.
STATIC_JOB_PREFIX: Final[str] = "QA static (Python"
SUITE_JOB_PREFIX: Final[str] = "Full suite / "
FULL_TIER_JOB_PREFIXES: Final[tuple[str, str]] = (STATIC_JOB_PREFIX, SUITE_JOB_PREFIX)
# workflow_dispatch has no base to diff against, so scripts/ci/classify_changes.py
# classifies it as the full tier.
FULL_MATRIX_REMEDY: Final[str] = "gh workflow run qa.yml --ref main"
# A pending release-notes callout (Plan 00360) opens with this heading; the
# README that documents the holding area is the one file there that is not one.
_CALLOUT_HEADING: Final[str] = "# Callout:"
_HOLDING_AREA_README: Final[str] = "README.md"
_CALLOUT_SUFFIX: Final[str] = ".md"
# Where this repository's plans leave their callouts, relative to the repo root
# (`CLAUDE/UPGRADES/UNRELEASED/README.md` names the holding-area shapes).
PENDING_RELEASE_NOTES_DIR: Final[Path] = Path("CLAUDE/UPGRADES/UNRELEASED/release-notes")
# A callout is named by its kebab-case slug alone, starting with a letter, so no PR
# picks a number another open PR can pick too (GitHub #929). A name that already
# carries a three-digit ordinal stays valid until the release that folds it in.
CALLOUT_NAME_PATTERN: Final[re.Pattern[str]] = re.compile(
    r"(?:\d{3}-)?[a-z][a-z0-9]*(?:-[a-z0-9]+)*\.md"
)

RunGit = Callable[..., "subprocess.CompletedProcess[str]"]
CiLookup = Callable[[str], "CiRunState | None"]


@dataclass(frozen=True)
class PlanSummary:
    number: int
    title: str
    status_raw: str


@dataclass(frozen=True)
class BranchAhead:
    name: str
    ahead: int


@dataclass(frozen=True)
class CiRunState:
    """What CI recorded for one sha. ``conclusion`` is None while running."""

    sha: str
    status: str | None
    conclusion: str | None
    problem: str = ""
    # Whether the run's full-tier jobs (static checks and the full suite) all
    # concluded success. A docs or code tier run succeeds without running
    # them, and a release needs them, so this is part of "green".
    full_matrix: bool = True
    # The CI run this state was read from, so the output can name it when HEAD
    # has several runs. None when no run was found or the lookup failed.
    run_id: int | None = None

    @property
    def is_completed(self) -> bool:
        """The run finished, whatever it concluded."""
        return self.status == _CI_COMPLETED

    @property
    def _succeeded(self) -> bool:
        return self.is_completed and self.conclusion == _CI_SUCCESS

    @property
    def is_green(self) -> bool:
        """Completed, successful AND full-matrix; in-progress, cancelled, absent, tier-only are not."""
        return self._succeeded and self.full_matrix

    def describe(self) -> str:
        text = self._describe_state()
        return f"{text} (run {self.run_id})" if self.run_id is not None else text

    def _describe_state(self) -> str:
        if self.problem:
            return f"could not determine ({self.problem})"
        if self.status is None:
            return "no CI run found for this sha"
        if self._succeeded and not self.full_matrix:
            return (
                "completed, success, but only a tier run: the full matrix did not run on "
                f"this sha. Trigger it with `{FULL_MATRIX_REMEDY}` and wait for it"
            )
        # `gh run list` reports a still-running run's conclusion as "" rather
        # than null, so "no conclusion yet" has two spellings.
        if not self.conclusion:
            return self.status
        return f"{self.status}, {self.conclusion}"


def carries_matrix_jobs(jobs: Sequence[Mapping[str, object]]) -> bool:
    """True when the run executed at least one full-tier job (a skipped one does not count).

    A tier run lists the static job under its template name with a ``skipped``
    conclusion; that is the absence of the full tier, not a failure of it.
    """
    return any(
        str(job.get("name", "")).startswith(FULL_TIER_JOB_PREFIXES)
        and job.get("conclusion") != _CI_SKIPPED
        for job in jobs
    )


def full_matrix_green(jobs: Sequence[Mapping[str, object]]) -> bool:
    """True when the run has static AND suite jobs and every one concluded success.

    Missing either group means a tier run, which is not full-tier evidence.
    """
    groups = [
        [job for job in jobs if str(job.get("name", "")).startswith(prefix)]
        for prefix in FULL_TIER_JOB_PREFIXES
    ]
    return all(group and all(j.get("conclusion") == _CI_SUCCESS for j in group) for group in groups)


@dataclass(frozen=True)
class SlateReport:
    head_sha: str
    head_ci: CiRunState
    in_flight_plans: tuple[PlanSummary, ...]
    release_gated_plans: tuple[PlanSummary, ...]
    attention_plans: tuple[PlanSummary, ...]
    branches_ahead: tuple[BranchAhead, ...]
    worktrees: tuple[Path, ...]
    # Titles of the callouts waiting in the release-notes holding area. What
    # the release will say, listed for the human; never part of the verdict.
    pending_release_notes: tuple[str, ...] = ()
    # Why part of this slate could not be read. Non-empty means the report is
    # BLIND somewhere, which is a different thing from finding nothing: the
    # CLI turns it into exit 1, which `--accept` deliberately cannot rescue.
    undetermined_reason: str = ""

    @property
    def is_clean(self) -> bool:
        """Nothing for a human to decide.

        A slate that could not be fully read is never clean — the same rule
        ``_head_ci`` applies to a CI lookup failure, and the reason
        ``_git_lines`` refuses to hand a failed listing back as an empty one.

        Attention plans and pending release notes do not count: both are
        surfaced, but whether a high-priority unstarted plan should hold a
        release is scope, not state, and a pending note is the release's own
        input rather than anything in flight.
        """
        return (
            not self.undetermined_reason
            and self.head_ci.is_green
            and not self.in_flight_plans
            and not self.branches_ahead
            and not self.worktrees
        )

    def render(self) -> str:
        lines = [f"HEAD {self.head_sha[:8]}: CI {self.head_ci.describe()}"]
        lines.append(_section("In flight (mid-work plans)", _plan_lines(self.in_flight_plans)))
        lines.append(
            _section(
                "Waiting for this release (not blockers)",
                _plan_lines(self.release_gated_plans),
            )
        )
        lines.append(_section("High priority, not started", _plan_lines(self.attention_plans)))
        lines.append(
            _section(
                "Branches ahead of main",
                [f"{b.name} (+{b.ahead})" for b in self.branches_ahead],
            )
        )
        lines.append(_section("Live worktrees", [str(p) for p in self.worktrees]))
        lines.append(_section("This release will say", list(self.pending_release_notes)))
        lines.append("")
        if self.undetermined_reason:
            lines.append(f"Slate: UNDETERMINED — {self.undetermined_reason}")
        else:
            lines.append("Slate: CLEAN" if self.is_clean else "Slate: NOT CLEAN — a human decides")
        return "\n".join(lines)


def _section(title: str, items: list[str]) -> str:
    if not items:
        return f"\n{title}: none"
    body = "\n".join(f"  - {item}" for item in items)
    return f"\n{title}:\n{body}"


def _plan_lines(plans: tuple[PlanSummary, ...]) -> list[str]:
    return [f"{p.number:05d} {p.title} — {p.status_raw}" for p in plans]


def _git_lines(run_fn: RunGit, repo_root: Path, *args: str) -> list[str] | None:
    """The command's non-blank output lines, or None when git itself failed.

    None is deliberately not ``[]``. ``is_clean`` reads "no branches, no
    worktrees" as clean, so handing a FAILED listing back as an empty one
    makes a broken probe contribute to a clean verdict. Only the caller can
    say what a failure means, so it must be able to tell the two apart.
    """
    result = run_fn(repo_root, *args)
    if result.returncode != 0:
        return None
    return [line for line in result.stdout.splitlines() if line.strip()]


class _GitReads:
    """Every git read for one slate, and whether any of them failed.

    The failures are collected rather than raised because the rest of the
    report is still worth printing: a human reading a slate with one blind
    section is better served than one reading a traceback.
    """

    def __init__(self, run_fn: RunGit, repo_root: Path) -> None:
        self._run_fn = run_fn
        self._repo_root = repo_root
        self._failures: list[str] = []

    def lines(self, *args: str) -> list[str]:
        """Output lines; a failure is recorded and reads as no output."""
        found = _git_lines(self._run_fn, self._repo_root, *args)
        if found is None:
            self._failures.append(f"git {' '.join(args)} failed")
            return []
        return found

    def note(self, failure: str) -> None:
        """Record a failure that is not a git command's, so the slate cannot read as clean."""
        self._failures.append(failure)

    @property
    def repo_root(self) -> Path:
        """The checkout every read runs in."""
        return self._repo_root

    @property
    def problem(self) -> str:
        """Every failed read, or "" when all of them succeeded."""
        return "; ".join(self._failures)


def _head_sha(reads: _GitReads) -> str:
    lines = reads.lines("rev-parse", "HEAD")
    return lines[0].strip() if lines else ""


def _branches_ahead(reads: _GitReads) -> tuple[BranchAhead, ...]:
    # Full refnames, never `%(refname:short)`: short yields the shortest
    # UNAMBIGUOUS name, so a branch shadowed by a same-named tag comes back as
    # `heads/<name>`, which no git command accepts (Plan 00254 measured a
    # force-delete built from exactly that). Strip the prefix ourselves.
    refnames = reads.lines("for-each-ref", "--format=%(refname)", "refs/heads/")
    found: list[BranchAhead] = []
    meta_branch = resolve_meta_branch(reads.repo_root)
    for refname in refnames:
        name = strip_branch_ref(refname.strip())
        if name == _MAIN_BRANCH or meta_branch.is_branch(name):
            continue
        count_lines = reads.lines(
            "rev-list",
            "--count",
            f"{branch_ref(_MAIN_BRANCH)}..{branch_ref(name)}",
        )
        ahead = int(count_lines[0]) if count_lines and count_lines[0].strip().isdigit() else 0
        if ahead > 0:
            found.append(BranchAhead(name=name, ahead=ahead))
    return tuple(found)


def _worktrees(reads: _GitReads, repo_root: Path) -> tuple[Path, ...]:
    """Every live worktree but the repository's own.

    A record git marks ``prunable`` is left out only when it is proved this side's and
    gone (the scratch sweep deleted its tree, say). From one side of a shared checkout,
    another side's live worktree is prunable too, so an unproved record stays listed.
    """
    records = parse_worktree_porcelain("\n".join(reads.lines("worktree", "list", "--porcelain")))
    gone, problem = _proved_gone(reads, records, repo_root)
    if problem:
        reads.note(problem)
    return tuple(
        record.path
        for record in records
        if record.path.resolve() != repo_root.resolve() and record.path not in gone
    )


def _proved_gone(
    reads: _GitReads, records: tuple[WorktreeRecord, ...], repo_root: Path
) -> tuple[frozenset[Path], str]:
    """Paths of prunable records whose origin marker names this side's main checkout.

    The second item is why no record could be judged, or "" when the sides were read.
    """
    if not any(record.prunable for record in records):
        return frozenset(), ""
    common = reads.lines("rev-parse", "--path-format=absolute", "--git-common-dir")
    if not common:
        return frozenset(), ""
    try:
        classified = classify_worktree_records(records, repo_root, Path(common[0].strip()))
    except OSError as exc:
        return frozenset(), f"worktree sides unreadable, prunable records kept: {exc}"
    gone = frozenset(
        item.record.path
        for item in classified
        if item.record.prunable and item.side is WorktreeSide.TRULY_GONE
    )
    return gone, ""


def _plan_docs(plan_root: Path, archive_dir_names: frozenset[str]) -> list[tuple[PlanDoc, Path]]:
    docs: list[tuple[PlanDoc, Path]] = []
    if not plan_root.is_dir():
        return docs
    for folder in sorted(plan_root.iterdir()):
        if not folder.is_dir() or folder.name in archive_dir_names:
            continue
        plan_file = folder / _PLAN_FILENAME
        if not plan_file.is_file():
            continue
        docs.append((PlanDoc.parse(plan_file.read_text(encoding="utf-8")), folder))
    return docs


def _summary(doc: PlanDoc, folder: Path) -> PlanSummary:
    return PlanSummary(
        number=doc.plan_number if doc.plan_number is not None else 0,
        title=doc.title or folder.name,
        status_raw=doc.status_raw or "",
    )


def _classify_plans(
    plan_root: Path, archive_dir_names: frozenset[str]
) -> tuple[tuple[PlanSummary, ...], tuple[PlanSummary, ...], tuple[PlanSummary, ...]]:
    in_flight: list[PlanSummary] = []
    release_gated: list[PlanSummary] = []
    attention: list[PlanSummary] = []
    for doc, folder in _plan_docs(plan_root, archive_dir_names):
        if doc.status is PlanStatus.IN_PROGRESS:
            if _RELEASE_GATED_MARKER in (doc.status_raw or ""):
                release_gated.append(_summary(doc, folder))
            else:
                in_flight.append(_summary(doc, folder))
        elif (
            doc.status is PlanStatus.NOT_STARTED
            and (doc.priority or "").strip().lower() == _ATTENTION_PRIORITY
        ):
            attention.append(_summary(doc, folder))
    return tuple(in_flight), tuple(release_gated), tuple(attention)


def _callout_title(path: Path) -> str:
    """The callout's own title, or its filename when the heading is absent."""
    try:
        first_line = path.read_text(encoding="utf-8").partition("\n")[0]
    except (OSError, UnicodeDecodeError):
        # An unreadable callout is still pending; its name is enough to list
        # it, and the release step that folds it in reads it again and fails there.
        return path.name
    if first_line.startswith(_CALLOUT_HEADING):
        title = first_line[len(_CALLOUT_HEADING) :].strip()
        if title:
            return title
    return path.name


def _pending_release_notes(notes_root: Path | None) -> tuple[str, ...]:
    if notes_root is None or not notes_root.is_dir():
        return ()
    callouts = sorted(
        p
        for p in notes_root.iterdir()
        if p.is_file() and p.suffix == _CALLOUT_SUFFIX and p.name != _HOLDING_AREA_README
    )
    return tuple(_callout_title(p) for p in callouts)


def _head_ci(ci_lookup: CiLookup, sha: str) -> CiRunState:
    """Never lets a lookup failure read as clean: a problem is reported, and is not green."""
    try:
        state = ci_lookup(sha)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        return CiRunState(sha=sha, status=None, conclusion=None, problem=str(exc))
    if state is None:
        return CiRunState(sha=sha, status=None, conclusion=None)
    return state


def collect_slate(
    *,
    repo_root: Path,
    plan_root: Path,
    archive_dir_names: frozenset[str],
    run_fn: RunGit,
    ci_lookup: CiLookup,
    release_notes_root: Path | None = None,
) -> SlateReport:
    """Everything a human would want on one screen before a release begins.

    ``release_notes_root`` is the pending release-notes holding area
    (Plan 00360); None, or a missing directory, lists nothing.
    """
    reads = _GitReads(run_fn, repo_root)
    head = _head_sha(reads)
    in_flight, release_gated, attention = _classify_plans(plan_root, archive_dir_names)
    # Every read completes BEFORE the report is built, so `problem` names all
    # of them: reading it inline would capture only the failures seen so far.
    branches = _branches_ahead(reads)
    worktrees = _worktrees(reads, repo_root)
    return SlateReport(
        head_sha=head,
        head_ci=_head_ci(ci_lookup, head),
        in_flight_plans=in_flight,
        release_gated_plans=release_gated,
        attention_plans=attention,
        branches_ahead=branches,
        worktrees=worktrees,
        pending_release_notes=_pending_release_notes(release_notes_root),
        undetermined_reason=reads.problem,
    )
