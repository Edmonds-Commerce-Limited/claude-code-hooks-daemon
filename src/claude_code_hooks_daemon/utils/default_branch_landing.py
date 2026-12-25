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
* :func:`default_moved_before_push` -- a push in the same command as an
  earlier run that may move the local default branch, whose range the push
  reading cannot compute from the refs as they are when the hook fires.

Each run is judged on every branch it may run on, with the switches earlier
in the same command simulated (:mod:`...utils.branch_simulation`).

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

from claude_code_hooks_daemon.utils.branch_simulation import (
    Branch,
    RunSite,
    rebase_branch,
    run_sites,
)
from claude_code_hooks_daemon.utils.branch_simulation import (
    positionals as _positionals,
)
from claude_code_hooks_daemon.utils.git_commit_parsing import GitInvocation
from claude_code_hooks_daemon.utils.git_repo import run_git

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
_UPSTREAM_NAMES: Final[frozenset[str]] = frozenset({"@{u}", "@{upstream}"})
_FETCH: Final[str] = "fetch"
_FETCH_HEAD: Final[str] = "FETCH_HEAD"
#: The remote name meaning "this repository" to fetch and pull.
_LOCAL_REMOTE: Final[str] = "."
_PULL_FF_CONFIG: Final[str] = "pull.ff"
_FETCH_VALUED: Final[frozenset[str]] = frozenset(
    {"-j", "--jobs", "-o", "--server-option", "--depth", "--deepen", "--upload-pack"}
)
#: Push flags that move no branch on the remote, or only report.
_PUSH_NON_MOVING: Final[frozenset[str]] = frozenset({"-n", "--dry-run", "-d", "--delete"})
_PUSH_EVERY_BRANCH: Final[frozenset[str]] = frozenset({"--all", "--mirror", "--branches"})
_REPO_OPTION: Final[str] = "--repo"
_PUSH_DEFAULT_CONFIG: Final[str] = "push.default"
_PUSH_SIMPLE: Final[str] = "simple"
_PUSH_NOTHING: Final[str] = "nothing"
_PUSH_MATCHING: Final[str] = "matching"
_PUSH_TO_UPSTREAM: Final[frozenset[str]] = frozenset({"upstream", "tracking"})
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
    #: True when the remote's default branch was not fetched, so the commit's
    #: whole first-parent history was judged rather than only what is new.
    base_unknown: bool = False


def _resolves(repo: Path, rev: str) -> str | None:
    result = run_git(repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}")
    return result.stdout.strip() if result.returncode == 0 and result.stdout.strip() else None


def _is_sync(repo: Path, target: str, default: str, remote: str) -> bool:
    """Whether bringing in ``target`` only syncs the default branch with its remote copy.

    By name (the branch itself, its remote copy, its upstream), or because the
    target's commit is already on the remote default branch, so nothing lands.
    """
    if target in {default, f"{remote}/{default}", f"{remote}/{_HEAD}"} | _UPSTREAM_NAMES:
        return True
    tip = _resolves(repo, target)
    remote_default = _remote_tip(repo, remote, default)
    if tip is None or remote_default is None:
        return False
    return run_git(repo, "merge-base", "--is-ancestor", tip, remote_default).returncode == 0


def _ff_setting(repo: Path, keys: Sequence[str]) -> str:
    """The first of ``keys`` set in ``repo``'s config, lower-cased, or empty."""
    for key in keys:
        value = run_git(repo, "config", "--get", key).stdout.strip().lower()
        if value:
            return value
    return ""


def _would_fast_forward(repo: Path, target: str, branch: str, keys: Sequence[str]) -> bool:
    """Whether a plain merge of ``target`` run on ``branch`` fast-forwards it.

    ``keys`` are the config keys that can forbid the fast-forward, most
    specific first (``pull.ff`` before ``merge.ff`` for a pull).
    """
    if _ff_setting(repo, keys) == _FALSE:
        return False
    head = _resolves(repo, f"{_HEADS_PREFIX}{branch}")
    tip = _resolves(repo, target)
    if head is None or tip is None or head == tip:
        return False
    return run_git(repo, "merge-base", "--is-ancestor", head, tip).returncode == 0


def _remote_ref(remote_name: str, refspec: str) -> str | None:
    """The ref a fetch or pull of ``refspec`` from ``remote_name`` brings in."""
    source = refspec.removeprefix("+").split(":", 1)[0].removeprefix(_HEADS_PREFIX)
    if not source:
        return None
    return source if remote_name == _LOCAL_REMOTE else f"{remote_name}/{source}"


def _ff_target(run: GitInvocation) -> tuple[str, bool] | None:
    """The work a merge/pull brings in, and whether it asks for fast-forward."""
    arguments = run.arguments
    explicit = _FF_ONLY in arguments or _FF in arguments
    if run.subcommand == _MERGE:
        if any(argument in _MERGE_NON_STARTING for argument in arguments):
            return None
        positionals = _positionals(arguments, _MERGE_VALUED)
        return (positionals[0], explicit) if positionals else None
    if run.subcommand == _PULL and _NO_FF not in arguments:
        positionals = _positionals(arguments, _PULL_VALUED)
        if len(positionals) < 2:
            return None
        source = _remote_ref(positionals[0], positionals[1])
        return (source, explicit) if source else None
    return None


def _fetched_head(site: RunSite, sites: Sequence[RunSite], default: str, remote: str) -> str:
    """What FETCH_HEAD names when ``site`` runs, given the fetches before it in the command.

    A fetch of a named ref makes it that ref's remote copy; a fetch of no ref
    makes it the remote's default branch. With no such fetch FETCH_HEAD is
    read from the repository as it is.
    """
    fetches = [
        earlier
        for earlier in sites
        if earlier.repo == site.repo
        and earlier.run.position < site.run.position
        and earlier.run.subcommand == _FETCH
    ]
    if not fetches:
        return _FETCH_HEAD
    words = _positionals(fetches[-1].run.arguments, _FETCH_VALUED)
    fetched_from = words[0] if words else remote
    named = _remote_ref(fetched_from, words[1]) if len(words) > 1 else None
    return named or f"{fetched_from}/{default}"


@dataclass(frozen=True)
class _Landing:
    """What a merge or pull brings onto the branch it runs on."""

    target: str
    explicit: bool
    #: The target names a ref the command itself fetches, or a pull's source:
    #: if it cannot be resolved now, it cannot be judged, so it is refused.
    must_resolve: bool


def _landing(site: RunSite, sites: Sequence[RunSite], default: str, remote: str) -> _Landing | None:
    wanted = _ff_target(site.run)
    if wanted is None:
        return None
    target, explicit = wanted
    must_resolve = site.run.subcommand == _PULL
    if target == _FETCH_HEAD:
        target = _fetched_head(site, sites, default, remote)
        must_resolve = target != _FETCH_HEAD
    if _is_sync(site.directory, target, default, remote):
        return None
    return _Landing(target=target, explicit=explicit, must_resolve=must_resolve)


#: The runs each reading judges; a command with none of them reads no git state.
_LANDING_RUNS: Final[frozenset[str]] = frozenset({_MERGE, _PULL})
_PUSH_RUNS: Final[frozenset[str]] = frozenset({_PUSH})


def fast_forward_landings(
    command: str, cwd: Path, default_for: DefaultResolver, remote: str
) -> list[str]:
    """Each merge/pull in ``command`` that fast-forwards the default branch onto work.

    A pull's source and a FETCH_HEAD the same command fetches are judged as
    their remote-tracking refs; one that cannot be resolved is reported (it
    cannot be judged, so it is refused rather than allowed).
    """
    sites = run_sites(command, cwd, _LANDING_RUNS)
    found: list[str] = []
    for site in sites:
        repo = site.directory
        default = default_for(repo)
        if default is None or default not in site.branches:
            continue
        landing = _landing(site, sites, default, remote)
        if landing is None:
            continue
        if _resolves(repo, landing.target) is None:
            if landing.must_resolve:
                found.append(f"{_describe(site.run)} ({landing.target} is not fetched)")
            continue
        keys = (
            (_PULL_FF_CONFIG, _MERGE_FF_CONFIG)
            if site.run.subcommand == _PULL
            else (_MERGE_FF_CONFIG,)
        )
        if landing.explicit or _would_fast_forward(repo, landing.target, default, keys):
            found.append(_describe(site.run))
    return found


def _describe(run: GitInvocation) -> str:
    return f"git {run.subcommand} {' '.join(run.arguments)}".strip()


def _push_remote_option(arguments: Sequence[str]) -> str | None:
    """The value of ``--repo``, in either spelling, or None."""
    for index, argument in enumerate(arguments):
        if argument.startswith(f"{_REPO_OPTION}="):
            return argument.split("=", 1)[1]
        if argument == _REPO_OPTION and index + 1 < len(arguments):
            return arguments[index + 1]
    return None


def _config(repo: Path, key: str) -> str:
    return run_git(repo, "config", "--get", key).stdout.strip()


def _remote_name(repo: Path, named: str) -> str:
    """``named`` as a configured remote: itself, or the remote whose URL it is."""
    listed = run_git(repo, "config", "--get-regexp", r"^remote\..*\.url$")
    for line in listed.stdout.splitlines():
        key, _, url = line.partition(" ")
        name = key.removeprefix("remote.").removesuffix(".url")
        if named in (name, url):
            return name
    return named


def _default_push_remote(repo: Path, branch: Branch, fallback: str) -> str:
    """The remote a push naming none goes to, as git chooses it."""
    keys = [f"branch.{branch}.pushRemote", "remote.pushDefault", f"branch.{branch}.remote"]
    if branch is None:
        keys = ["remote.pushDefault"]
    for key in keys:
        value = _config(repo, key)
        if value:
            return value
    return fallback


def _qualified(ref: str) -> str:
    return ref if ref.startswith("refs/") else f"{_HEADS_PREFIX}{ref}"


def _glob_source(source: str, destination: str, default: str) -> str | None:
    """The source a ``*`` refspec pushes onto the default branch, or None."""
    target = f"{_HEADS_PREFIX}{default}"
    prefix, _, suffix = _qualified(destination).partition("*")
    if not (target.startswith(prefix) and target.endswith(suffix)):
        return None
    matched = target[len(prefix) : len(target) - len(suffix)]
    return _qualified(source).replace("*", matched, 1)


def _refspec_sources(refspecs: Sequence[str], branch: Branch, head: str, default: str) -> list[str]:
    """Every source among ``refspecs`` whose destination is the default branch."""
    sources: list[str] = []
    for refspec in refspecs:
        source, _, destination = refspec.removeprefix("+").partition(":")
        if not source:
            continue
        destination = destination or source
        if "*" in destination:
            globbed = _glob_source(source, destination, default)
            if globbed is not None:
                sources.append(globbed)
            continue
        if destination == _HEAD:
            destination = branch or _HEAD
        if destination.removeprefix(_HEADS_PREFIX) == default:
            sources.append(head if source == _HEAD else source)
    return sources


def _implicit_sources(
    repo: Path, remote: str, branch: Branch, head: str, default: str
) -> list[str]:
    """What a push naming no refspec sends onto the default branch.

    ``remote.<name>.push`` refspecs first, else ``push.default`` (git's
    default, ``simple``, pushes the branch to its own name).
    """
    configured = run_git(repo, "config", "--get-all", f"remote.{remote}.push").stdout.split()
    if configured:
        return _refspec_sources(configured, branch, head, default)
    mode = _config(repo, _PUSH_DEFAULT_CONFIG).lower() or _PUSH_SIMPLE
    if mode == _PUSH_NOTHING:
        return []
    if mode == _PUSH_MATCHING:
        own = f"{_HEADS_PREFIX}{default}"
        return [own] if _resolves(repo, own) is not None else []
    if branch is None:
        return []
    if mode in _PUSH_TO_UPSTREAM:
        merge = _config(repo, f"branch.{branch}.merge")
        return [head] if merge.removeprefix(_HEADS_PREFIX) == default else []
    return [head] if branch == default else []


def _pushed_sources(
    repo: Path, arguments: Sequence[str], branch: Branch, default: str, fallback_remote: str
) -> tuple[str, list[str]] | None:
    """The remote a push goes to, and every source it pushes onto the default branch.

    ``branch`` is the branch the push runs on (None: detached), which may be
    a branch an earlier switch in the same command checks out, so HEAD is
    spelled as that branch's ref rather than read from the repository now.
    The remote is ``--repo`` or the first positional (a URL of a configured
    remote counts as that remote), else the one git would choose.
    """
    if any(argument in _PUSH_NON_MOVING for argument in arguments):
        return None
    head = f"{_HEADS_PREFIX}{branch}" if branch is not None else _HEAD
    named = _push_remote_option(arguments)
    words = _positionals(arguments, _PUSH_VALUED)
    if named is None and words:
        named, words = words[0], words[1:]
    remote = (
        _remote_name(repo, named) if named else _default_push_remote(repo, branch, fallback_remote)
    )
    if any(argument in _PUSH_EVERY_BRANCH for argument in arguments):
        return remote, [f"{_HEADS_PREFIX}{default}"]
    if words:
        return remote, _refspec_sources(words, branch, head, default)
    if "--tags" in arguments:
        return remote, []
    return remote, _implicit_sources(repo, remote, branch, head, default)


def _remote_tip(repo: Path, remote: str, default: str) -> str | None:
    return _resolves(repo, f"refs/remotes/{remote}/{default}")


#: (sha, parent count, subject, paths changed against the first parent).
LoggedCommit = tuple[str, int, str, tuple[str, ...]]


def log_commits(
    repo: Path,
    revisions: Sequence[str],
    *,
    first_parent: bool = False,
    no_merges: bool = False,
    limit: int | None = None,
) -> list[LoggedCommit]:
    """The commits ``git log <revisions>`` walks, newest first, from ONE git process.

    Empty when git fails: each reading built on it fails open on a git it
    cannot run, as the push reading always has.
    """
    options = [
        *(["--first-parent"] if first_parent else []),
        *(["--no-merges"] if no_merges else []),
        *([f"--max-count={limit}"] if limit is not None else []),
    ]
    result = run_git(
        repo,
        "-c",
        "core.quotepath=off",
        "log",
        *options,
        "--no-renames",
        "--name-only",
        _LOG_FORMAT,
        *revisions,
    )
    if result.returncode != 0:
        return []
    commits: list[LoggedCommit] = []
    for record in result.stdout.split(_RECORD)[1:]:
        header, _, body = record.partition("\n")
        sha, parents, subject = [*header.split(_FIELD), "", ""][:3]
        paths = tuple(line for line in body.splitlines() if line.strip())
        commits.append((sha, len(parents.split()), subject, paths))
    return commits


def _new_commits(repo: Path, source: str, base: str | None) -> list[LoggedCommit]:
    exclusion = ["--not", base] if base is not None else []
    return log_commits(repo, [source, *exclusion], first_parent=True)


def exempt_commit(
    parent_count: int, subject: str, paths: tuple[str, ...], policy: LandingPolicy
) -> bool:
    """Whether the owner's rulings exempt a commit from the merge-commit-only rule.

    A merge or the root commit (any parent count but one), a commit touching
    only the plan directory, and the daemon's regenerated CLAUDE.md commit.
    """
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
    return direct_commits_in_ranges(
        pushed_default_ranges(command, cwd, default_for, remote), policy
    )


@dataclass(frozen=True)
class PushedRange:
    """One update a push would make to the default branch: ``base..tip`` in ``repo``."""

    repo: Path
    default: str
    tip: str
    #: The remote's default branch as this clone last fetched it; None when unknown.
    base: str | None


def pushed_default_ranges(
    command: str, cwd: Path, default_for: DefaultResolver, remote: str
) -> list[PushedRange]:
    """Every update ``command``'s pushes would make to a remote default branch."""
    ranges: list[PushedRange] = []
    for site in run_sites(command, cwd, _PUSH_RUNS):
        if site.run.subcommand != _PUSH:
            continue
        repo = site.directory
        default = default_for(repo)
        if default is None:
            continue
        for branch in site.branches:
            pushed = _pushed_sources(repo, site.run.arguments, branch, default, remote)
            if pushed is None:
                continue
            pushed_to, sources = pushed
            base = _remote_tip(repo, pushed_to, default)
            for source in sources:
                tip = _resolves(repo, source)
                if tip is not None:
                    ranges.append(PushedRange(repo=repo, default=default, tip=tip, base=base))
    return ranges


def direct_commits_in_ranges(
    ranges: Sequence[PushedRange], policy: LandingPolicy
) -> list[DirectCommit]:
    """The direct commits of every range, each listed once."""
    found: dict[str, DirectCommit] = {}
    for pushed in ranges:
        for commit in direct_commits_in_range(pushed.repo, pushed.tip, pushed.base, policy):
            found.setdefault(commit.sha, commit)
    return list(found.values())


def direct_commits_in_range(
    repo: Path, tip: str, base: str | None, policy: LandingPolicy
) -> list[DirectCommit]:
    """The non-exempt non-merge commits on ``tip``'s first-parent line that ``base`` lacks.

    The one reading both the PreToolUse push guard and the git pre-push hook
    use. ``base`` None (the remote's default branch is not known) judges the
    whole first-parent history: the push cannot be shown to add nothing, so
    it fails closed, and each commit says so.
    """
    return [
        DirectCommit(sha=sha, subject=subject, paths=paths, base_unknown=base is None)
        for sha, parents, subject, paths in _new_commits(repo, tip, base)
        if not exempt_commit(parents, subject, paths, policy)
    ]


def recent_landings(
    repo: Path, remote: str, default: str, policy: LandingPolicy, *, limit: int
) -> tuple[int, int]:
    """(direct commits, merges) among the last ``limit`` first-parent commits of ``default``.

    Read from the remote's copy, or the local branch before the first push. Exempt
    non-merge commits count as neither.
    """
    tip = _remote_tip(repo, remote, default) or _resolves(repo, f"{_HEADS_PREFIX}{default}")
    if tip is None:
        return 0, 0
    commits = log_commits(repo, [tip], first_parent=True, limit=limit)
    merges = sum(1 for _sha, parents, _subject, _paths in commits if parents > 1)
    direct = sum(
        1
        for _sha, parents, subject, paths in commits
        if not exempt_commit(parents, subject, paths, policy)
    )
    return direct, merges


def _pushes_default(site: RunSite, default: str, remote: str) -> bool:
    """Whether the push ``site`` may update the remote default branch."""
    for branch in site.branches:
        pushed = _pushed_sources(site.directory, site.run.arguments, branch, default, remote)
        if pushed is not None and pushed[1]:
            return True
    return False


_CHERRY_PICK: Final[str] = "cherry-pick"
_REBASE: Final[str] = "rebase"
#: Options that end or abandon a sequence rather than re-apply anything.
_SEQUENCE_EXITS: Final[frozenset[str]] = frozenset({"--abort", "--quit"})
_PULL_REBASE_LONG: Final[str] = "--rebase"
_PULL_REBASE_SHORT: Final[str] = "-r"
_PULL_NO_REBASE: Final[frozenset[str]] = frozenset({"--no-rebase", "--rebase=false"})
_PULL_REBASE_CONFIG: Final[str] = "pull.rebase"
_CONFIG_FLAG: Final[str] = "-c"


def _pull_rebases(run: GitInvocation, repo: Path, default: str) -> bool:
    """Whether the pull ``run`` re-applies commits onto ``default``.

    It must rebase (by flag, by ``-c`` or by repository config; ``--ff-only``
    wins over all three, as git honours it) and have something to re-apply:
    a source other than the default branch, or local commits the upstream
    lacks. A rebase of nothing re-applies nothing.
    """
    if _FF_ONLY in run.arguments or not _pull_rebase_requested(run, repo):
        return False
    words = _positionals(run.arguments, _PULL_VALUED)
    if len(words) > 1:
        source = _remote_ref(_LOCAL_REMOTE, words[1])
        if source is not None and source != default:
            return True
    return _has_local_commits(repo, default)


def _has_local_commits(repo: Path, branch: str) -> bool:
    """Whether ``branch`` has commits its upstream lacks (True when that is unknown)."""
    result = run_git(repo, "rev-list", "--count", f"{branch}@{{u}}..{branch}")
    if result.returncode != 0:
        return True
    return result.stdout.strip() != "0"


def _pull_rebase_requested(run: GitInvocation, repo: Path) -> bool:
    """Whether the pull ``run`` is asked to rebase: by flag, ``-c`` or repository config."""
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


_REAPPLYING_RUNS: Final[frozenset[str]] = frozenset({_CHERRY_PICK, _REBASE, _PULL})


_ONTO: Final[str] = "--onto"


def _rebase_bases(arguments: Sequence[str]) -> list[str] | None:
    """The upstream and any ``--onto`` base of a rebase, or None if it does anything else.

    Only ``git rebase [--onto <base>] <upstream>`` qualifies: any other option
    (``-i``, ``--exec``, ``--root``, ...), a ``<branch>`` argument or an
    implied upstream may rewrite commits even when the bases are HEAD.
    """
    bases: list[str] = []
    upstreams: list[str] = []
    index = 0
    while index < len(arguments):
        argument = arguments[index]
        if argument == _ONTO and index + 1 < len(arguments):
            bases.append(arguments[index + 1])
            index += 2
            continue
        if argument.startswith(f"{_ONTO}="):
            bases.append(argument.removeprefix(f"{_ONTO}="))
        elif argument.startswith("-"):
            return None
        else:
            upstreams.append(argument)
        index += 1
    return bases + upstreams if len(upstreams) == 1 else None


def _rebase_is_no_op(site: RunSite, sites: Sequence[RunSite]) -> bool:
    """Whether the rebase ``site`` re-applies nothing: every base is HEAD's own commit.

    Judged only for the first git run of its repository in the command, so
    HEAD and the bases are read as the rebase will see them; resolving them
    costs git calls on this deny path alone.
    """
    if any(other.repo == site.repo and other.run.position < site.run.position for other in sites):
        return False
    bases = _rebase_bases(site.run.arguments)
    if bases is None:
        return False
    head = _resolves(site.directory, _HEAD)
    return head is not None and all(_resolves(site.directory, base) == head for base in bases)


def _reapplies(run: GitInvocation, repo: Path, default: str) -> bool:
    if run.subcommand in (_CHERRY_PICK, _REBASE):
        return not any(argument in _SEQUENCE_EXITS for argument in run.arguments)
    return run.subcommand == _PULL and _pull_rebases(run, repo, default)


def reapplied_onto_default(command: str, cwd: Path, default_for: DefaultResolver) -> list[str]:
    """Each cherry-pick, rebase or rebasing pull ``command`` runs on the default branch."""
    found: list[str] = []
    sites = run_sites(command, cwd, _REAPPLYING_RUNS)
    for site in sites:
        if site.run.subcommand not in _REAPPLYING_RUNS:
            continue
        default = default_for(site.directory)
        if default is None or default not in _rewritten_branches(site):
            continue
        if _reapplies(site.run, site.directory, default) and not (
            site.run.subcommand == _REBASE and _rebase_is_no_op(site, sites)
        ):
            found.append(_describe(site.run))
    return found


def _rewritten_branches(site: RunSite) -> frozenset[Branch]:
    """The branches a run may rewrite: a rebase's ``<branch>`` argument, else HEAD's."""
    named = rebase_branch(site.run)
    return frozenset({named}) if named is not None else site.branches


_RESET: Final[str] = "reset"
_AM: Final[str] = "am"
_BRANCH: Final[str] = "branch"
_UPDATE_REF: Final[str] = "update-ref"
_CHECKOUT: Final[str] = "checkout"
_SWITCH: Final[str] = "switch"
#: Runs that move the branch checked out when they run on it.
_MOVES_CHECKED_OUT: Final[frozenset[str]] = frozenset({_CHERRY_PICK, _REBASE, _RESET, _AM})
#: ``git branch`` options that force a branch onto another commit, by rename or reset.
_BRANCH_FORCING: Final[frozenset[str]] = frozenset(
    {"-f", "--force", "-m", "-M", "--move", "-c", "-C", "--copy"}
)
#: Switch options that reset an existing branch to a start point.
_FORCE_CREATING: Final[frozenset[str]] = frozenset({"-B", "-C", "--force-create"})
_RESET_KEEPING_HEAD: Final[frozenset[str]] = frozenset({_HEAD, "@"})


def _names_default(words: Sequence[str], default: str) -> bool:
    return any(word.removeprefix(_HEADS_PREFIX) == default for word in words)


def _moves_default(site: RunSite, sites: Sequence[RunSite], default: str, remote: str) -> bool:
    """Whether ``site`` may move the local default branch onto other commits."""
    run = site.run
    arguments = run.arguments
    if run.subcommand == _BRANCH:
        return any(a in _BRANCH_FORCING for a in arguments) and _names_default(
            _positionals(arguments, frozenset()), default
        )
    if run.subcommand == _UPDATE_REF:
        words = _positionals(arguments, frozenset({"-m"}))
        return bool(words) and words[0].removeprefix(_HEADS_PREFIX) == default
    if run.subcommand in (_CHECKOUT, _SWITCH):
        return any(
            argument in _FORCE_CREATING
            and index + 1 < len(arguments)
            and arguments[index + 1] == default
            for index, argument in enumerate(arguments)
        )
    if default not in _rewritten_branches(site):
        return False
    if run.subcommand == _RESET:
        words = _positionals(arguments, frozenset())
        return bool(words) and words[0] not in _RESET_KEEPING_HEAD
    if run.subcommand in _MOVES_CHECKED_OUT:
        return not any(argument in _SEQUENCE_EXITS for argument in arguments)
    if run.subcommand == _MERGE and _NO_FF in arguments:
        return False
    return _landing(site, sites, default, remote) is not None


def default_moved_before_push(
    command: str, cwd: Path, default_for: DefaultResolver, remote: str
) -> list[str]:
    """Each push to the default branch that an earlier run of ``command`` may change.

    The push reading computes what a push adds from the refs as they are when
    the hook fires. A run earlier in the same command that moves the local
    default branch (a fast-forward, a re-application, a reset, a forced
    branch move) changes that answer before the push runs, so such a push is
    reported for the caller to refuse; pushed in a call of its own, it is
    judged against the moved branch. A ``--no-ff`` merge and a sync with the
    remote copy add no direct commit and do not count; a commit made earlier
    in the command is left to the push-time hook.
    """
    sites = run_sites(command, cwd, _PUSH_RUNS)
    found: list[str] = []
    for index, push in enumerate(sites):
        if push.run.subcommand != _PUSH:
            continue
        default = default_for(push.directory)
        if default is None or not _pushes_default(push, default, remote):
            continue
        movers = [
            earlier
            for earlier in sites[:index]
            if earlier.repo == push.repo
            and earlier.run.position < push.run.position
            and _moves_default(earlier, sites, default, remote)
        ]
        if movers:
            found.append(f"{_describe(movers[-1].run)}, then {_describe(push.run)}")
    return found


_LISTED_COMMITS: Final[int] = 10
_SHORT_SHA: Final[int] = 12


def describe_direct_commits(commits: Sequence[DirectCommit]) -> str:
    """The offending commits, one line each, for a denial; says when the base was unknown."""
    lines = [
        f"  {commit.sha[:_SHORT_SHA]} {commit.subject}" for commit in commits[:_LISTED_COMMITS]
    ]
    hidden = len(commits) - _LISTED_COMMITS
    if hidden > 0:
        lines.append(f"  ... and {hidden} more")
    text = "Non-merge commits this push adds to the default branch:\n" + "\n".join(lines)
    if any(commit.base_unknown for commit in commits):
        text += (
            "\n\nThe remote's default branch is not fetched here, so what the push adds "
            "cannot be told from what the remote already has: every commit on the pushed "
            "line was judged. Fetch the remote's default branch first, then push again."
        )
    return text
