"""A project's own cheap checks at push time: ``branches.push_checks`` (GitHub #1015).

The git ``pre-push`` hook runs a declared command when a commit being pushed to a branch
touches one of its paths. Only a command that ran and failed refuses the push. One that
gives no verdict (it cannot start, it is killed, it runs out of time, or the pushed commit is not the one
checked out) is named and lets the push through: the hook must never brick every push.
"""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import tempfile
import threading
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import FrameType
from typing import IO, Final

from claude_code_hooks_daemon.config.models import BranchPushCheckConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils import linear_shlex
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, RELOCATING_VARIABLES, run_git
from claude_code_hooks_daemon.utils.path_exclusion import path_matches_globs
from claude_code_hooks_daemon.utils.safe_signal import (
    RefusedSignalTarget,
    signal_own_session_group,
)

logger = logging.getLogger(__name__)

#: ``<local ref> <local sha> <remote ref> <remote sha>``, as git feeds the hook.
_LINE_WORDS: Final[int] = 4
#: What a shell or ``env`` exits with when the program it was given cannot run or is not there.
_NOT_STARTED: Final[frozenset[int]] = frozenset({126, 127})
#: A shell adds this to the number of the signal that ended its command.
_SIGNAL_EXIT: Final[int] = 128
_KILLED: Final[frozenset[int]] = frozenset(
    {_SIGNAL_EXIT + signal.SIGKILL, _SIGNAL_EXIT + signal.SIGTERM}
)
#: The last bytes of a failed command's output that the refusal shows.
_MAX_OUTPUT: Final[int] = 4000


@dataclass(frozen=True)
class PushCheckResult:
    """Why the push is refused, or None, and what the person pushing should know."""

    refusal: str | None = None
    notes: tuple[str, ...] = ()


@dataclass(frozen=True)
class PushedBranch:
    """A branch as the push names it on the remote; ``remote_tip`` is all zeros for a new one."""

    name: str
    tip: str
    remote_tip: str


def pushed_branches(lines: Sequence[str]) -> list[PushedBranch]:
    """Each branch the push writes, from git's pre-push lines; a deleted one is left out."""
    found: list[PushedBranch] = []
    for line in lines:
        words = line.split()
        if len(words) != _LINE_WORDS or not words[2].startswith(HEADS_PREFIX):
            continue
        if set(words[1]) != {"0"}:
            found.append(PushedBranch(words[2].removeprefix(HEADS_PREFIX), words[1], words[3]))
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


def _stop(process: subprocess.Popen[bytes]) -> None:
    """Kill the check with everything it started, and reap it."""
    try:
        signal_own_session_group(process, signal.SIGKILL)
    except ProcessLookupError as exc:
        log_and_continue(logger, exc, reason="the check had ended by itself", level=logging.DEBUG)
    except RefusedSignalTarget as exc:
        log_and_continue(logger, exc, reason="only the check's own process group is stopped")
    process.wait()


@contextmanager
def _ending_signals_raise() -> Iterator[None]:
    """SIGTERM and SIGHUP end this process by an exception, so that a check is stopped too.

    The check runs in a session of its own, which a signal to the push does not reach.
    """

    def end(number: int, _frame: FrameType | None) -> None:
        raise SystemExit(_SIGNAL_EXIT + number)

    if threading.current_thread() is not threading.main_thread():
        yield
        return
    before = {number: signal.signal(number, end) for number in (signal.SIGTERM, signal.SIGHUP)}
    try:
        yield
    finally:
        for number, handler in before.items():
            signal.signal(number, handler)


def _exit_of(repo: Path, check: BranchPushCheckConfig, output: IO[bytes]) -> int | None:
    """Run the command; its exit status, or None when its time ran out.

    Output goes to a file, not a pipe: a process the command left behind could hold a pipe
    open past the command's own end.
    """
    environment = {k: v for k, v in os.environ.items() if k not in RELOCATING_VARIABLES}
    with _ending_signals_raise():
        process = subprocess.Popen(
            linear_shlex.split(check.command),
            cwd=repo,
            env=environment,
            stdin=subprocess.DEVNULL,
            stdout=output,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
        try:
            return process.wait(check.timeout_seconds)
        except subprocess.TimeoutExpired as exc:
            log_and_continue(logger, exc, reason="a check out of time is stopped and said so")
            _stop(process)
            return None
        except BaseException:
            _stop(process)
            raise


def _no_verdict(status: int | None, check: BranchPushCheckConfig) -> str | None:
    """Why an exit says nothing about the pushed files, or None when it is a verdict."""
    if status is None:
        return f"did not finish in {check.timeout_seconds} s"
    if status in _NOT_STARTED:
        return f"could not be started (exit {status})"
    if status < 0 or status in _KILLED:
        return f"was stopped by a signal (exit {status})"
    return None


def _run(repo: Path, check: BranchPushCheckConfig) -> PushCheckResult:
    """Run one check in the work tree, without the git variables the hook was given."""
    with tempfile.TemporaryFile() as output:
        try:
            status = _exit_of(repo, check, output)
        except OSError as exc:
            why: str | None = f"could not be started: {exc}"
            status = None
        else:
            why = _no_verdict(status, check)
        if why is not None:
            return PushCheckResult(notes=(f"the check `{check.name}` {why}; nothing was judged",))
        if status == 0:
            return PushCheckResult()
        output.seek(max(output.seek(0, os.SEEK_END) - _MAX_OUTPUT, 0))
        shown = output.read().decode("utf-8", errors="replace").rstrip()
    return PushCheckResult(
        refusal=(
            f"The check `{check.name}` (branches.push_checks) failed with exit {status}. Run "
            f"it with `{check.command}`, correct what it names, commit and push again.\n{shown}"
        )
    )


def run_push_checks(
    repo: Path, lines: Sequence[str], checks: Sequence[BranchPushCheckConfig]
) -> PushCheckResult:
    """Run each check whose paths the push touches, once; the first red one refuses."""
    pushed = pushed_branches(lines) if checks else []
    if not pushed:
        return PushCheckResult()
    head = run_git(repo, "rev-parse", "HEAD", timeout=Timeout.GIT_CONTEXT).stdout.strip()
    touched: list[str] = []
    elsewhere: list[str] = []
    notes: list[str] = []
    for branch in pushed:
        tip = branch.tip
        paths = _touched_paths(repo, tip, branch.remote_tip)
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
