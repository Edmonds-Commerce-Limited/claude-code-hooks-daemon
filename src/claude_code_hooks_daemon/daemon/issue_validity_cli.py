"""The ``issue-validity`` command: deterministic issue lookup, claim and listing.

Plan 00490. ``bin/hooks-daemon issue-validity N [--claim] [--json]`` reports
whether issue N may be worked on, and with ``--claim`` performs the one repair
that is safe to do by code (claiming an unassigned issue). ``issue-validity
--list-eligible`` prints the open issues whose author is approved.

Exit codes::

    0  valid (all checks ok or not applicable, or an admin seat's advisory on an
       issue held by non-admins); also: the listing succeeded
    1  blocked (assigned to another admin, or to others when this seat is not an
       admin, or the author is not approved)
    2  fixable and not fixed (unassigned, no ``--claim``, or the claim failed)
    3  unknown (a fact could not be read); the listing failed
    4  usage or configuration error

**This command is the strict caller.** An ``unknown`` result is not eligible:
it exits non-zero, because the issue-sdlc runbook's author gate must never fail
open. (The PreToolUse handler is the lenient caller and only advises.)

**Nothing is written to an ineligible issue.** ``--claim`` acts only when the
overall verdict is *fixable*, which excludes any blocked or unknown issue. The
one other case is an admin seat on an issue held only by non-admins (Plan
00573): the verdict is *valid* with an advisory and ``--claim`` performs the
recorded takeover (switch the assignee, verify sole assignee, comment the
previous assignees).

**One login, several runners (GitHub #1183).** The assignee names a login only, so a
claim also records which clone made it (``utils/issue_claims.py``). An issue that
another runner of the same login holds is *blocked*, for a check as for a claim, and is
left out of the listing. ``--claim --take-over`` replaces that runner's claim.
"""

from __future__ import annotations

import json
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any, Final, TextIO

from claude_code_hooks_daemon.config.models import handler_options
from claude_code_hooks_daemon.constants import HandlerID
from claude_code_hooks_daemon.daemon.validation import load_config_safe
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.github_issue_validity import (
    CLAIM_FIX_NAME,
    TAKEOVER_FIX_NAME,
    AssigneeCheck,
    AuthorWhitelistCheck,
    CheckResult,
    CheckStatus,
    FixAction,
    GhError,
    IssueValidityService,
    ValidityCheck,
    ValidityReport,
    Verdict,
    approved_authors_from_options,
)
from claude_code_hooks_daemon.utils.issue_claims import (
    Claim,
    ClaimHeldElsewhere,
    IssueClaims,
)
from claude_code_hooks_daemon.utils.workable_issues import (
    NEEDS_HUMAN_LABEL,
    remove_workable,
    workable_numbers,
    write_workable,
)

EXIT_OK: Final[int] = 0
EXIT_BLOCKED: Final[int] = 1
EXIT_FIXABLE: Final[int] = 2
EXIT_UNKNOWN: Final[int] = 3
EXIT_USAGE: Final[int] = 4

_VERDICT_EXIT: Final[dict[Verdict, int]] = {
    Verdict.VALID: EXIT_OK,
    Verdict.BLOCKED: EXIT_BLOCKED,
    Verdict.FIXABLE: EXIT_FIXABLE,
    Verdict.UNKNOWN: EXIT_UNKNOWN,
}

#: Applied by ``--park``: triaged, and waiting on the owner.
PARK_LABELS: Final[str] = f"agent-triaged,{NEEDS_HUMAN_LABEL}"


def _claim_command(number: int) -> str:
    """The claim command for this install mode (issue #147)."""
    return daemon_cli_command_for_docs("issue-validity", str(number), "--claim")


def load_approved_authors(project_root: Path) -> tuple[str, ...] | None:
    """The approved-author list from the project's config; None when absent.

    The list lives in the options of ``github_issue_assignment_guard`` whether
    or not that handler is enabled, so the CLI, the handler and the runbook all
    read one key.

    Raises:
        ValueError: The option is present but malformed.
    """
    config = load_config_safe(project_root) or {}
    block = (
        (config.get("handlers") or {})
        .get("pre_tool_use", {})
        .get(HandlerID.GITHUB_ISSUE_ASSIGNMENT_GUARD.config_key)
    )
    return approved_authors_from_options(handler_options(block))


_CLAIM_FIXES: Final[tuple[str, ...]] = (CLAIM_FIX_NAME, TAKEOVER_FIX_NAME)


def _takeover_fixes(report: ValidityReport) -> list[FixAction]:
    """The admin takeover on offer: a valid report whose assignee check is advisory."""
    if report.verdict is not Verdict.VALID:
        return []
    return [r.fix for r in report.results if r.status is CheckStatus.ADVISORY and r.fix is not None]


def _describe(report: ValidityReport) -> list[str]:
    lines = [f"issue #{report.number}: {report.verdict.value}"]
    for result in report.results:
        lines.append(f"  [{result.status.value}] {result.check}: {result.message}")
    if report.verdict is Verdict.FIXABLE:
        lines.append(f"  to claim it: {_claim_command(report.number)}")
    elif _takeover_fixes(report):
        lines.append(f"  to take it over: {_claim_command(report.number)}")
    return lines


def _emit(report: ValidityReport, as_json: bool, stdout: TextIO) -> None:
    if as_json:
        stdout.write(json.dumps(report.to_dict(), indent=2) + "\n")
    else:
        stdout.write("\n".join(_describe(report)) + "\n")


_RUNNER_CHECK: Final[str] = "runner"


def _claims_of(service: IssueValidityService, runner: str | None) -> IssueClaims | None:
    """The claims of this runner; None without a runner name or a signed-in login."""
    login = service.identity() if runner is not None else None
    if runner is None or login is None:
        return None
    return IssueClaims(service.run_gh, login=login, runner=runner)


def _void_claim(
    number: int,
    service: IssueValidityService,
    checks: Sequence[ValidityCheck],
    claims: IssueClaims | None,
) -> Claim | None:
    """A claim left on an issue that is assigned to nobody any more, so it counts for nothing.

    The issue is read again AFTER the claim was seen. A runner is assigned before it posts
    its claim, so an issue that is still unassigned then does not belong to that claim.

    Raises:
        GhError: The claims could not be read.
    """
    held = claims.held_elsewhere(number) if claims is not None else None
    if held is None:
        return None
    service.forget(number)
    still_free = service.check_issue(number, checks).verdict is Verdict.FIXABLE
    return held.claim if still_free else None


def _judge_runner(
    number: int,
    claims: IssueClaims,
    *,
    claim: bool,
    take_over: bool,
    replacing: Claim | None,
) -> CheckResult:
    """Whether this runner may work the issue; with ``claim`` it also takes hold of it."""
    try:
        if not claim:
            held = claims.held_elsewhere(number)
            if held is not None:
                return CheckResult(_RUNNER_CHECK, CheckStatus.BLOCKING, str(held))
            return CheckResult(_RUNNER_CHECK, CheckStatus.OK, "no other runner holds it")
        if take_over:
            held = claims.held_elsewhere(number)
            replacing = held.claim if held is not None else replacing
        claims.claim(number, replacing=replacing)
    except ClaimHeldElsewhere as exc:
        return CheckResult(_RUNNER_CHECK, CheckStatus.BLOCKING, str(exc))
    except GhError as exc:
        return CheckResult(
            _RUNNER_CHECK, CheckStatus.UNKNOWN, f"the claims on it could not be settled: {exc}"
        )
    if replacing is None:
        return CheckResult(_RUNNER_CHECK, CheckStatus.OK, "held by this runner")
    return CheckResult(
        _RUNNER_CHECK,
        CheckStatus.OK,
        f"held by this runner, in place of {replacing.runner} "
        f"(claimed or renewed at {replacing.renewed:%Y-%m-%d %H:%M} UTC)",
    )


def _drop_from_cache(number: int, workable_cache: Path | None, stderr: TextIO) -> None:
    if workable_cache is None:
        return
    try:
        remove_workable(workable_cache, number)
    except OSError as exc:
        stderr.write(f"could not update the workable-issues cache {workable_cache}: {exc}\n")


def _check_one(
    number: int,
    claim: bool,
    take_over: bool,
    as_json: bool,
    approved: Sequence[str] | None,
    service: IssueValidityService,
    stdout: TextIO,
    stderr: TextIO,
    workable_cache: Path | None,
    runner: str | None,
) -> int:
    checks: list[ValidityCheck] = [AuthorWhitelistCheck(approved), AssigneeCheck()]
    report = service.check_issue(number, checks)
    claimed = False
    void: Claim | None = None
    claims = _claims_of(service, runner)
    if claim and report.verdict is Verdict.FIXABLE:
        try:
            void = _void_claim(number, service, checks, claims)
        except GhError as exc:
            stderr.write(f"claim failed for #{number}: {exc}\n")
            _emit(report, as_json, stdout)
            return EXIT_UNKNOWN
    failure_exit: int | None = None
    if claim and (report.verdict is Verdict.FIXABLE or _takeover_fixes(report)):
        try:
            for fix in report.fixes:
                if fix.name in _CLAIM_FIXES:
                    claimed = service.claim(fix)
                    if not claimed:
                        stderr.write(
                            f"claim failed for #{number}: another account was assigned at the "
                            "same time; this claim backed off and the issue is not workable\n"
                        )
                        failure_exit = EXIT_BLOCKED
        except GhError as exc:
            stderr.write(f"claim failed for #{number}: {exc}\n")
            failure_exit = EXIT_FIXABLE
        else:
            report = service.check_issue(number, checks)
    if claims is not None and report.verdict is Verdict.VALID and not _takeover_fixes(report):
        result = _judge_runner(number, claims, claim=claim, take_over=take_over, replacing=void)
        report = replace(report, results=(*report.results, result))
        if result.status is CheckStatus.BLOCKING:
            _drop_from_cache(number, workable_cache, stderr)
    if claimed and report.verdict is Verdict.VALID and not as_json:
        stdout.write(f"claimed issue #{number}\n")
    _emit(report, as_json, stdout)
    if failure_exit is not None and report.verdict is Verdict.VALID:
        # A takeover that did not happen leaves a valid advisory report; it must not exit 0.
        return failure_exit
    return _VERDICT_EXIT[report.verdict]


def _without_held_elsewhere(
    reports: list[ValidityReport],
    service: IssueValidityService,
    runner: str | None,
    stderr: TextIO,
) -> list[ValidityReport]:
    """``reports`` without the issues another runner of this login holds.

    Only an issue assigned to the login can hold a claim that counts, so no other issue
    costs a call. One whose claims cannot be read is left out too, and named.
    """
    assigned = any(report.assignees for report in reports)
    claims = _claims_of(service, runner) if assigned else None
    login = service.identity() if claims is not None else None
    if claims is None or login is None:
        return reports
    kept: list[ValidityReport] = []
    for report in reports:
        mine = login.casefold() in {name.casefold() for name in report.assignees}
        try:
            if not mine or claims.held_elsewhere(report.number) is None:
                kept.append(report)
        except GhError as exc:
            stderr.write(f"left out #{report.number}: its claims could not be read: {exc}\n")
    return kept


def _list_eligible(
    as_json: bool,
    approved: Sequence[str] | None,
    service: IssueValidityService,
    stdout: TextIO,
    stderr: TextIO,
    workable_cache: Path | None,
    runner: str | None,
) -> int:
    author_check = AuthorWhitelistCheck(approved)
    try:
        reports = service.check_open_issues([author_check])
    except GhError as exc:
        stderr.write(f"could not list open issues: {exc}\n")
        return EXIT_UNKNOWN
    free = _without_held_elsewhere(
        [r for r in reports if r.verdict is Verdict.VALID], service, runner, stderr
    )
    eligible = [r.number for r in free]
    if workable_cache is not None:
        try:
            write_workable(workable_cache, workable_numbers(free), now=time.time())
        except OSError as exc:
            stderr.write(f"could not write the workable-issues cache {workable_cache}: {exc}\n")
    skipped = len(reports) - len(eligible)
    if as_json:
        payload: dict[str, Any] = {"eligible": eligible, "skipped": skipped}
        stdout.write(json.dumps(payload) + "\n")
    else:
        stdout.write(f"eligible issues ({len(eligible)}), skipped {skipped}:\n")
        for number in eligible:
            stdout.write(f"#{number}\n")
    return EXIT_OK


def _park(
    number: int,
    service: IssueValidityService,
    stdout: TextIO,
    stderr: TextIO,
    workable_cache: Path | None,
    runner: str | None,
) -> int:
    """Label the issue as waiting on the owner; drop its claim and its place in the Stop cache."""
    try:
        service.apply_fix(
            FixAction(
                name="park",
                issue=number,
                description="label the issue as waiting on the owner",
                gh_args=("issue", "edit", str(number), "--add-label", PARK_LABELS),
            )
        )
    except GhError as exc:
        stderr.write(f"could not park #{number}: {exc}\n")
        return EXIT_UNKNOWN
    if workable_cache is not None:
        try:
            remove_workable(workable_cache, number)
        except OSError as exc:
            stderr.write(
                f"parked #{number}, but could not update the workable-issues cache "
                f"{workable_cache}: {exc}\n"
            )
            return EXIT_UNKNOWN
    claims = _claims_of(service, runner)
    if claims is not None:
        try:
            claims.release(number)
        except GhError as exc:
            stderr.write(f"parked #{number}, but could not drop this runner's claim: {exc}\n")
            return EXIT_UNKNOWN
    stdout.write(f"parked issue #{number}: labelled {PARK_LABELS}\n")
    return EXIT_OK


def run_issue_validity(
    *,
    number: int | None,
    claim: bool,
    as_json: bool,
    list_eligible: bool,
    approved: Sequence[str] | None,
    service: IssueValidityService,
    stdout: TextIO,
    stderr: TextIO,
    workable_cache: Path | None = None,
    park: bool = False,
    runner: str | None = None,
    take_over: bool = False,
) -> int:
    """Run the command; returns the process exit code.

    ``runner`` names this clone among the runners of one login
    (:func:`~claude_code_hooks_daemon.utils.issue_claims.runner_name`); with ``None`` the
    login alone decides and no claim is recorded.

    ``workable_cache`` is where ``--list-eligible`` leaves the workable issue
    numbers for the Stop gate (Plan 00470 Phase 7); ``None`` writes nothing.

    ``--list-eligible`` refuses (``EXIT_USAGE``, no ``gh`` call) when no author
    list is configured: autonomous picking with no list would make every issue
    eligible. A single-issue check or ``--claim`` acts on an issue the caller
    already chose, so it proceeds and reports the author check as not
    applicable, the same reading the PreToolUse handler takes.
    """
    if take_over and not claim:
        stderr.write("--take-over needs --claim\n")
        return EXIT_USAGE
    if park:
        if number is None:
            stderr.write("--park needs an issue number\n")
            return EXIT_USAGE
        if claim or list_eligible:
            stderr.write("--park cannot be combined with --claim or --list-eligible\n")
            return EXIT_USAGE
        return _park(number, service, stdout, stderr, workable_cache, runner)
    if list_eligible:
        if not AuthorWhitelistCheck(approved).is_configured:
            stderr.write(
                "refusing to list eligible issues: no approved_issue_authors configured. Set it "
                "under handlers.pre_tool_use.github_issue_assignment_guard.options in "
                ".claude/hooks-daemon.yaml; an unconfigured list would make every issue "
                "eligible.\n"
            )
            return EXIT_USAGE
        return _list_eligible(as_json, approved, service, stdout, stderr, workable_cache, runner)
    if number is None:
        stderr.write("an issue number is required (or use --list-eligible)\n")
        return EXIT_USAGE
    return _check_one(
        number,
        claim,
        take_over,
        as_json,
        approved,
        service,
        stdout,
        stderr,
        workable_cache,
        runner,
    )
