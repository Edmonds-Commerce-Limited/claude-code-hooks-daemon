"""First-class git repository access (Plan 00113).

A single, bounded home for the git subprocess calls the daemon needs: resolve
the enclosing repo of a path, and read/write ``git config --local`` values.

SOLID:

- **Single Responsibility**: this module's only job is talking to git. Callers
  express intent (resolve / read_config / write_config) and never own argv,
  timeouts, or the None-on-failure convention.
- **Open/Closed**: new git operations are added as methods on :class:`GitRepo`,
  not by re-implementing ``subprocess.run(["git", ...])`` in each caller.
- **Dependency Inversion**: handlers and utilities depend on this typed
  surface, not on subprocess internals. Typed facades (e.g. a plan-number
  counter that returns ``int``) layer on top of ``read_config`` → ``str | None``.

:func:`project_path_is_protected` (Plan 00412) is the one predicate every
content-reading walker in this codebase applies to its candidate set, WHETHER
that set came from git (:func:`git_visible_paths`, which filters through it
already) or from a plain filesystem walk with no git truth to filter by (the
not-a-git-repository fallback several callers fall back to). A single owner
means the protected-path check cannot drift between the two routes.
"""

from __future__ import annotations

import errno
import logging
import os
import selectors
import shutil
import signal
import stat as stat_module
import subprocess  # nosec B404 — only ever runs the trusted system ``git`` binary
import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Final, Protocol, TypeVar

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.path_containment import path_is_relative_to, path_relative_to
from claude_code_hooks_daemon.utils.path_predicates import path_exists
from claude_code_hooks_daemon.utils.realpath import realpath
from claude_code_hooks_daemon.utils.safe_signal import (
    RefusedSignalTarget,
    signal_own_session_group,
)
from claude_code_hooks_daemon.utils.secret_file_matching import (
    path_is_protected,
    resolve_configured_patterns,
)

if TYPE_CHECKING:
    from claude_code_hooks_daemon.config.models import PlanWorkflowConfig

logger = logging.getLogger(__name__)

#: What a git call returns. Callers that only NAME the type import this alias, so
#: the one trusted ``subprocess`` import above stays the only one in the git layer.
GitResult = subprocess.CompletedProcess[str]

#: ``git status`` is not a read. It refreshes the index and writes it back,
#: which acquires ``.git/index.lock`` — so a daemon merely ASKING whether a file
#: is dirty contends for the lock with the agent working in the same tree, and a
#: holder killed mid-flight leaves the lock orphaned. This variable tells git to
#: skip operations needing an OPTIONAL lock; locks a command genuinely requires
#: are still taken, so it is safe on writes as well as reads (Plan 00246).
_OPTIONAL_LOCKS_VAR: Final[str] = "GIT_OPTIONAL_LOCKS"
_OPTIONAL_LOCKS_DECLINED: Final[str] = "0"

#: A replace ref or a legacy ``info/grafts`` entry makes git show a commit that is
#: not the one stored: a content commit can read as empty, or the default can read
#: as descending from a branch. Delete proofs read through these would delete real
#: content (Plan 00622 D2), so no daemon git call reads through either.
#: ``GIT_NO_REPLACE_OBJECTS`` does not disable grafts, so the graft file is pointed
#: beneath ``/dev/null``, where no file can exist and git reads none, silently.
#: This does NOT cover the commit-graph, a cache git may fill a walked commit's tree
#: and parents from (and which ``GIT_NO_REPLACE_OBJECTS`` re-enables). A proof that
#: must not trust it turns it off and confirms against ``cat-file`` (``branch_park``).
_REAL_OBJECTS_ENV: Final[Mapping[str, str]] = {
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_GRAFT_FILE": "/dev/null/no-grafts",
}

#: Git starts its own automatic maintenance or gc after some commands, and that
#: runs ``git worktree prune`` with none of this daemon's loss checks. No daemon
#: git call may trigger it, so every spawned git carries these settings.
GIT_NO_AUTO_MAINTENANCE_ARGS: Final[tuple[str, ...]] = (
    "-c",
    "gc.auto=0",
    "-c",
    "maintenance.auto=false",
)
#: A ``git diff`` of the working tree refreshes the index and takes its lock for that even
#: when :data:`_OPTIONAL_LOCKS_VAR` declines it (#1100). With ``--quiet`` the refresh can be
#: turned off. A listing needs it: without it git also names files whose time alone changed.
_DIFF: Final[str] = "diff"
_QUIET: Final[str] = "--quiet"
_QUIET_DIFF_ARGS: Final[tuple[str, ...]] = ("-c", "diff.autoRefreshIndex=false")
#: Commands that only read, so that no lock of theirs can be left behind. ``diff`` is judged by
#: its arguments; every other command counts as one that may write.
_READ_ONLY_COMMANDS: Final[frozenset[str]] = frozenset(
    {
        "blame",
        "cat-file",
        "check-attr",
        "check-ignore",
        "check-ref-format",
        "cherry",
        "count-objects",
        "describe",
        "diff-files",
        "diff-index",
        "diff-tree",
        "for-each-ref",
        "grep",
        "log",
        "ls-files",
        "ls-remote",
        "ls-tree",
        "merge-base",
        "name-rev",
        "patch-id",
        "rev-list",
        "rev-parse",
        "show",
        "show-ref",
        "status",
        "var",
        "version",
    }
)
#: Options that make a command which can also write one that only reads.
_READING_OPTIONS: Final[Mapping[str, frozenset[str]]] = {
    "branch": frozenset({"--list", "--show-current"}),
    "config": frozenset({"--get", "--get-all", "--get-regexp", "--list"}),
}
#: The same as a word, which only counts as the first one after the command's options: a
#: later one is a value (``git worktree remove list``).
_READING_WORDS: Final[Mapping[str, frozenset[str]]] = {
    "notes": frozenset({"list", "show"}),
    "reflog": frozenset({"show"}),
    "remote": frozenset({"get-url"}),
    "stash": frozenset({"list"}),
    "worktree": frozenset({"list"}),
}
#: Commands that read what one name holds, and write once they are given a value too or an
#: option beyond :data:`_PLAIN_OPTIONS`.
_READ_ONE_NAME: Final[frozenset[str]] = frozenset({"config", "symbolic-ref"})
_REMOTE: Final[str] = "remote"  # lists the names when it is given no word
_PLAIN_OPTIONS: Final[frozenset[str]] = frozenset({"--local", "--quiet", "--short", "-q", "-z"})
#: How long a git that ran out of time gets to remove its lock before it is killed.
_LOCK_RELEASE_SECONDS: Final[float] = 2.0
#: ``git fetch`` also takes the setting as a flag (git 2.29 and later).
NO_AUTO_MAINTENANCE_FETCH_FLAG: Final[str] = "--no-auto-maintenance"
_FETCH_FLAG_NAME: Final[str] = "no-auto-maintenance"
_FETCH: Final[str] = "fetch"
#: Exit status git gives an option it does not know.
_GIT_USAGE_ERROR: Final[int] = 129

#: Every ``git diff`` or ``git status`` that decides whether work would be lost
#: passes this. Without it git drops a submodule's row when the TRACKED
#: ``.gitmodules`` says ``ignore = all`` or any config level sets
#: ``diff.ignoreSubmodules = all``, so a pointer change reads as no change. The
#: flag outranks both. ``git cherry`` takes no such flag: its patch-ids stay blind.
SEE_SUBMODULES: Final[str] = "--ignore-submodules=none"

#: Every ``git status`` that decides whether work would be lost passes this too: the
#: repository setting ``status.showUntrackedFiles=no`` otherwise hides untracked files,
#: so a tree holding work never added reads as clean. The flag outranks the setting.
SEE_UNTRACKED: Final[str] = "--untracked-files=all"


def worktree_remove_argv(path: Path | str, *, force: bool = False) -> tuple[str, ...]:
    """The argv of an automatic ``git worktree remove`` of ``path``.

    ``git worktree remove`` obeys ``status.showUntrackedFiles=no`` and then deletes
    untracked files instead of refusing, so the no-force backstop would fail under that
    setting. The leading ``-c`` outranks it. Every automatic removal builds its argv here.
    """
    return (
        "-c",
        "status.showUntrackedFiles=all",
        "worktree",
        "remove",
        *(("--force",) if force else ()),
        str(path),
    )


#: Each of these points git at a repository, work tree or index other than the
#: one ``-C <cwd>`` names. Shared with ``git_invocation_directory``, which denies
#: an agent's git command that sets one.
RELOCATING_VARIABLES: Final[frozenset[str]] = frozenset(
    {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"}
)


class IsolatedGitEnv(Mapping[str, str]):
    """Variables for a git run that must inherit NO ``GIT_*`` from the caller.

    A plain mapping is laid over the inherited environment. This type marks the
    variables as the whole git part of it instead: :func:`_child_environment`
    drops every inherited ``GIT_*`` (``GIT_CONFIG_PARAMETERS``, ``GIT_EXEC_PATH``,
    ``GIT_ALTERNATE_OBJECT_DIRECTORIES``...) before applying them. Used for git run
    inside an untrusted nested repository, where an inherited command-valued
    setting would bypass the config allowlist (Plan 00627 D-EXEC 1). The marker is
    a type, so a test runner forwarding ``env=env`` keeps it; a ``dict`` copy
    loses it.
    """

    def __init__(self, values: Mapping[str, str]) -> None:
        self._values: dict[str, str] = dict(values)

    def __getitem__(self, key: str) -> str:
        return self._values[key]

    def __iter__(self) -> Iterator[str]:
        return iter(self._values)

    def __len__(self) -> int:
        return len(self._values)


#: Reported when git (or ``ssh -G``) could not be run at all (absent binary). Mirrors
#: the shell's "command not found" so callers branching on ``returncode`` need no
#: special case for it.
PROCESS_UNAVAILABLE: Final[int] = 127
_GIT_UNAVAILABLE: Final[int] = PROCESS_UNAVAILABLE

#: Reported when git ran out of time. Mirrors ``timeout(1)``'s status, and is
#: its own value so a gate that fails closed can tell "retry, the host is
#: loaded" from "git is absent or said no" (ledger 00474 N346).
GIT_TIMED_OUT: Final[int] = 124

_SSH: Final[str] = "ssh"
#: ``ssh -G`` prints the resolved configuration for a host and connects to nothing.
_SSH_PRINT_CONFIG: Final[str] = "-G"

#: What running git can raise (non-zero exit, timeout, missing binary), so callers need not import subprocess.
GIT_COMMAND_ERRORS: Final[tuple[type[BaseException], ...]] = (OSError, subprocess.SubprocessError)

#: Local branches live under this. Ask git about a branch with the FULL ref and
#: read listings back with ``%(refname)``, never ``%(refname:short)`` — see
#: :func:`branch_ref` and :func:`strip_branch_ref` for why a bare name is unsafe.
#: Shared here rather than per-module so the two callers cannot drift apart.
HEADS_PREFIX: Final[str] = "refs/heads/"

#: A work branch made by hand or by the coordinator (CLAUDE/Worktree.md).
WORKTREE_BRANCH_PREFIX: Final[str] = "worktree-"
#: A work branch made by an `isolation: worktree` agent dispatch (`agent-<hex>-<hex>`).
AGENT_BRANCH_PREFIX: Final[str] = "agent-"
#: Every work branch shape. The WIP limit counts them all and a merge of any is
#: judged for recorded QA (ledger 00474 N379: agent branches were missed by both).
WORK_BRANCH_PREFIXES: Final[tuple[str, ...]] = (WORKTREE_BRANCH_PREFIX, AGENT_BRANCH_PREFIX)

#: ``git config --get-regexp`` key pattern for every remote's URL.
_REMOTE_URL_KEY_PATTERN: Final[str] = r"^remote\..*\.url$"


def branch_ref(name: str) -> str:
    """The fully-qualified ref for local branch ``name``.

    Every git command that is asked about a branch must be asked with this, never
    with the bare name. A bare refname is AMBIGUOUS and git resolves a same-named
    tag ahead of the branch, so a caller can end up evaluating the tag while
    acting on the branch. That is not theoretical: with a tag ``x``
    patch-equivalent to a protected ref and a branch ``x`` holding the only copy
    of a file, the branch-safety proof engine reported ``patch-equivalent`` and
    force-deleted (Plan 00254, reproduced).

    The one exception is ``<name>@{upstream}``, which git only accepts with the
    SHORT name and which is branch-specific anyway, so it cannot be hijacked.
    """
    return f"{HEADS_PREFIX}{name}"


def strip_branch_ref(refname: str) -> str:
    """The bare branch name from a full ``refs/heads/...`` refname.

    The read counterpart of :func:`branch_ref`: list branches with
    ``--format=%(refname)`` and strip, never with ``%(refname:short)``. ``:short``
    yields the shortest UNAMBIGUOUS name, so a branch sharing its name with a tag
    comes back as ``heads/<name>`` — a string that is not a branch name and that
    no git command accepts, which silently breaks every ``<name> in ...`` test and
    every ``git branch -d <name>`` a caller offers a human (Plan 00254/00255).
    """
    return refname.removeprefix(HEADS_PREFIX)


_WORKTREE_LINE_PREFIX: Final[str] = "worktree "
_BRANCH_LINE_PREFIX: Final[str] = "branch " + HEADS_PREFIX
_HEAD_LINE_PREFIX: Final[str] = "HEAD "
_LOCKED_MARKER: Final[str] = "locked"
_PRUNABLE_MARKER: Final[str] = "prunable"
_BARE_MARKER: Final[str] = "bare"


@dataclass(frozen=True)
class WorktreeRecord:
    """One ``git worktree list --porcelain`` record.

    Attributes:
        path: Where git says the worktree is.
        branch: The bare branch it has checked out, or None when detached.
        locked: Whether it carries a ``locked`` line (a deliberate hold).
        prunable: Whether git marks it ``prunable`` (its directory is gone).
        bare: Whether it is the bare repository itself (a ``bare`` line).
        lock_reason: The text after ``locked`` (``""`` for a lock with no
            reason), or None when the record is not locked.
        head: The commit its ``HEAD`` line names (read from git's admin entry,
            so present even when the directory is gone), or None.
    """

    path: Path
    branch: str | None
    locked: bool
    prunable: bool
    bare: bool = False
    lock_reason: str | None = None
    head: str | None = None


_C_ESCAPES: Final[dict[str, int]] = {
    "a": 0x07,
    "b": 0x08,
    "f": 0x0C,
    "n": 0x0A,
    "r": 0x0D,
    "t": 0x09,
    "v": 0x0B,
    '"': 0x22,
    "\\": 0x5C,
}


def _c_unquote(text: str) -> str:
    """Undo git's C-style quoting of a porcelain value (``"..."`` with escapes).

    Git quotes a value holding non-ASCII bytes, ``"`` or ``\\`` (quote.c
    ``quote_c_style``): bytes above 0x7f become ``\\ooo`` octal. A value that
    is not wholly enclosed in quotes is returned unchanged.
    """
    if len(text) < 2 or not (text.startswith('"') and text.endswith('"')):
        return text
    body = text[1:-1]
    out = bytearray()
    index = 0
    while index < len(body):
        char = body[index]
        if char != "\\" or index + 1 == len(body):
            out += char.encode("utf-8")
            index += 1
            continue
        escape = body[index + 1]
        octal = body[index + 1 : index + 4]
        if len(octal) == 3 and all(c in "01234567" for c in octal):
            out.append(int(octal, 8))
            index += 4
        elif escape in _C_ESCAPES:
            out.append(_C_ESCAPES[escape])
            index += 2
        else:
            out += f"\\{escape}".encode()
            index += 2
    return out.decode("utf-8", errors="replace")


def parse_worktree_porcelain(listing: str) -> tuple[WorktreeRecord, ...]:
    """Parse ``git worktree list --porcelain`` output, the main checkout first.

    The one parser every reader of that listing shares, so two of them cannot
    disagree about what git said. A record opens at its ``worktree <path>`` line
    and owns every line up to the next one, so a stray branch line can never
    attach itself to the record before it.
    """
    records: list[WorktreeRecord] = []
    for line in listing.splitlines():
        if line.startswith(_WORKTREE_LINE_PREFIX):
            path = Path(line[len(_WORKTREE_LINE_PREFIX) :].strip())
            records.append(WorktreeRecord(path=path, branch=None, locked=False, prunable=False))
        elif not records:
            continue
        elif line.startswith(_HEAD_LINE_PREFIX):
            records[-1] = replace(records[-1], head=line[len(_HEAD_LINE_PREFIX) :].strip() or None)
        elif line.startswith(_BRANCH_LINE_PREFIX):
            branch = line[len(_BRANCH_LINE_PREFIX) :].strip()
            records[-1] = replace(records[-1], branch=branch)
        elif line.split(" ", 1)[0] == _LOCKED_MARKER:
            reason = line.split(" ", 1)[1] if " " in line else ""
            records[-1] = replace(records[-1], locked=True, lock_reason=_c_unquote(reason))
        elif line.split(" ", 1)[0] == _PRUNABLE_MARKER:
            records[-1] = replace(records[-1], prunable=True)
        elif line.strip() == _BARE_MARKER:
            records[-1] = replace(records[-1], bare=True)
    return tuple(records)


def _child_environment(env: Mapping[str, str] | None) -> dict[str, str]:
    """The environment every spawned git runs in.

    Callers ADD variables (e.g. a non-interactive fetch disabling credential
    prompts); they never replace the environment, because dropping PATH would
    mean git is not found at all.

    The variables in :data:`RELOCATING_VARIABLES` are removed from the INHERITED
    environment only, because ``-C <cwd>`` is the repository the caller asked
    about and an inherited ``GIT_DIR`` would silently answer for another. A caller
    that needs another index (a simulated ``git add`` against a scratch
    ``GIT_INDEX_FILE``) passes it explicitly in ``env`` and it is honoured.

    The optional index lock is declined LAST, so a caller passing a whole
    ``os.environ`` copy cannot reinstate an inherited ``GIT_OPTIONAL_LOCKS`` and
    undo the one property this runner exists to guarantee. The real-objects pin
    (:data:`_REAL_OBJECTS_ENV`) is applied last for the same reason.

    An :class:`IsolatedGitEnv` drops EVERY inherited ``GIT_*`` variable instead.
    """
    if isinstance(env, IsolatedGitEnv):
        inherited = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    else:
        inherited = {k: v for k, v in os.environ.items() if k not in RELOCATING_VARIABLES}
    return {
        **inherited,
        **(env or {}),
        **_REAL_OBJECTS_ENV,
        _OPTIONAL_LOCKS_VAR: _OPTIONAL_LOCKS_DECLINED,
    }


#: ``(absolute deadline, clock)`` while a :func:`git_deadline` block is active.
_DEADLINE: ContextVar[tuple[float, Callable[[], float]] | None] = ContextVar(
    "git_deadline", default=None
)


@contextmanager
def git_deadline(until: float, clock: Callable[[], float] = time.monotonic) -> Iterator[None]:
    """Bound every :func:`run_git` call made inside the block by one wall-clock deadline.

    ``until`` is an absolute reading of ``clock``. Each call's timeout becomes the
    smaller of its own and the time left; once the time is gone a call spawns nothing
    and reports ``GIT_TIMED_OUT``, which every caller already reads as "git could not
    answer" (fail closed). This bounds a proof built from many calls, each with its own
    limit, that the per-call limits alone do not. A block nested inside another on the
    same clock keeps the earlier deadline, so an inner block can tighten but never widen.
    """
    outer = _DEADLINE.get()
    if outer is not None and outer[1] is clock and outer[0] < until:
        until = outer[0]
    token = _DEADLINE.set((until, clock))
    try:
        yield
    finally:
        _DEADLINE.reset(token)


#: How a git that nobody waits for is started: ``nice`` replaces itself with git.
_YIELDING_PREFIX: Final[tuple[str, ...]] = ("nice", "-n", "10")
_YIELDING: ContextVar[bool] = ContextVar("yielding_git", default=False)


@contextmanager
def yielding_git() -> Iterator[None]:
    """Run every git started inside the block at low priority.

    For background work whose result no call waits for. Only the git process gives way:
    a daemon thread at low priority could hold the interpreter while a hook call waits.
    Without a ``nice`` command git runs as always.
    """
    token = _YIELDING.set(shutil.which(_YIELDING_PREFIX[0]) is not None)
    try:
        yield
    finally:
        _YIELDING.reset(token)


def run_git(
    cwd: Path,
    *args: str,
    timeout: float = Timeout.GIT_CONTEXT,
    env: Mapping[str, str] | None = None,
    stdin_text: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run ``git -C <cwd> <args>`` without taking git's optional index lock.

    THE single place the daemon spawns git. Centralised so that the two
    properties every invocation needs — declining the optional index lock, and a
    timeout — hold by construction rather than per call site. Fifteen files once
    re-implemented this inline, which is how a one-line fix became a thirty-site
    sweep (Plan 00246).

    Never raises: an absent git binary or a timeout is reported as a non-zero
    ``returncode`` with the reason in ``stderr``. That is the same
    feature-detection convention :func:`git_output` documents — 'not a repo' IS
    the answer — and it keeps a wedged git from stalling hook dispatch or
    aborting daemon startup.

    That promise covers OUTPUT as well as failure, which is why decoding is
    lossy: ``text=True`` alone decodes with ``errors="strict"``, so a single byte
    of non-UTF-8 in git's stdout raises ``UnicodeDecodeError``. That is a
    ``ValueError`` — neither ``OSError`` nor ``SubprocessError`` — so it would
    escape the handler below and break the contract callers were told to rely on
    (two of them deleted their own except clauses citing it). A mangled
    character is visible in a log; a daemon that will not start is not.

    ``stdin_text`` is written to git's standard input (a ``--stdin`` listing, or
    a diff for ``git patch-id``); with None, git reads no input.
    """
    child_env = _child_environment(env)
    active = _DEADLINE.get()
    if active is not None:
        remaining = active[0] - active[1]()
        if remaining <= 0:
            return subprocess.CompletedProcess(
                _git_argv(cwd, args), GIT_TIMED_OUT, "", "git deadline exhausted"
            )
        timeout = min(timeout, remaining)
    if args[:1] == (_FETCH,):
        guarded = (_FETCH, NO_AUTO_MAINTENANCE_FETCH_FLAG, *args[1:])
        result = _spawn_git(cwd, guarded, stdin_text, timeout, child_env)
        # A git older than 2.29 does not know the flag; ``gc.auto=0`` still holds there.
        if result.returncode == _GIT_USAGE_ERROR and _FETCH_FLAG_NAME in result.stderr:
            return _spawn_git(cwd, args, stdin_text, timeout, child_env)
        return result
    return _spawn_git(cwd, args, stdin_text, timeout, child_env)


def _git_argv(cwd: Path, args: Sequence[str]) -> list[str]:
    """``git`` with automatic maintenance off, then ``-C <cwd>`` and ``args``."""
    quiet = _QUIET_DIFF_ARGS if args[:1] == (_DIFF,) and _QUIET in args else ()
    prefix = _YIELDING_PREFIX if _YIELDING.get() else ()
    return [*prefix, "git", *GIT_NO_AUTO_MAINTENANCE_ARGS, *quiet, "-C", str(cwd), *args]


def _may_hold_a_lock(args: Sequence[str]) -> bool:
    """Whether git with these ``args`` may hold a lock: a command that may write, or a ``git
    diff`` that refreshes the index (see :data:`_DIFF`)."""
    start = 0
    while start < len(args) and args[start].startswith("-"):
        # An option of git itself; ``-c`` takes the next word.
        start += 2 if args[start] == "-c" else 1
    args = args[start:]
    if args[:1] == (_DIFF,):
        return not {_QUIET, "--cached", "--staged"}.intersection(args)
    return not _only_reads(args)


def _only_reads(args: Sequence[str]) -> bool:
    """Whether git with these ``args`` is known to write nothing."""
    command, words = (args[0] if args else ""), args[1:]
    if command in _READ_ONLY_COMMANDS:
        return True
    if command == _REMOTE and not words:
        return True
    if not _READING_OPTIONS.get(command, frozenset()).isdisjoint(words):
        return True
    first = next((word for word in words if not word.startswith("-")), "")
    if first in _READING_WORDS.get(command, frozenset()):
        return True
    named = [word for word in words if word not in _PLAIN_OPTIONS]
    return (
        command in _READ_ONE_NAME
        and len(named) <= 1
        and not any(word.startswith("-") for word in named)
    )


def _spawn_git(
    cwd: Path,
    args: Sequence[str],
    stdin_text: str | None,
    timeout: float,
    child_env: Mapping[str, str],
) -> subprocess.CompletedProcess[str]:
    """Run ``git -C <cwd> <args>``; a failure to run is reported, never raised."""
    run = _spawn_ending_gently if _may_hold_a_lock(args) else _spawn
    return run(_git_argv(cwd, args), stdin_text, timeout, child_env)


def run_ssh_config(argv: Sequence[str], *, timeout: float) -> GitResult:
    """Run an ``ssh -G`` configuration read, which prints settings and opens no connection.

    It shares git's one spawn site, so it never raises: a timeout is ``GIT_TIMED_OUT``
    and an ssh that cannot run is ``PROCESS_UNAVAILABLE``, with the error's type
    leading ``stderr``. It inherits the caller's environment, as ssh needs its own.

    Raises:
        ValueError: If ``argv`` is not an ``ssh`` call carrying ``-G``; this runs
            nothing else.
    """
    if not argv or argv[0] != _SSH or _SSH_PRINT_CONFIG not in argv:
        raise ValueError(f"run_ssh_config only runs `ssh ... -G ...`, not {list(argv)!r}")
    return _spawn(list(argv), None, timeout, None)


def _spawn(
    argv: list[str],
    stdin_text: str | None,
    timeout: float,
    child_env: Mapping[str, str] | None,
) -> subprocess.CompletedProcess[str]:
    """The one place this module starts a process; a failure to run is reported, never raised."""
    try:
        return subprocess.run(  # nosec B603 B607 — fixed argv, no shell, trusted binary
            argv,
            input=stdin_text,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            env=child_env,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        return subprocess.CompletedProcess(argv, GIT_TIMED_OUT, "", str(exc))
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(
            argv, PROCESS_UNAVAILABLE, "", f"{type(exc).__name__}: {exc}"
        )


def _spawn_ending_gently(
    argv: list[str],
    stdin_text: str | None,
    timeout: float,
    child_env: Mapping[str, str] | None,
) -> subprocess.CompletedProcess[str]:
    """:func:`_spawn` for a git that may hold a lock: past ``timeout`` it is asked to
    end (SIGTERM), on which git removes its lock, and killed only when it does not."""
    try:
        with subprocess.Popen(  # nosec B603 B607 — fixed argv, no shell, trusted binary
            argv,
            stdin=None if stdin_text is None else subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            env=child_env,
        ) as process:
            try:
                output, errors = process.communicate(stdin_text, timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                process.terminate()
                try:
                    process.wait(_LOCK_RELEASE_SECONDS)
                except subprocess.TimeoutExpired as still_running:
                    log_and_continue(
                        logger, still_running, reason="a git that does not end is killed next"
                    )
                    process.kill()
                return subprocess.CompletedProcess(argv, GIT_TIMED_OUT, "", str(exc))
            return subprocess.CompletedProcess(argv, process.returncode, output, errors)
    except (OSError, subprocess.SubprocessError) as exc:
        return subprocess.CompletedProcess(
            argv, PROCESS_UNAVAILABLE, "", f"{type(exc).__name__}: {exc}"
        )


#: Bytes read from a streamed git listing at a time.
_STREAM_CHUNK_BYTES: Final[int] = 65536
_NUL: Final[bytes] = b"\0"


def run_git_records(
    cwd: Path,
    *args: str,
    on_record: Callable[[bytes], None],
    timeout: float = Timeout.GIT_CONTEXT,
    env: Mapping[str, str] | None = None,
    cancel: threading.Event | None = None,
) -> int:
    """Run ``git -C <cwd> <args>`` and hand each NUL-terminated record to ``on_record``.

    For a listing too large to hold: stdout is read in chunks and no more than
    one chunk plus one partial record is ever in memory, which ``run_git``
    (it captures everything) cannot offer. ``args`` must make git emit ``-z``
    records. Returns git's exit status, or ``GIT_TIMED_OUT`` when ``timeout``
    (or an active :func:`git_deadline`) ran out and git was killed, or the
    "could not run" status when git could not start. Like :func:`run_git` it
    never raises for those, and a non-zero status means the records already
    delivered may be incomplete.

    git runs in its own process group and the whole group is killed on timeout
    or cancel, so a helper git spawned (an alias, a filter) that still holds the
    stdout pipe cannot keep this call blocked. Setting ``cancel`` stops git and
    returns promptly with a non-zero status.
    """
    argv = _git_argv(cwd, args)
    active = _DEADLINE.get()
    if active is not None:
        timeout = min(timeout, active[0] - active[1]())
        if timeout <= 0:
            return GIT_TIMED_OUT
    try:
        process = subprocess.Popen(  # nosec B603 B607 — fixed argv, no shell, trusted binary
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_child_environment(env),
            start_new_session=True,
        )
    except OSError as exc:
        log_and_continue(
            logger, exc, reason="a git that cannot start is reported as the could-not-run status"
        )
        return _GIT_UNAVAILABLE
    timed_out = threading.Event()

    def expire() -> None:
        timed_out.set()
        _kill_group(process)

    timer = threading.Timer(timeout, expire)
    timer.start()
    cancelled = False
    with process:  # closes the stdout pipe whatever happens below
        drained = False
        try:
            cancelled = _deliver_records(process, on_record, cancel)
            drained = not cancelled
        finally:
            # A drained stdout means every writer, helpers included, has closed
            # it, so only a cancel or a raising callback leaves git to stop. The
            # group is killed before the reap, while git's unreaped pid still
            # holds the group id; the timer stays armed through the wait, so a
            # git that hangs after closing stdout is still stopped.
            if not drained:
                _kill_group(process)
            status = process.wait()
            timer.cancel()
    if timed_out.is_set():
        return GIT_TIMED_OUT
    return GIT_CANCELLED if cancelled else status


#: Returned when the caller's ``cancel`` event stopped git (not a git exit status).
GIT_CANCELLED: Final[int] = 130
#: How often a silent git is checked for a cancel request, in seconds.
_CANCEL_POLL_SECONDS: Final[float] = 0.1


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    """Kill git's whole process group (git runs as its own session leader).

    Through :func:`signal_own_session_group`, which refuses a reaped leader (its
    pid may be reused), pid 1 and this process's own group.
    """
    try:
        signal_own_session_group(process, signal.SIGKILL)
    except ProcessLookupError as exc:
        log_and_continue(
            logger, exc, reason="git and its group already exited", level=logging.DEBUG
        )
    except RefusedSignalTarget as exc:
        log_and_continue(
            logger, exc, reason="a group that is not provably git's is never signalled"
        )


def _deliver_records(
    process: subprocess.Popen[bytes],
    on_record: Callable[[bytes], None],
    cancel: threading.Event | None,
) -> bool:
    """Feed ``on_record`` each NUL-terminated record of ``process``'s stdout.

    Returns True when ``cancel`` was set and delivery stopped early.
    """
    stream = process.stdout
    if stream is None:
        return False
    pending = b""
    descriptor = stream.fileno()
    # A selector, not select.select: that raises for a descriptor numbered 1024
    # or above, which a long-lived daemon can reach.
    with selectors.DefaultSelector() as selector:
        selector.register(descriptor, selectors.EVENT_READ)
        while True:
            if cancel is not None:
                if cancel.is_set():
                    return True
                if not selector.select(_CANCEL_POLL_SECONDS):
                    continue
            chunk = os.read(descriptor, _STREAM_CHUNK_BYTES)
            if not chunk:
                break
            *records, pending = (pending + chunk).split(_NUL)
            for record in records:
                if record:
                    on_record(record)
    if pending:
        on_record(pending)
    return False


class _HasReturncode(Protocol):
    """Any git result: the retry only reads its exit status."""

    @property
    def returncode(self) -> int:
        """The git exit status."""
        ...


_StatusResult = TypeVar("_StatusResult", bound=_HasReturncode)


def git_seconds_allowed(nominal: float) -> float:
    """``nominal`` seconds, less whatever an enclosing :func:`git_deadline` has left.

    Read BEFORE the git call runs, so a timed-out message reports the time the check
    really had, not the nominal limit a deadline may have cut.
    """
    active = _DEADLINE.get()
    if active is None:
        return nominal
    return min(nominal, max(active[0] - active[1](), 0.0))


def worktree_status_seconds_allowed() -> float:
    """Seconds :func:`run_worktree_status` may spend now: both tries, less any deadline."""
    return git_seconds_allowed(float(Timeout.GIT_CONTEXT + Timeout.GIT_WORKTREE_STATUS_RETRY))


def run_worktree_status(run_fn: Callable[..., _StatusResult], path: Path) -> _StatusResult:
    """``git status --porcelain`` of the worktree at ``path``, retried once on a timeout.

    A removal-safety check that reads the status on a large repository can
    outlast the short git limit (GitHub #405); a timeout says nothing about the
    tree, so it is retried once with ``Timeout.GIT_WORKTREE_STATUS_RETRY``. A
    second timeout is returned as is (``GIT_TIMED_OUT``) for the caller to
    refuse on, never to count as a path. Any other failure is not retried.
    """
    result = run_fn(
        path, "status", "--porcelain", SEE_SUBMODULES, SEE_UNTRACKED, timeout=Timeout.GIT_CONTEXT
    )
    if result.returncode != GIT_TIMED_OUT:
        return result
    return run_fn(
        path,
        "status",
        "--porcelain",
        SEE_SUBMODULES,
        SEE_UNTRACKED,
        timeout=Timeout.GIT_WORKTREE_STATUS_RETRY,
    )


def read_blobs(
    cwd: Path,
    shas: Sequence[str],
    timeout: float = Timeout.GIT_CONTEXT,
    env: Mapping[str, str] | None = None,
) -> dict[str, bytes] | None:
    """Raw content of every blob in ``shas``, from ONE ``git cat-file --batch``.

    A commit gate that parses every plan document in a tree of hundreds cannot
    afford a ``git show`` per file inside a PreToolUse budget; one batch process
    answers them all. The reply is size-prefixed BYTES, so it is read as bytes:
    :func:`run_git` decodes lossily, and a single non-UTF-8 byte changes the
    length of what it returns, which would shift every later blob.

    Returns ``None`` when git could not answer (absent binary, timeout, non-zero
    exit, or a reply that does not parse) — the same "fact not available" signal
    :func:`run_git` gives, never a partial result. A sha git reports ``missing``
    is simply absent from the mapping.
    """
    if not shas:
        return {}
    argv = _git_argv(cwd, ("cat-file", "--batch"))
    child_env = _child_environment(env)
    request = "".join(f"{sha}\n" for sha in shas).encode("utf-8")
    try:
        result = subprocess.run(  # nosec B603 B607 — fixed argv, no shell, trusted binary
            argv,
            input=request,
            capture_output=True,
            timeout=timeout,
            env=child_env,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        # Reported as `run_git` reports it: a non-zero status with the reason
        # attached, so "git could not run" and "git said no" are one answer.
        logger.warning("git cat-file --batch unavailable: %s", exc)
        result = subprocess.CompletedProcess(argv, _GIT_UNAVAILABLE, b"", str(exc).encode())
    if result.returncode != 0:
        return None
    return _parse_cat_file_batch(result.stdout)


def _parse_cat_file_batch(output: bytes) -> dict[str, bytes] | None:
    """Parse ``cat-file --batch`` output: ``<sha> blob <size>\\n<bytes>\\n`` per object."""
    blobs: dict[str, bytes] = {}
    position = 0
    while position < len(output):
        header_end = output.find(b"\n", position)
        if header_end == -1:
            return None
        fields = output[position:header_end].split(b" ")
        position = header_end + 1
        if fields[-1] == b"missing":
            continue
        if len(fields) != 3 or not fields[2].isdigit():
            return None
        size = int(fields[2])
        body_end = position + size
        if body_end > len(output):
            return None
        blobs[fields[0].decode("ascii")] = output[position:body_end]
        position = body_end + 1
    return blobs


def project_path_is_protected(rel_path: str) -> bool:
    """Whether ``rel_path`` matches a protected glob under the LIVE
    ``secret_file_guard`` configuration (Plan 00412).

    The one predicate every content-reading walker in this codebase applies
    to its final candidate set — ``docs_qa/comment_finder.py``,
    ``docs_qa/corpus.py`` (both of its walks), ``daemon/cli.py``'s
    ``format-markdown``, and ``scripts/qa/check_doc_truth.py`` — regardless
    of whether that candidate set came from :func:`git_visible_paths` (which
    already filters through this, so re-applying it there is a cheap no-op)
    or from each caller's own plain filesystem walk when ``project_root`` is
    not a git repository. A single owner for the check means the two routes
    cannot silently drift apart, and a caller cannot forget it on one branch
    while remembering it on the other.

    Accepts a project-relative OR an absolute path — :func:`path_is_protected`
    resolves either form against the live project root.
    """
    return path_is_protected(rel_path, resolve_configured_patterns())


def git_visible_paths(project_root: Path) -> frozenset[str] | None:
    """Every project-relative path ``git`` would add right now: tracked
    files, plus untracked files no ``.gitignore`` rule excludes (Plan 00466
    N9), MINUS any path matching a protected glob
    (:func:`project_path_is_protected`, Plan 00412).

    The single shared "what counts as part of the project" answer for every
    QA corpus that enumerates files from disk rather than reading the
    index/working-tree diff directly — a gitignored vendored install (e.g. a
    Claude Code plugin's cache under ``.claude/ccy/plugins/``) is not
    project content, and a plain filesystem walk has no way to tell the two
    apart. ONE combined ``git ls-files --cached --others --exclude-standard``
    call, never one per file: cheap enough to run once per corpus build.

    The protected-set filter closes a disclosure this enumeration otherwise
    opens: every caller (``docs_qa``, ``comment_finder``, ``format-markdown``,
    ``doc_truth``) goes on to READ the content of what comes back, and git
    tracking a file — or merely not ignoring it — says nothing about whether
    it is safe to read. A path is protected whether or not it is tracked, so
    a committed protected-looking file is excluded exactly like an untracked
    one.

    Returns ``None`` when ``project_root`` is not a git repository (or git
    is unavailable): callers fall back to their pre-existing unfiltered walk
    rather than guessing either "nothing is ignored" or "everything is" —
    the fixture trees this daemon's own test suite builds under ``tmp_path``
    are not git repositories unless a test opts in, and must keep scanning
    everything they write. Every one of those fallbacks routes its own
    per-file check through :func:`project_path_is_protected` too, so a
    protected file is excluded on that branch just as it is here.
    """
    result = run_git(project_root, "ls-files", "--cached", "--others", "--exclude-standard", "-z")
    if result.returncode != 0:
        return None
    paths = frozenset(token for token in result.stdout.split("\0") if token)
    return frozenset(path for path in paths if not project_path_is_protected(path))


def git_visible_ancestor_dirs(rel_paths: frozenset[str]) -> frozenset[str]:
    """Every directory (at every depth) that encloses one of ``rel_paths``.

    A pruned tree walk must still DESCEND into a directory that merely
    CONTAINS a git-visible file — pruning by the file-level answer alone
    would never reach a git-visible file nested two levels under an
    otherwise-ignored parent. Shared by every caller of
    :func:`git_visible_paths` that prunes its OWN walk rather than reading a
    pre-built candidate list (:mod:`docs_qa.corpus`, ``daemon.cli``'s
    ``format-markdown`` walk).
    """
    dirs: set[str] = set()
    for rel_path in rel_paths:
        parts = rel_path.split("/")
        for depth in range(1, len(parts)):
            dirs.add("/".join(parts[:depth]))
    return frozenset(dirs)


#: ``git check-ignore -q`` exits 0 when the path is ignored and 1 when it is
#: not; any other status means git could not answer.
_CHECK_IGNORE_IGNORED: Final[int] = 0
_CHECK_IGNORE_NOT_IGNORED: Final[int] = 1


def path_is_git_ignored(checkout: Path, abs_path: Path) -> bool:
    """Whether ``checkout``'s ``.gitignore`` rules exclude ``abs_path``.

    The per-path counterpart of :func:`git_visible_paths`, for a caller judging
    ONE file (an edit hook) where listing the whole tree would cost far more
    than the answer is worth. One ``git check-ignore -q`` spawn. A tracked file
    is never reported ignored, which agrees with the listing: git does not
    ignore what it already tracks.

    FAILS OPEN: ``False`` when ``checkout`` is not a repository, git is
    unavailable or times out, or ``abs_path`` is not below ``checkout``. Not
    knowing is not a reason to drop a file from a check, so the caller keeps
    its existing behaviour.
    """
    root = checkout.resolve()
    absolute = Path(realpath(abs_path))
    if not path_is_relative_to(absolute, root):
        return False
    rel_path = path_relative_to(absolute, root).as_posix()
    result = run_git(root, "check-ignore", "-q", "--", rel_path)
    if result.returncode == _CHECK_IGNORE_IGNORED:
        return True
    if result.returncode != _CHECK_IGNORE_NOT_IGNORED:
        logger.debug(
            "git check-ignore could not judge %s (status %s): %s",
            rel_path,
            result.returncode,
            result.stderr.strip(),
        )
    return False


_GIT_DIR_ENTRY: Final[str] = ".git"
_GIT_FILE_GITDIR_PREFIX: Final[str] = "gitdir:"
_WORKTREE_GITDIR_MARKER: Final[str] = "/worktrees/"


def enclosing_checkout(path: Path) -> Path:
    """The checkout ``path`` lies in: the nearest folder upwards that holds ``.git``.

    ``path`` itself when none does. A project is usually the top of its repository,
    but may be a folder of a larger one. A filesystem probe, never a subprocess.
    """
    for folder in (path, *path.parents):
        if path_exists(folder / _GIT_DIR_ENTRY, unreadable_means=False):
            return folder
    return path


def is_linked_worktree(checkout: Path) -> bool:
    """Return True when ``checkout`` is a git *linked* worktree.

    Git stores a linked worktree (created via ``git worktree add``) with a
    top-level ``.git`` FILE whose ``gitdir:`` line points into
    ``<main>/.git/worktrees/<name>``. The main worktree has a ``.git``
    DIRECTORY, and a submodule's ``.git`` file points at ``.../modules/<name>``
    instead — so matching the ``/worktrees/`` marker in the gitdir target
    distinguishes a worktree from both.

    A filesystem probe (``.git`` stat + a small text read), never a subprocess,
    so it is safe on the status-line render budget and on daemon startup. Any
    failure (missing or unreadable ``.git``) is ``False``: the callers treat
    "is a worktree" as the reason to hold back, and holding back on a guess
    would be the wrong default.
    """
    try:
        git_path = Path(checkout) / _GIT_DIR_ENTRY
        if not git_path.is_file():
            return False
        content = git_path.read_text(encoding="utf-8", errors="replace")
    except (OSError, ValueError, TypeError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"a checkout {checkout!r} whose .git entry cannot be read is reported as not a linked worktree (False); callers then treat it as an ordinary checkout",
            level=logging.DEBUG,
        )
        return False
    target = parse_gitdir_line(content)
    return target is not None and _WORKTREE_GITDIR_MARKER in target


def parse_gitdir_line(content: str) -> str | None:
    """The raw value of the first ``gitdir:`` line of a ``.git`` file's text, else None.

    Not resolved: a path recorded by the other side of a shared checkout must
    stay in the form it was written in.
    """
    for line in content.splitlines():
        stripped = line.strip()
        if stripped.startswith(_GIT_FILE_GITDIR_PREFIX):
            return stripped[len(_GIT_FILE_GITDIR_PREFIX) :].strip()
    return None


def read_gitdir_value(checkout: Path) -> str | None:
    """The raw ``gitdir:`` value of ``checkout``'s ``.git`` FILE, else None.

    None when ``.git`` is not a file or holds no ``gitdir:`` line. An
    unreadable file raises ``OSError`` so a caller deciding something
    destructive cannot mistake 'unreadable' for 'absent'.
    """
    git_path = checkout / _GIT_DIR_ENTRY
    if not git_path.is_file():
        return None
    return parse_gitdir_line(git_path.read_text(encoding="utf-8", errors="replace"))


def _gitdir_target(checkout: Path) -> Path | None:
    """The ``gitdir:`` target of ``checkout``'s ``.git`` FILE, resolved; else None."""
    try:
        raw = read_gitdir_value(checkout)
        if raw is not None:
            return (checkout / raw).resolve()
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"a checkout {checkout!r} whose .git entry cannot be read has no gitdir target (None); callers then treat it as not belonging to a repository",
            level=logging.DEBUG,
        )
    return None


def _common_git_dir(checkout: Path) -> Path | None:
    """The common git directory a checkout belongs to, by path reads only.

    A main checkout's is its ``.git`` directory; a linked worktree's is the
    ``<main>/.git`` that holds the ``worktrees/<name>`` its ``.git`` file
    names. Anything else (a submodule, no ``.git``) has none.
    """
    git_path = checkout / _GIT_DIR_ENTRY
    is_git_dir = False
    try:
        is_git_dir = git_path.is_dir()
    except OSError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"a checkout {checkout!r} whose .git entry cannot be stat'd is read as having no .git directory",
            level=logging.DEBUG,
        )
    if is_git_dir:
        return git_path.resolve()
    target = _gitdir_target(checkout)
    if target is None or target.parent.name != "worktrees":
        return None
    return target.parent.parent


def is_worktree_of_repo(checkout: Path, project_root: Path) -> bool:
    """Return True when ``checkout`` is a linked worktree of ``project_root``'s repository.

    Both must resolve to the SAME common git directory, so a linked worktree of
    an unrelated repository, a submodule and a plain nested clone are all
    ``False``. ``project_root`` may itself be a linked worktree. A filesystem
    probe only, never a subprocess; anything unreadable is ``False``.
    """
    if not (checkout / _GIT_DIR_ENTRY).is_file():
        return False
    checkout_common = _common_git_dir(checkout)
    return checkout_common is not None and checkout_common == _common_git_dir(project_root)


#: The config block that names the plans meta branch and worktree.
_PLAN_WORKFLOW_KEY: Final[str] = "plan_workflow"


@dataclass(frozen=True)
class MetaWorktreeSpec:
    """The configured meta branch and where its shared worktree sits (Plan 00649)."""

    branch: str
    worktree: Path


def meta_worktree_spec_from_config(
    main_checkout: Path, config: PlanWorkflowConfig
) -> MetaWorktreeSpec | None:
    """The meta worktree a loaded ``plan_workflow`` config names, or None in ``tree`` storage."""
    if config.storage == "tree":
        return None
    return MetaWorktreeSpec(
        branch=config.meta_branch, worktree=main_checkout / config.meta_worktree
    )


def _parse_plan_workflow(path: Path) -> PlanWorkflowConfig:
    """Parse ``path`` and validate only its ``plan_workflow`` block (the default when absent).

    Raises:
        ValueError: The config is not YAML, or its ``plan_workflow`` block is invalid.
    """
    # Imported here: config imports this module's neighbours, so a top-level import cycles.
    import yaml

    from claude_code_hooks_daemon.config.models import PlanWorkflowConfig
    from claude_code_hooks_daemon.config.yaml_loading import safe_load_yaml

    try:
        document = safe_load_yaml(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"Invalid YAML in {path}: {exc}") from exc
    block = document.get(_PLAN_WORKFLOW_KEY) if isinstance(document, dict) else None
    return PlanWorkflowConfig() if block is None else PlanWorkflowConfig.model_validate(block)


def load_plan_workflow_config(main_checkout: Path) -> PlanWorkflowConfig:
    """The ``plan_workflow`` block of ``main_checkout``'s config (the default when absent).

    Raises:
        ValueError: The config is not YAML, or its ``plan_workflow`` block is invalid.
    """
    from claude_code_hooks_daemon.config.models import Config, PlanWorkflowConfig

    path = Config.project_config_path(main_checkout)
    if not path.is_file():
        return PlanWorkflowConfig()
    return _parse_plan_workflow(path)


def main_checkout_of(checkout: Path) -> Path:
    """The main checkout of the clone ``checkout`` belongs to; ``checkout`` itself outside git.

    The plans meta worktree and the storage decision belong to the clone, not to
    whichever branch a linked worktree happens to have checked out, so every
    reader of ``plan_workflow`` asks the main checkout (a path read, no subprocess).
    """
    common = _common_git_dir(checkout)
    if common is None or common.name != _GIT_DIR_ENTRY:
        return checkout
    return common.parent


def load_plan_workflow_for_checkout(checkout: Path) -> PlanWorkflowConfig:
    """The clone's ``plan_workflow`` config, read from its main checkout.

    Raises:
        ValueError: The config is not YAML, or its ``plan_workflow`` block is invalid.
    """
    return load_plan_workflow_config(main_checkout_of(checkout))


def is_mounted_worktree(worktree: Path, *, timeout: float = 10.0) -> bool:
    """True when ``worktree`` is itself a git work tree top level (the plans worktree is mounted).

    The meta worktree sits inside the main checkout, where ``--is-inside-work-tree``
    is true for any directory, so only the top level tells a mounted worktree from a
    leftover directory.
    """
    if not worktree.is_dir():
        return False
    probe = run_git(worktree, "rev-parse", "--show-toplevel", timeout=timeout)
    return probe.returncode == 0 and Path(probe.stdout.strip()).resolve() == worktree.resolve()


#: How many config files' parsed specs are remembered. A daemon serves one project
#: (plus its worktrees' main checkout), so a handful is generous.
META_SPEC_CACHE_LIMIT: Final[int] = 8

#: A file stamped this recently is never reused: coarse filesystems (and ``os.utime``) let a
#: same-size edit land in the same timestamp tick, so 2 s covers a 2 s FAT-style granularity.
META_SPEC_RACY_WINDOW_NS: Final[int] = 2_000_000_000


#: The errnos ``Path.is_file`` treats as "not there"; every other stat failure is real.
_ABSENT_ERRNOS: Final[frozenset[int]] = frozenset(
    {errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP}
)


def _stat_config(path: Path) -> os.stat_result:
    """Stat the config file; a seam so tests can simulate a coarse-timestamp filesystem."""
    return path.stat()


def _now_ns() -> int:
    """The wall clock in nanoseconds, a seam so tests can inject the time."""
    return time.time_ns()


#: A file's identity as the cache sees it: ``(st_mtime_ns, st_size, st_ino, st_ctime_ns)``.
#: ``st_ctime_ns`` is the kernel's own change time and cannot be set from user space,
#: so it catches the same-size edit whose mtime was restored with ``os.utime`` or that
#: landed inside one mtime tick, which ``(mtime, size, inode)`` alone would miss.
_FileSignature = tuple[int, int, int, int]

# A separate cache from ``utils.config_cache``: that one holds the FULL validated
# ``Config`` (and fails when any block is invalid), whereas this reader deliberately
# validates only ``plan_workflow`` so an unrelated bad block cannot hide the meta branch.
_META_SPEC_CACHE: OrderedDict[tuple[Path, Path], tuple[_FileSignature, MetaWorktreeSpec | None]] = (
    OrderedDict()
)
_META_SPEC_LOCK: Final[threading.Lock] = threading.Lock()


def reset_meta_worktree_spec_cache() -> None:
    """Drop every cached spec. For tests and a deliberate in-process reload."""
    with _META_SPEC_LOCK:
        _META_SPEC_CACHE.clear()


def meta_worktree_spec_cache_size() -> int:
    """How many config files currently have a cached spec."""
    with _META_SPEC_LOCK:
        return len(_META_SPEC_CACHE)


def _parse_meta_worktree_spec(main_checkout: Path, path: Path) -> MetaWorktreeSpec | None:
    """Parse ``path`` and build the spec, validating only the ``plan_workflow`` block."""
    return meta_worktree_spec_from_config(main_checkout, _parse_plan_workflow(path))


def load_meta_worktree_spec(main_checkout: Path) -> MetaWorktreeSpec | None:
    """The meta worktree ``main_checkout``'s config names, or None in ``tree`` storage.

    Only that block is validated: every branch sweep and worktree listing reads
    this, so a block of the config this version cannot validate must not stop
    them (or hide the meta branch from them).

    The parsed result is cached per config file and rebuilt whenever the file's
    signature changes (see ``_FileSignature``). The spec is a frozen dataclass, so
    sharing it between callers is safe. A failure is never cached: it raises again
    on the next call.

    On NFS a client may serve cached attributes for up to ``acregmax``, so an edit
    made from another host can take that long to be seen here.

    Raises:
        ValueError: The config is not YAML, or its ``plan_workflow`` block is invalid.
        OSError: The config cannot be stat'ed for any reason other than being absent
            (permissions, I/O), so a caller fails closed instead of seeing "no spec".
    """
    from claude_code_hooks_daemon.config.models import Config

    path = Config.project_config_path(main_checkout)
    stat: os.stat_result | None = None
    try:
        stat = _stat_config(path)
    except OSError as exc:
        # Only "no such file" shapes mean no config (the contract of ``Path.is_file``);
        # EACCES, EIO and the rest re-raise so the caller fails closed, not open.
        if exc.errno not in _ABSENT_ERRNOS:
            raise
    # An absent config is the documented answer: ``tree`` storage, no meta worktree.
    if stat is None or not stat_module.S_ISREG(stat.st_mode):
        return None
    signature: _FileSignature = (stat.st_mtime_ns, stat.st_size, stat.st_ino, stat.st_ctime_ns)
    # Git's racy-clean rule: a file stamped within the window of now may still be edited
    # inside the same timestamp tick, which no signature can show, so it is never reused.
    racy = _now_ns() - max(stat.st_mtime_ns, stat.st_ctime_ns) < META_SPEC_RACY_WINDOW_NS
    # The checkout as given is part of the key: the spec's worktree path is built from it,
    # so two spellings of one config file must not share a spec.
    key = (main_checkout, path.resolve())
    # The parse runs under the lock so concurrent first callers parse once, not once each.
    with _META_SPEC_LOCK:
        cached = _META_SPEC_CACHE.get(key)
        if not racy and cached is not None and cached[0] == signature:
            _META_SPEC_CACHE.move_to_end(key)
            return cached[1]
        if racy:
            _META_SPEC_CACHE.pop(key, None)
            return _parse_meta_worktree_spec(main_checkout, path)
        spec = _parse_meta_worktree_spec(main_checkout, path)
        _META_SPEC_CACHE[key] = (signature, spec)
        _META_SPEC_CACHE.move_to_end(key)
        while len(_META_SPEC_CACHE) > META_SPEC_CACHE_LIMIT:
            _META_SPEC_CACHE.popitem(last=False)
        return spec


def meta_worktree_for_checkout(checkout: Path) -> Path | None:
    """The resolved meta worktree of the repository ``checkout`` belongs to, else None.

    ``checkout`` may be the main checkout or any linked worktree; the config is read
    from the main checkout, where the meta worktree sits. None in ``tree`` storage,
    outside a repository, or when the main checkout cannot be placed.
    """
    spec = meta_spec_for_checkout(checkout)
    return spec.worktree.resolve() if spec is not None else None


def meta_branch_for_checkout(checkout: Path) -> str | None:
    """The configured meta branch of the repository ``checkout`` belongs to, else None.

    None in ``tree`` storage or outside a repository, so every caller's default
    behaviour is untouched.
    """
    spec = meta_spec_for_checkout(checkout)
    return spec.branch if spec is not None else None


def meta_spec_for_checkout(checkout: Path) -> MetaWorktreeSpec | None:
    """The meta worktree spec of the repository ``checkout`` belongs to, else None.

    The meta worktree sits under the MAIN checkout, so that is found through the
    common git directory (a path read, never a subprocess) and its config is the
    one consulted.
    """
    common = _common_git_dir(checkout)
    if common is None or common.name != _GIT_DIR_ENTRY:
        return None
    return load_meta_worktree_spec(common.parent)


def is_meta_worktree(path: Path, branch: str | None, spec: MetaWorktreeSpec | None) -> bool:
    """Whether a worktree is the plans meta worktree, which no tooling may reap or prune.

    True for the configured meta worktree path, or any worktree that has the
    configured meta branch checked out. Always False when ``spec`` is None
    (``tree`` storage), so the default behaviour is untouched.
    """
    if spec is None:
        return False
    return path.resolve() == spec.worktree.resolve() or (
        branch is not None and branch == spec.branch
    )


def git_output(cwd: Path, *args: str) -> str | None:
    """Run git and return stripped stdout, else ``None``.

    ``None`` means git was unavailable, the command exited non-zero (e.g. not a
    git repo, config key absent), or stdout was empty. This is feature-detection
    — 'not a repo' / 'key absent' IS the answer — not error-hiding.
    """
    result = run_git(cwd, *args)
    if result.returncode != 0:
        return None
    out = result.stdout.strip()
    return out or None


@dataclass(frozen=True)
class GitRepo:
    """A resolved git repository root, with local-config read/write."""

    root: Path

    @classmethod
    def resolve_for(cls, path: Path) -> GitRepo | None:
        """Return the nearest enclosing git repo of ``path``, or ``None``.

        ``path`` is often a file/dir about to be created, so it may not exist
        yet — walk up to the first existing ancestor before asking git. Returns
        ``None`` when no enclosing git repo is found.
        """
        start = path if path.is_dir() else path.parent
        while not start.exists() and start != start.parent:
            start = start.parent
        top = git_output(start, "rev-parse", "--show-toplevel")
        return cls(Path(top)) if top else None

    def main_worktree_root(self) -> Path:
        """The MAIN checkout of this repository, whichever worktree ``root`` is.

        ``root`` is the toplevel of the worktree git was asked from, so inside a
        linked worktree it is that worktree. Git lists the main checkout first
        in ``worktree list --porcelain``; when that cannot be read (git
        unavailable, empty listing) ``root`` is returned unchanged, which is
        exact for a main checkout and no worse than before for the rest.
        """
        listing = git_output(self.root, "worktree", "list", "--porcelain")
        records = parse_worktree_porcelain(listing) if listing else ()
        return records[0].path if records else self.root

    def read_config(self, key: str) -> str | None:
        """Read a ``--local`` config value, or ``None`` when unset/unavailable.

        Type-agnostic: returns the raw string. Typed parsing (int, bool, …) is
        the caller's responsibility.
        """
        return git_output(self.root, "config", "--local", "--get", key)

    def remote_urls(self) -> tuple[str, ...]:
        """The URL of every configured remote, whatever it is named.

        Empty when there are none or git cannot answer. ``gh`` picks its base
        repository from this whole SET, so a caller asking "does this checkout
        point at X?" must not read ``origin`` alone (Plan 00408 Task 3.8).
        """
        output = git_output(self.root, "config", "--local", "--get-regexp", _REMOTE_URL_KEY_PATTERN)
        if output is None:
            return ()
        # Each line is `<key> <value>`; a URL never contains the separator.
        urls = (line.partition(" ")[2].strip() for line in output.splitlines())
        return tuple(url for url in urls if url)

    def write_config(
        self,
        key: str,
        value: str,
        *,
        lock_base: float | None = None,
        lock_ceiling: float | None = None,
    ) -> None:
        """Set a ``--local`` config value.

        FAIL FAST: raises ``CalledProcessError`` if git rejects the write, so
        callers that need resilience wrap the call explicitly rather than the
        failure being silently lost. Goes through :func:`run_git` like every
        other invocation and re-raises here, rather than keeping its own
        ``check=True`` spawn outside the one bounded home.

        The wait for ``config.lock`` defaults to the load-scaled
        ``GIT_CONFIG_LOCK_WAIT`` pair (up to 30 s); a caller on a deadline-bound
        hook path passes a short ``lock_base``/``lock_ceiling``.

        Raises:
            subprocess.CalledProcessError: If git rejects the write.
            GitConfigLockError: If ``config.lock`` stays held for the whole wait.
        """
        # Local import: git_config_write itself builds on run_git from this module.
        from claude_code_hooks_daemon.utils.git_config_write import run_git_config_write

        result = run_git_config_write(
            self.root, "--local", key, value, base_wait=lock_base, ceiling=lock_ceiling
        )
        if result.returncode != 0:
            raise subprocess.CalledProcessError(
                result.returncode, result.args, result.stdout, result.stderr
            )
