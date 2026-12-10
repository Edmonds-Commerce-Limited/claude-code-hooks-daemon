"""How a command would move the default branch, judged against real git state.

Issue #629, owner rule: a landing on the default branch is a MERGE COMMIT. Two
readings back it, each taking the git runs a command makes (with the ``cd`` /
``-C`` directory each runs in) and asking git about the repository there:

* :func:`fast_forward_landings` -- a ``git merge`` / ``git pull`` run on the
  default branch that would fast-forward it onto other work. Syncing the
  default branch with its own remote copy (``git pull --ff-only``,
  ``git merge --ff-only origin/main``) lands nobody's work and is not one.
* :func:`reapplied_onto_default` -- a ``git cherry-pick``, ``git rebase`` or
  rebasing ``git pull`` run while the default branch is checked out: each
  puts re-applied copies of commits onto it.
* :func:`direct_commits_pushed` -- the non-merge commits a ``git push`` would
  add to the remote default branch, walked first-parent from the pushed tip
  down to the remote-tracking tip. A merge's second-parent history is the
  merged topic and is not judged.

Exempt from the push reading, per the owner's rulings on the issue: the root
commit, a commit whose every path lies in the configured plan directory (until
plans leave the code tree, Plan 00649), and the daemon's own regenerated
CLAUDE.md commit (:data:`LandingPolicy.generated_claude_md_subject` touching
only ``CLAUDE.md`` files), which the daemon makes on a home branch at restart.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Final

from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation, invocation_moves
from claude_code_hooks_daemon.utils.git_facts import landing_directories
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.git_sync import current_branch
from claude_code_hooks_daemon.utils.squash_routes import executable_git_runs

#: Resolves the default branch of the repository a directory belongs to.
DefaultResolver = Callable[[Path], "str | None"]

_MERGE: Final[str] = "merge"
_PULL: Final[str] = "pull"
_PUSH: Final[str] = "push"
_FF_ONLY: Final[str] = "--ff-only"
_FF: Final[str] = "--ff"
_NO_FF: Final[str] = "--no-ff"
_HEAD: Final[str] = "HEAD"
_HEADS_PREFIX: Final[str] = "refs/heads/"
_CLAUDE_MD: Final[str] = "CLAUDE.md"
_MERGE_FF_CONFIG: Final[str] = "merge.ff"
_FALSE: Final[str] = "false"

#: A merge in one of these states starts nothing.
_MERGE_NON_STARTING: Final[frozenset[str]] = frozenset(
    {"--abort", "--continue", "--quit", "--squash", _NO_FF}
)
#: Merge flags whose value is a separate word, never the branch.
_MERGE_VALUED: Final[frozenset[str]] = frozenset(
    {"-m", "-F", "-s", "-X", "--strategy", "--strategy-option", "--file", "--into-name"}
)
_PULL_VALUED: Final[frozenset[str]] = frozenset(
    {"-s", "-X", "-j", "-o", "--strategy", "--strategy-option", "--jobs", "--depth"}
)
#: Names that point the default branch at itself or its upstream.
_UPSTREAM_NAMES: Final[frozenset[str]] = frozenset({"@{u}", "@{upstream}", "FETCH_HEAD"})
#: Push flags that move no branch on the remote, or only report.
_PUSH_NON_MOVING: Final[frozenset[str]] = frozenset({"-n", "--dry-run", "-d", "--delete"})
_PUSH_EVERY_BRANCH: Final[frozenset[str]] = frozenset({"--all", "--mirror", "--branches"})
_PUSH_VALUED: Final[frozenset[str]] = frozenset(
    {"--repo", "-o", "--push-option", "--receive-pack", "--exec"}
)

_RECORD: Final[str] = "\x1e"
_FIELD: Final[str] = "\x1f"
_LOG_FORMAT: Final[str] = f"--format={_RECORD}%H{_FIELD}%P{_FIELD}%s"


@dataclass(frozen=True)
class LandingPolicy:
    """What the push reading exempts."""

    plan_dir: str
    generated_claude_md_subject: str


@dataclass(frozen=True)
class DirectCommit:
    """A non-merge commit a push would add to the default branch."""

    sha: str
    subject: str
    paths: tuple[str, ...]


def invocation_directories(run: GitInvocation, cwd: Path) -> tuple[Path, ...]:
    """Every directory ``run`` may execute in, starting from ``cwd``."""
    moves, optional = invocation_moves(run)
    return landing_directories(moves, optional, cwd) or (cwd,)


def _positionals(arguments: Sequence[str], valued: frozenset[str]) -> list[str]:
    found: list[str] = []
    skip = False
    for argument in arguments:
        if skip:
            skip = False
            continue
        if argument in valued:
            skip = True
            continue
        if not argument.startswith("-"):
            found.append(argument)
    return found


def _resolves(repo: Path, rev: str) -> str | None:
    result = run_git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def _is_sync(target: str, default: str, remote: str) -> bool:
    return target in {default, f"{remote}/{default}", f"{remote}/{_HEAD}"} | _UPSTREAM_NAMES


def _would_fast_forward(repo: Path, target: str) -> bool:
    """Whether a plain ``git merge target`` in ``repo`` fast-forwards HEAD."""
    if run_git(repo, "config", "--get", _MERGE_FF_CONFIG).stdout.strip().lower() == _FALSE:
        return False
    head = _resolves(repo, _HEAD)
    tip = _resolves(repo, target)
    if head is None or tip is None or head == tip:
        return False
    return run_git(repo, "merge-base", "--is-ancestor", head, tip).returncode == 0


def _ff_target(run: GitInvocation) -> tuple[str, bool] | None:
    """The work a merge/pull brings in, and whether it asks for fast-forward."""
    arguments = run.arguments
    explicit = _FF_ONLY in arguments or _FF in arguments
    if run.subcommand == _MERGE:
        if any(argument in _MERGE_NON_STARTING for argument in arguments):
            return None
        positionals = _positionals(arguments, _MERGE_VALUED)
        return (positionals[0], explicit) if positionals else None
    if run.subcommand == _PULL and explicit and _NO_FF not in arguments:
        positionals = _positionals(arguments, _PULL_VALUED)
        if len(positionals) < 2:
            return None
        source = positionals[1].removeprefix("+").split(":", 1)[0]
        return (source, True) if source else None
    return None


def fast_forward_landings(
    command: str, cwd: Path, default_for: DefaultResolver, remote: str
) -> list[str]:
    """Each merge/pull in ``command`` that fast-forwards the default branch onto work."""
    found: list[str] = []
    for run in executable_git_runs(command):
        wanted = _ff_target(run)
        if wanted is None:
            continue
        target, explicit = wanted
        for repo in invocation_directories(run, cwd):
            default = default_for(repo)
            if default is None or current_branch(repo) != default:
                continue
            if _is_sync(target, default, remote):
                continue
            if _resolves(repo, target) is None:
                continue
            if explicit or _would_fast_forward(repo, target):
                found.append(f"git {run.subcommand} {' '.join(run.arguments)}".strip())
    return found


def _pushed_sources(
    arguments: Sequence[str], branch: str | None, default: str
) -> tuple[str | None, list[str]] | None:
    """The remote named and every source pushed onto the default branch."""
    if any(argument in _PUSH_NON_MOVING for argument in arguments):
        return None
    positionals = _positionals(arguments, _PUSH_VALUED)
    remote = positionals[0] if positionals else None
    refspecs = positionals[1:]
    if any(argument in _PUSH_EVERY_BRANCH for argument in arguments):
        return remote, [default]
    if not refspecs:
        if "--tags" in arguments or branch != default:
            return remote, []
        return remote, [_HEAD]
    sources: list[str] = []
    for refspec in refspecs:
        source, _, destination = refspec.removeprefix("+").partition(":")
        if not source:
            continue
        destination = destination or source
        if destination == _HEAD:
            destination = branch or _HEAD
        if destination.removeprefix(_HEADS_PREFIX) == default:
            sources.append(source)
    return remote, sources


def _remote_tip(repo: Path, remote: str, default: str) -> str | None:
    return _resolves(repo, f"refs/remotes/{remote}/{default}")


_LoggedCommit = tuple[str, int, str, tuple[str, ...]]


def _new_commits(repo: Path, source: str, base: str | None) -> list[_LoggedCommit]:
    exclusion = [base] if base is not None else ["--remotes"]
    result = run_git(
        repo,
        "-c",
        "core.quotepath=off",
        "log",
        "--first-parent",
        "--no-renames",
        "--name-only",
        _LOG_FORMAT,
        source,
        "--not",
        *exclusion,
    )
    if result.returncode != 0:
        return []
    commits: list[_LoggedCommit] = []
    for record in result.stdout.split(_RECORD)[1:]:
        header, _, body = record.partition("\n")
        sha, parents, subject = [*header.split(_FIELD), "", ""][:3]
        paths = tuple(line for line in body.splitlines() if line.strip())
        commits.append((sha, len(parents.split()), subject, paths))
    return commits


def _exempt(parent_count: int, subject: str, paths: tuple[str, ...], policy: LandingPolicy) -> bool:
    if parent_count != 1:
        return True
    prefix = policy.plan_dir.strip("/") + "/"
    if all(path.startswith(prefix) for path in paths):
        return True
    return subject == policy.generated_claude_md_subject and all(
        PurePosixPath(path).name == _CLAUDE_MD for path in paths
    )


def direct_commits_pushed(
    command: str,
    cwd: Path,
    default_for: DefaultResolver,
    remote: str,
    policy: LandingPolicy,
) -> list[DirectCommit]:
    """The non-exempt non-merge commits ``command``'s pushes add to the default branch."""
    found: dict[str, DirectCommit] = {}
    for run in executable_git_runs(command):
        if run.subcommand != _PUSH:
            continue
        for repo in invocation_directories(run, cwd):
            default = default_for(repo)
            if default is None:
                continue
            pushed = _pushed_sources(run.arguments, current_branch(repo), default)
            if pushed is None:
                continue
            named_remote, sources = pushed
            base = _remote_tip(repo, named_remote or remote, default)
            for source in sources:
                if _resolves(repo, source) is None:
                    continue
                for sha, parents, subject, paths in _new_commits(repo, source, base):
                    if not _exempt(parents, subject, paths, policy):
                        found.setdefault(sha, DirectCommit(sha=sha, subject=subject, paths=paths))
    return list(found.values())


_CHERRY_PICK: Final[str] = "cherry-pick"
_REBASE: Final[str] = "rebase"
#: Options that end or abandon a sequence rather than re-apply anything.
_SEQUENCE_EXITS: Final[frozenset[str]] = frozenset({"--abort", "--quit"})
_PULL_REBASE_LONG: Final[str] = "--rebase"
_PULL_REBASE_SHORT: Final[str] = "-r"
_PULL_NO_REBASE: Final[frozenset[str]] = frozenset({"--no-rebase", "--rebase=false"})
_PULL_REBASE_CONFIG: Final[str] = "pull.rebase"
_CONFIG_FLAG: Final[str] = "-c"


def _pull_rebases(run: GitInvocation, repo: Path) -> bool:
    """Whether the pull ``run`` rebases: by flag, by ``-c``, or by repository config."""
    arguments = run.arguments
    if any(argument in _PULL_NO_REBASE for argument in arguments):
        return False
    if any(
        argument in (_PULL_REBASE_LONG, _PULL_REBASE_SHORT)
        or argument.startswith(f"{_PULL_REBASE_LONG}=")
        for argument in arguments
    ):
        return True
    options = run.global_options
    for index, option in enumerate(options):
        if option == _CONFIG_FLAG and index + 1 < len(options):
            key, _, value = options[index + 1].partition("=")
            if key.lower() == _PULL_REBASE_CONFIG:
                return value.lower() != _FALSE
    configured = run_git(repo, "config", "--get", _PULL_REBASE_CONFIG).stdout.strip().lower()
    return bool(configured) and configured != _FALSE


def _reapplies(run: GitInvocation, repo: Path) -> bool:
    if run.subcommand in (_CHERRY_PICK, _REBASE):
        return not any(argument in _SEQUENCE_EXITS for argument in run.arguments)
    return run.subcommand == _PULL and _pull_rebases(run, repo)


def reapplied_onto_default(command: str, cwd: Path, default_for: DefaultResolver) -> list[str]:
    """Each cherry-pick, rebase or rebasing pull ``command`` runs on the default branch."""
    found: list[str] = []
    for run in executable_git_runs(command):
        if run.subcommand not in (_CHERRY_PICK, _REBASE, _PULL):
            continue
        for repo in invocation_directories(run, cwd):
            default = default_for(repo)
            if default is None or current_branch(repo) != default:
                continue
            if _reapplies(run, repo):
                found.append(f"git {run.subcommand} {' '.join(run.arguments)}".strip())
    return found
