"""The link from a code commit to the plans branch (Plan 00649, Task 2.4).

A code commit carries two trailers, written by the ``commit-msg`` hook that
``plans mount`` installs:

- ``Plan-Commit: <sha>``, the local plans tip when the commit was made;
- ``Plan-Number: NNNNN``, only on a branch named ``plan-NNNNN-*``.

Trailers survive merge, rebase, cherry-pick and push with no configuration
(T2b to T2f); the keys are not prefixes of one another (T2g, T2h). A stamp never
refuses a commit: when the branch's plan has uncommitted edits it warns that the
stamped state is older than the work. ``plan-state`` reads the trailers back.
Everything here is a no-op in ``tree`` storage.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.handlers.utils.plan_numbering import default_remote
from claude_code_hooks_daemon.plans_meta import PlansError, PlansMeta, push_plans
from claude_code_hooks_daemon.utils.git_repo import run_git

PLAN_COMMIT_KEY: Final[str] = "Plan-Commit"
PLAN_NUMBER_KEY: Final[str] = "Plan-Number"

_TIMEOUT: Final[float] = Timeout.GIT_WORKTREE
_PLAN_BRANCH: Final[re.Pattern[str]] = re.compile(r"^plan-(\d{1,5})(?:-|$)")
_FOLDER: Final[re.Pattern[str]] = re.compile(r"^(\d{1,5})-")
_SHA: Final[re.Pattern[str]] = re.compile(r"^[0-9a-f]{7,64}$")
# A squash merge keeps the trailer's text but not its position (T2e).
_BODY_PLAN_COMMIT: Final[re.Pattern[str]] = re.compile(
    rf"^{PLAN_COMMIT_KEY}:\s*([0-9a-f]{{7,64}})\s*$", re.MULTILINE
)
_ARCHIVE_FOLDERS: Final[tuple[str, ...]] = ("", "Completed/", "Cancelled/")
_PLAN_DOC: Final[str] = "PLAN.md"
_NUMBER_WIDTH: Final[int] = 5
_PUSH_LINE_FIELDS: Final[int] = 4
_RECORD_SEPARATOR: Final[str] = "\x1e"
_SCISSORS: Final[str] = "------------------------ >8 ------------------------"


@dataclass(frozen=True)
class PlanState:
    """A plan as it stood on the plans branch when a code commit was made."""

    code_commit: str
    plan_number: int
    plan_commit: str
    plan_path: str
    plan_text: str
    plans_commits_since_parent: tuple[str, ...]


def _git_out(cwd: Path, *args: str) -> str | None:
    result = run_git(cwd, *args, timeout=_TIMEOUT)
    return result.stdout if result.returncode == 0 else None


def branch_plan_number(branch: str | None) -> int | None:
    """The plan number a ``plan-NNNNN-*`` branch names, else ``None``."""
    if branch is None:
        return None
    match = _PLAN_BRANCH.match(branch)
    return int(match.group(1)) if match else None


def _current_branch(checkout: Path) -> str | None:
    out = _git_out(checkout, "symbolic-ref", "--quiet", "--short", "HEAD")
    return out.strip() if out else None


def _plans_tip(meta: PlansMeta) -> str | None:
    out = _git_out(
        meta.main_checkout, "rev-parse", "--verify", "--quiet", f"refs/heads/{meta.branch}"
    )
    return out.strip() if out else None


def _warn_if_plan_uncommitted(meta: PlansMeta, number: int) -> None:
    if not meta.worktree.is_dir():
        return
    folders = [
        entry.name
        for entry in meta.worktree.iterdir()
        if entry.is_dir() and (match := _FOLDER.match(entry.name)) and int(match.group(1)) == number
    ]
    for folder in folders:
        status = _git_out(meta.worktree, "status", "--porcelain", "--", folder)
        if status:
            print(
                f"WARNING: plan {number:0{_NUMBER_WIDTH}d} has uncommitted edits on the "
                f"{meta.branch} branch, so this commit's {PLAN_COMMIT_KEY} names an older "
                f"plan state. Run `hooks-daemon plans commit {folder} -m ...` first if the "
                "commit should point at them.",
                file=sys.stderr,
            )


def _comment_char(cwd: Path) -> str:
    configured = (_git_out(cwd, "config", "--get", "core.commentChar") or "").strip()
    return configured if configured and configured != "auto" else "#"


def _is_aborted(cwd: Path, text: str) -> bool:
    """True when git will abort this message as empty once comments are stripped.

    ``commit-msg`` runs BEFORE that check, so a trailer added to an emptied
    message would turn the user's abort into a commit. Text below the
    ``commit -v`` scissors line is the diff, never the message.
    """
    comment = _comment_char(cwd)
    for line in text.splitlines():
        if line.startswith(comment):
            if _SCISSORS in line:
                break
            continue
        if line.strip():
            return False
    return True


def stamp_message(meta: PlansMeta, message_file: Path) -> None:
    """Write the plan trailers into a commit message file.

    An existing stamp is kept, so a reword or amend that reruns the hook does
    not move the link the commit was first made with. Does nothing in ``tree``
    storage, before the plans branch exists, or on a message git will abort.

    Raises:
        PlansError: git could not rewrite the message file.
    """
    if not meta.enabled:
        return
    tip = _plans_tip(meta)
    if tip is None:
        return
    if _is_aborted(meta.project_root, message_file.read_text(errors="replace")):
        return
    number = branch_plan_number(_current_branch(meta.project_root))
    trailers = [f"{PLAN_COMMIT_KEY}: {tip}"]
    if number is not None:
        trailers.insert(0, f"{PLAN_NUMBER_KEY}: {number:0{_NUMBER_WIDTH}d}")
    args = ["interpret-trailers", "--in-place", "--if-exists", "doNothing"]
    for trailer in trailers:
        args += ["--trailer", trailer]
    result = run_git(meta.project_root, *args, str(message_file), timeout=_TIMEOUT)
    if result.returncode != 0:
        raise PlansError(f"could not stamp the commit message: {result.stderr.strip()}")
    if number is not None:
        _warn_if_plan_uncommitted(meta, number)


def _trailer(cwd: Path, commit: str, key: str) -> str | None:
    out = _git_out(cwd, "log", "-1", f"--format=%(trailers:key={key},valueonly)", commit, "--")
    values = [line.strip() for line in (out or "").splitlines() if line.strip()]
    return values[-1] if values else None


def _stamped_commit(cwd: Path, commit: str) -> str | None:
    value = _trailer(cwd, commit, PLAN_COMMIT_KEY)
    if value is not None and _SHA.match(value):
        return value
    body = _git_out(cwd, "log", "-1", "--format=%B", commit, "--")
    found = _BODY_PLAN_COMMIT.findall(body or "")
    return found[-1] if found else None


def _plan_folder(cwd: Path, plan_commit: str, number: int) -> str | None:
    for archive in _ARCHIVE_FOLDERS:
        listing = _git_out(
            cwd, "ls-tree", "--name-only", f"{plan_commit}:{archive}" if archive else plan_commit
        )
        for name in (listing or "").splitlines():
            match = _FOLDER.match(name)
            if match and int(match.group(1)) == number:
                return f"{archive}{name}"
    return None


def plan_state(meta: PlansMeta, commit: str, number: int | None = None) -> PlanState:
    """The plan a code commit was made against, read from its trailers.

    ``number`` names the plan when the commit's branch named none.

    Raises:
        PlansError: The commit is unknown or carries no ``Plan-Commit``, no plan
            number is known, the stamped commit is not in this clone (fetch the
            plans branch), or that plan is not on it.
    """
    cwd = meta.main_checkout
    resolved = _git_out(cwd, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}")
    if resolved is None:
        raise PlansError(f"{commit} is not a commit in this repository")
    code_commit = resolved.strip()
    plan_commit = _stamped_commit(cwd, code_commit)
    if plan_commit is None:
        raise PlansError(f"{commit} has no {PLAN_COMMIT_KEY} trailer; it was not stamped")
    if number is None:
        stamped_number = _trailer(cwd, code_commit, PLAN_NUMBER_KEY)
        if stamped_number is None or not stamped_number.isdigit():
            raise PlansError(
                f"{commit} carries no {PLAN_NUMBER_KEY}; name the plan: plan-state {commit} NNNNN"
            )
        number = int(stamped_number)
    if _git_out(cwd, "cat-file", "-e", f"{plan_commit}^{{commit}}") is None:
        raise PlansError(
            f"{PLAN_COMMIT_KEY} {plan_commit[:12]} is not in this clone; fetch the "
            f"{meta.branch} branch first"
        )
    folder = _plan_folder(cwd, plan_commit, number)
    if folder is None:
        raise PlansError(
            f"plan {number:0{_NUMBER_WIDTH}d} is not on {meta.branch} at {plan_commit[:12]}"
        )
    path = f"{folder}/{_PLAN_DOC}"
    text = _git_out(cwd, "show", f"{plan_commit}:{path}")
    if text is None:
        raise PlansError(f"{path} is missing at {plan_commit[:12]}")
    parent_stamp = (
        _stamped_commit(cwd, f"{code_commit}^")
        if _git_out(cwd, "rev-parse", "--verify", "--quiet", f"{code_commit}^") is not None
        else None
    )
    since: tuple[str, ...] = ()
    if parent_stamp is not None and parent_stamp != plan_commit:
        listing = _git_out(cwd, "rev-list", f"{parent_stamp}..{plan_commit}")
        since = tuple(line for line in (listing or "").splitlines() if line)
    return PlanState(code_commit, number, plan_commit, path, text, since)


def _pushed_stamps(cwd: Path, local_sha: str, remote_sha: str) -> set[str]:
    """The ``Plan-Commit`` values of the commits one pushed ref publishes.

    One ``git log`` reads every message in the range, so a long first push costs
    one process, not one per commit. The range is what is new to the remote ref,
    or to every remote-tracking ref when the remote ref is being created.
    """
    if set(remote_sha) == {"0"}:
        range_args = [local_sha, "--not", "--remotes"]
    else:
        range_args = [f"{remote_sha}..{local_sha}"]
    out = _git_out(cwd, "log", f"--format={_RECORD_SEPARATOR}%B", *range_args, "--")
    stamps: set[str] = set()
    for message in (out or "").split(_RECORD_SEPARATOR):
        found = _BODY_PLAN_COMMIT.findall(message)
        if found:
            stamps.add(found[-1])
    return stamps


def _unpublished_stamps(meta: PlansMeta, lines: Sequence[str], published_ref: str) -> set[str]:
    cwd = meta.main_checkout
    has_published = _git_out(cwd, "rev-parse", "--verify", "--quiet", published_ref) is not None
    stamps: set[str] = set()
    for line in lines:
        fields = line.split()
        if len(fields) != _PUSH_LINE_FIELDS:
            continue
        _local_ref, local_sha, remote_ref, remote_sha = fields
        if set(local_sha) == {"0"} or remote_ref == f"refs/heads/{meta.branch}":
            continue
        stamps |= _pushed_stamps(cwd, local_sha, remote_sha)
    if not has_published:
        return stamps
    return {
        stamp
        for stamp in stamps
        if run_git(
            cwd, "merge-base", "--is-ancestor", stamp, published_ref, timeout=_TIMEOUT
        ).returncode
        != 0
    }


def publish_stamped_plans(meta: PlansMeta, lines: Sequence[str]) -> str | None:
    """Push the plans branch first when a code push names plans commits it lacks.

    ``lines`` are the ``<local ref> <local sha> <remote ref> <remote sha>`` lines
    git hands a ``pre-push`` hook. A ``Plan-Commit`` that is not on the remote's
    plans branch would name a commit no other clone can read (T2f), so ``plans
    push`` runs first. It never refuses the code push: a failure comes back as a
    warning, and the stop guard keeps reporting the unpushed plans commits.

    Returns:
        A line for the hook to print, or ``None`` when nothing was needed.
    """
    if not meta.enabled:
        return None
    remote = default_remote(meta.main_checkout)
    if remote is None:
        return None
    unpublished = _unpublished_stamps(meta, lines, f"refs/remotes/{remote}/{meta.branch}")
    if not unpublished:
        return None
    try:
        report = push_plans(meta)
    except PlansError as exc:
        return (
            f"{len(unpublished)} {PLAN_COMMIT_KEY} trailer(s) in this push name {meta.branch} "
            f"commits not on {remote}, and `hooks-daemon plans push` failed: {exc}. The code "
            f"push goes ahead; run `hooks-daemon plans push` once it can reach {remote}."
        )
    return f"published {meta.branch} before this push: {report.note}"
