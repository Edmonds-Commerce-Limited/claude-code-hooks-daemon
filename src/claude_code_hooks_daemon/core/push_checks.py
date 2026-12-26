"""A project's own cheap checks at push time: ``branches.push_checks`` (GitHub #1015).

The git ``pre-push`` hook runs a declared command when a commit being pushed to a branch
touches one of its paths. Only a command that ran and failed refuses the push. One that
gives no verdict (it cannot start, it runs out of time, or the pushed commit is not the one
checked out) is named and lets the push through: the hook must never brick every push.
"""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchPushCheckConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, RELOCATING_VARIABLES, run_git
from claude_code_hooks_daemon.utils.path_exclusion import path_matches_globs

#: ``<local ref> <local sha> <remote ref> <remote sha>``, as git feeds the hook.
_LINE_WORDS: Final[int] = 4
#: The last characters of a failed command's output that the refusal shows.
_MAX_OUTPUT: Final[int] = 4000


@dataclass(frozen=True)
class PushCheckResult:
    """Why the push is refused, or None, and what the person pushing should know."""

    refusal: str | None = None
    notes: tuple[str, ...] = ()


def _pushed_branches(lines: Sequence[str]) -> list[tuple[str, str]]:
    """``(pushed commit, commit the remote has)`` of each branch pushed, not deleted."""
    found: list[tuple[str, str]] = []
    for line in lines:
        words = line.split()
        if len(words) != _LINE_WORDS or not words[2].startswith(HEADS_PREFIX):
            continue
        if set(words[1]) != {"0"}:
            found.append((words[1], words[3]))
    return found


def _touched_paths(repo: Path, tip: str, remote_tip: str) -> list[str] | None:
    """Every path the pushed commits touch, or None when git cannot list them.

    A commit the remote has but this clone lacks, and a new branch, are measured from what
    the remote-tracking refs hold. A merge is compared with each parent, so what it brings
    in counts even when the merged branch was pushed before.
    """
    known = run_git(repo, "cat-file", "-e", f"{remote_tip}^{{commit}}", timeout=Timeout.GIT_CONTEXT)
    held = [remote_tip] if known.returncode == 0 else ["--remotes"]
    listed = run_git(
        repo,
        "log",
        "-m",
        "-z",
        "--name-only",
        "--no-renames",
        "--format=",
        tip,
        "--not",
        *held,
        timeout=Timeout.GIT_WORKTREE_LISTING_MAX,
    )
    if listed.returncode != 0:
        return None
    return sorted({path.strip("\n") for path in listed.stdout.split("\0")} - {""})


def _run(repo: Path, check: BranchPushCheckConfig) -> PushCheckResult:
    """Run one check in the work tree, without the git variables the hook was given."""
    environment = {k: v for k, v in os.environ.items() if k not in RELOCATING_VARIABLES}
    try:
        done = subprocess.run(
            shlex.split(check.command),
            cwd=repo,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            timeout=check.timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired:
        why = f"did not finish in {check.timeout_seconds} s"
        return PushCheckResult(notes=(f"the check `{check.name}` {why}; nothing was judged",))
    except OSError as exc:
        why = f"could not be started: {exc}"
        return PushCheckResult(notes=(f"the check `{check.name}` {why}; nothing was judged",))
    if done.returncode == 0:
        return PushCheckResult()
    return PushCheckResult(
        refusal=(
            f"The check `{check.name}` (branches.push_checks) failed with exit "
            f"{done.returncode}. Run it with `{check.command}`, correct what it names, "
            f"commit and push again.\n{done.stdout[-_MAX_OUTPUT:].rstrip()}"
        )
    )


def run_push_checks(
    repo: Path, lines: Sequence[str], checks: Sequence[BranchPushCheckConfig]
) -> PushCheckResult:
    """Run each check whose paths the push touches, once; the first red one refuses."""
    pushed = _pushed_branches(lines) if checks else []
    if not pushed:
        return PushCheckResult()
    head = run_git(repo, "rev-parse", "HEAD", timeout=Timeout.GIT_CONTEXT).stdout.strip()
    touched: list[str] = []
    elsewhere: list[str] = []
    notes: list[str] = []
    for tip, remote_tip in pushed:
        paths = _touched_paths(repo, tip, remote_tip)
        if paths is None:
            notes.append(f"the paths of {tip[:12]} could not be listed; no push check judged it")
            continue
        (touched if tip == head else elsewhere).extend(paths)
    ran = False
    for check in checks:
        if any(path_matches_globs(path, check.paths) for path in touched):
            ran = True
            result = _run(repo, check)
            notes.extend(result.notes)
            if result.refusal is not None:
                return PushCheckResult(result.refusal, tuple(notes))
        elif any(path_matches_globs(path, check.paths) for path in elsewhere):
            notes.append(
                f"the check `{check.name}` was not run: the pushed commit is not checked out here"
            )
    if ran:
        changed = run_git(
            repo, "diff", "--quiet", "HEAD", "--", timeout=Timeout.GIT_WORKTREE_LISTING_MAX
        )
        if changed.returncode != 0:
            notes.append("the push checks also saw uncommitted changes in this work tree")
    return PushCheckResult(notes=tuple(notes))
