"""Branches held on remotes other than branches.remote (Plan 00665 G2).

Report only. A second remote (upstream, a fork) leaves refs/remotes/<other>/*
in the clone; the pools and hygiene never see them, so nothing reminds anyone
to land or retire them. The listing for the branch sweep report reads local refs
only: it never fetches, never counts a branch in a pool and never deletes one.
:func:`judge_on_remote` is how a command judges such a remote for one run.
"""

from __future__ import annotations

import time
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.utils import git_sync
from claude_code_hooks_daemon.utils.git_repo import run_git

_REMOTES_PREFIX = "refs/remotes/"
_SECONDS_PER_DAY = 86_400
_FIELD_COUNT = 3

#: Unmerged branches the text report lists per remote before "and N more" (--all lifts it).
OTHER_REMOTES_LIST_LIMIT = 10


class UnknownRemoteError(ValueError):
    """``--on-remote`` named a remote no run can judge; the message says why and what to do."""


def judge_on_remote(repo: Path, config: BranchesConfig, remote: str) -> BranchesConfig:
    """The branch settings for a run that judges ``remote`` (GitHub #955)."""
    if remote == config.remote:
        return config
    known = git_sync.remotes(repo)
    if remote not in known:
        raise UnknownRemoteError(
            f"`{remote}` is not a remote of this repository ({', '.join(known) or 'it has none'})"
        )
    judged = config.for_remote(remote, own_default=git_sync.resolve_default_branch(config, repo))
    if git_sync.resolve_remote_default_branch(judged, repo) is None:
        raise UnknownRemoteError(
            f"the default branch of `{remote}` is not known here, so nothing can be judged "
            f"against it; run `git remote set-head {remote} --auto`, then this command again"
        )
    return judged


@dataclass(frozen=True)
class OtherRemoteBranch:
    """One branch ref of a remote other than the configured one."""

    remote: str
    name: str
    tip: str
    committed_at: int | None
    age_days: int | None
    #: True/False when judged against the default ref; None when it cannot be.
    merged: bool | None


@dataclass(frozen=True)
class OtherRemotes:
    """The branches on other remotes, or why they could not be listed."""

    branches: tuple[OtherRemoteBranch, ...]
    failure: str | None = None


def _merged_refs(repo: Path, default_ref: str | None) -> frozenset[str] | None:
    """Every remote-tracking ref merged into default_ref, in one call; None on any doubt."""
    if default_ref is None:
        return None
    result = run_git(
        repo, "for-each-ref", f"--merged={default_ref}", "--format=%(refname)", "refs/remotes"
    )
    if result.returncode != 0:
        return None
    return frozenset(result.stdout.split())


def _split_remote(refname: str, remotes: Sequence[str]) -> tuple[str, str]:
    """Split refs/remotes/<remote>/<name>, matching the longest configured remote name.

    A ref of a remote no longer configured falls back to the first path segment.
    """
    rest = refname.removeprefix(_REMOTES_PREFIX)
    for remote in sorted(remotes, key=len, reverse=True):
        if rest.startswith(f"{remote}/"):
            return remote, rest.removeprefix(f"{remote}/")
    remote, _, name = rest.partition("/")
    return remote, name


def _parse_line(
    line: str, configured: str, remotes: Sequence[str]
) -> tuple[str, str, str, str, int | None] | None:
    fields = line.split("\t")
    if len(fields) != _FIELD_COUNT or not fields[0].startswith(_REMOTES_PREFIX):
        return None
    remote, name = _split_remote(fields[0], remotes)
    if not name or name == "HEAD" or remote == configured:
        return None
    committed = int(fields[2]) if fields[2].isdigit() else None
    return fields[0], remote, name, fields[1], committed


def collect_other_remotes(
    repo: Path,
    config: BranchesConfig,
    default_ref: str | None,
    *,
    now: float | None = None,
) -> OtherRemotes:
    """List refs/remotes/<other>/* for every remote but config.remote."""
    result = run_git(
        repo,
        "for-each-ref",
        "--format=%(refname)%09%(objectname)%09%(committerdate:unix)",
        _REMOTES_PREFIX.rstrip("/"),
    )
    if result.returncode != 0:
        return OtherRemotes(
            branches=(), failure=result.stderr.strip() or f"git exited {result.returncode}"
        )
    names = run_git(repo, "remote")
    if names.returncode != 0:
        return OtherRemotes(
            branches=(), failure=names.stderr.strip() or f"git remote exited {names.returncode}"
        )
    remotes = names.stdout.split()
    merged_refs = _merged_refs(repo, default_ref)
    stamp = time.time() if now is None else now
    found: list[OtherRemoteBranch] = []
    for line in result.stdout.splitlines():
        parsed = _parse_line(line, config.remote, remotes)
        if parsed is None:
            continue
        refname, remote, name, tip, committed = parsed
        age = None if committed is None else max(0, int((stamp - committed) // _SECONDS_PER_DAY))
        found.append(
            OtherRemoteBranch(
                remote=remote,
                name=name,
                tip=tip,
                committed_at=committed,
                age_days=age,
                merged=None if merged_refs is None else refname in merged_refs,
            )
        )
    return OtherRemotes(branches=tuple(sorted(found, key=lambda b: (b.remote, b.name))))
