"""Branches held on remotes other than branches.remote (Plan 00665 G2).

Report only. A second remote (upstream, a fork) leaves refs/remotes/<other>/*
in the clone; the pools and hygiene never see them, so nothing reminds anyone
to land or retire them. This lists them for the branch sweep report. It reads
local refs only: it never fetches, never counts a branch in a pool and never
deletes one.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.utils.git_repo import run_git

_REMOTES_PREFIX = "refs/remotes/"
_SECONDS_PER_DAY = 86_400
_FIELD_COUNT = 3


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


def _merged_into(repo: Path, tip: str, default_ref: str | None) -> bool | None:
    """Whether tip is an ancestor of default_ref; None on any doubt."""
    if default_ref is None:
        return None
    result = run_git(repo, "merge-base", "--is-ancestor", tip, default_ref)
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    return None


def _parse_line(line: str, configured: str) -> tuple[str, str, str, int | None] | None:
    fields = line.split("\t")
    if len(fields) != _FIELD_COUNT or not fields[0].startswith(_REMOTES_PREFIX):
        return None
    remote, _, name = fields[0].removeprefix(_REMOTES_PREFIX).partition("/")
    if not name or name == "HEAD" or remote == configured:
        return None
    committed = int(fields[2]) if fields[2].isdigit() else None
    return remote, name, fields[1], committed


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
    stamp = time.time() if now is None else now
    found: list[OtherRemoteBranch] = []
    for line in result.stdout.splitlines():
        parsed = _parse_line(line, config.remote)
        if parsed is None:
            continue
        remote, name, tip, committed = parsed
        age = None if committed is None else max(0, int((stamp - committed) // _SECONDS_PER_DAY))
        found.append(
            OtherRemoteBranch(
                remote=remote,
                name=name,
                tip=tip,
                committed_at=committed,
                age_days=age,
                merged=_merged_into(repo, tip, default_ref),
            )
        )
    return OtherRemotes(branches=tuple(sorted(found, key=lambda b: (b.remote, b.name))))
