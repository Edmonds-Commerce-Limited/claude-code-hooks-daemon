"""The one executor every branch delete route calls, with the commit the decision proved.

:func:`branch_delete_decision.decide_deletions` proves a branch AT one commit. A tip
check made before a plain ``git branch -D`` leaves a gap in which a commit can land and
be lost, so every delete here is conditional on that commit:

* a local branch goes by ``git update-ref --no-deref -d <ref> <oid>``, which git refuses
  under the ref's lock when the ref is no longer ``<oid>``;
* a remote branch goes by ``git push --force-with-lease=<ref>:<oid> <remote> :<ref>``,
  which the remote refuses when its tip is no longer ``<oid>``.

A refused delete keeps the branch and is reported, never retried.
"""

from __future__ import annotations

import logging
import re
import shlex
import time
from collections.abc import Mapping
from enum import Enum
from pathlib import Path

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import HEADS_PREFIX, run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env

logger = logging.getLogger(__name__)

#: Waits before each new try while another git holds the config lock, in seconds.
_CONFIG_LOCK_WAITS = (0.1, 0.2, 0.4, 0.8)
_CONFIG_LOCKED = "could not lock config file"
#: How git names a lock file that is already there.
_LOCK_IN_THE_WAY = re.compile(r"Unable to create '(?P<path>[^\n]+\.lock)': File exists")
_AGE_UNITS = ((86400, "day"), (3600, "hour"), (60, "minute"), (1, "second"))
#: The wait, replaced by a test.
_sleep = time.sleep


_GIT_REFUSED_TEXT = "git refused the remote delete"

#: Lower-case stderr fragments of a git push that had no usable credential.
_AUTH_MARKERS = (
    "could not read username",
    "could not read password",
    "authentication failed",
    "permission denied (publickey",
    "terminal prompts disabled",
)

AUTH_FAILED_TEXT = (
    "authentication failed: git has no credential for this remote, so nothing was "
    "deleted and the proof was not refused. Configure a credential helper (for example "
    "`git config --local credential.helper '!gh auth git-credential'`) or switch to an "
    "ssh remote, then run the command again"
)


class PushFailureKind(Enum):
    """Why a remote delete push failed after the proof had accepted the branch."""

    REFUSED = "refused"
    AUTHENTICATION = "authentication"


class PushRefusal(str):
    """A skip line for a delete whose push failed; ``kind`` says how.

    A ``str`` so every caller that lists skip lines keeps working, and typed so a
    reader routes on the kind instead of on the wording: such a branch passed the
    proof, so the voted route does not apply to it.
    """

    kind: PushFailureKind

    def __new__(cls, text: str, kind: PushFailureKind) -> PushRefusal:
        obj = super().__new__(cls, text)
        obj.kind = kind
        return obj


def _budget() -> float:
    return scaled_timeout(Timeout.GIT_CONTEXT, Timeout.GIT_WORKTREE_CLEANUP_MAX)


def _remove_branch_config(repo: Path, name: str) -> None:
    """Drop ``branch.<name>.*`` as ``git branch -D`` does; never raises.

    Called only after the ref is gone, so a failure here cannot undo the removal and
    must not be reported as a refusal. It is logged with the command that removes the
    section: a later branch of the name would inherit it. Another git writing the
    config holds its lock for a moment only, so that is waited for (GitHub #1110).
    """
    listing = run_git(
        repo, "config", "--local", "--name-only", "--list", timeout=Timeout.GIT_CONTEXT
    )
    if listing.returncode != 0:
        logger.warning(
            "branch %s removed, but its config could not be listed: %s",
            name,
            listing.stderr.strip() or "no detail",
        )
        return
    prefix = f"branch.{name}."
    if not any(key.startswith(prefix) for key in listing.stdout.splitlines()):
        return
    section = f"branch.{name}"
    detail = ""
    for wait in (*_CONFIG_LOCK_WAITS, None):
        result = run_git(repo, "config", "--remove-section", section, timeout=Timeout.GIT_CONTEXT)
        if result.returncode == 0:
            return
        detail = result.stderr.strip()
        if wait is None or _CONFIG_LOCKED not in detail:
            break
        _sleep(wait)
    logger.warning(
        "branch %s removed, but its config section could not be removed: %s. A later branch of "
        "that name would inherit it; remove it with: git config --remove-section %s",
        name,
        detail or "no detail",
        shlex.quote(section),
    )


def _refusal(what: str, detail: str) -> str:
    """The refusal line; one over a lock file says how old it is and what to rule out first."""
    found = _LOCK_IN_THE_WAY.search(detail)
    if found is None:
        return f"{what} was not deleted: {detail}"
    lock = Path(found["path"])
    try:
        age = max(0, int(time.time() - lock.stat().st_mtime))
    except OSError as exc:
        log_and_continue(logger, exc, reason="the lock went or cannot be read, so it has no age")
        return f"{what} was not deleted: the lock file {lock} was in the way. Run the command again"
    size, unit = next(((s, u) for s, u in _AGE_UNITS if age >= s), _AGE_UNITS[-1])
    count = age // size
    return (
        f"{what} was not deleted: the lock file {lock} is in the way, {count} "
        f"{unit}{'' if count == 1 else 's'} old. A git that is still running may hold it, also "
        "one in another container or on another host that shares the repository: rule that out "
        "first. Only a lock that no running git holds is a leftover, and then removing that one "
        "file lets this command through. The daemon never removes it"
    )


def delete_local_branch(repo: Path, name: str, proven_oid: str) -> str | None:
    """Delete ``refs/heads/<name>`` only while it is still ``proven_oid``.

    Two checks ``git branch -D`` makes are skipped by ``update-ref --no-deref``, so they
    are made here immediately before it: a symbolic ref is refused (the compare is
    skipped for one), and so is a branch any worktree holds.

    Returns None when the branch went, else the reason nothing was deleted.
    """
    # Imported here: the safety module imports this one.
    from claude_code_hooks_daemon.daemon.branch_safety import checked_out_refusal

    ref = f"{HEADS_PREFIX}{name}"
    symref = run_git(repo, "symbolic-ref", "--quiet", ref, timeout=_budget())
    if symref.returncode == 0:
        return f"{ref} is now a symbolic ref to {symref.stdout.strip()}"
    if symref.returncode != 1:
        return f"could not tell whether {ref} is a symbolic ref: {symref.stderr.strip()}"
    held = checked_out_refusal(repo, name)
    if held is not None:
        return held
    result = run_git(repo, "update-ref", "--no-deref", "-d", ref, proven_oid, timeout=_budget())
    if result.returncode != 0:
        return _refusal(name, result.stderr.strip() or "no detail")
    _remove_branch_config(repo, name)
    return None


def delete_proven_ref(
    repo: Path, ref: str, proven_oid: str, *, symbolic: bool = False
) -> str | None:
    """Delete one proven ref that is not a local branch, only while it is as proven.

    A plain ref goes by ``update-ref --no-deref -d <ref> <proven_oid>``: git refuses it
    under the ref's lock when the ref has moved, and ``--no-deref`` never follows a ref
    made symbolic since the proof to the ref it names. A ref proven ``symbolic`` goes by
    ``symbolic-ref --delete``, which refuses one replaced by a plain ref since. A branch
    (``refs/heads/``) is :func:`delete_local_branch`'s, and anything that is not a full
    ``refs/<kind>/<name>`` is refused (GitHub #1035).

    Returns None when the ref went, else the reason nothing was deleted.
    """
    if ref.startswith(HEADS_PREFIX):
        return f"{ref} is a branch: only delete_local_branch removes a branch"
    if not ref.startswith("refs/") or ref.count("/") < 2 or ref.endswith("/"):
        return f"{ref} is not a full ref name, so nothing was deleted"
    args = (
        ("symbolic-ref", "--delete", ref)
        if symbolic
        else ("update-ref", "--no-deref", "-d", ref, proven_oid)
    )
    result = run_git(repo, *args, timeout=_budget())
    if result.returncode != 0:
        return _refusal(ref, result.stderr.strip() or f"git {args[0]} failed")
    return None


def push_leased_deletes(
    repo: Path, remote: str, tips: Mapping[str, str]
) -> tuple[list[str], list[str]]:
    """Delete each remote branch under a lease on its proven tip: ``(deleted, refusals)``.

    The lease makes git reject a ref whose remote tip moved after the proof, so a
    commit pushed meanwhile is never lost. Results are read per ref from
    ``--porcelain``: ``-`` is a deleted ref, anything else is git's refusal.
    """
    leases = [f"--force-with-lease={HEADS_PREFIX}{name}:{tip}" for name, tip in tips.items()]
    deletes = [f":{HEADS_PREFIX}{name}" for name in tips]
    result = run_git(
        repo,
        "push",
        "--porcelain",
        *leases,
        remote,
        *deletes,
        timeout=scaled_timeout(Timeout.GIT_FETCH_SESSION, Timeout.GIT_FETCH_SESSION_MAX),
        env=remote_git_env(),
    )
    outcomes: dict[str, str] = {}
    for line in result.stdout.splitlines():
        flag, _, rest = line.partition("\t")
        spec, _, summary = rest.partition("\t")
        name = spec.removeprefix(":").removeprefix(HEADS_PREFIX)
        if name in tips:
            outcomes[name] = "-" if flag == "-" else summary or flag
    gone = [name for name in tips if outcomes.get(name) == "-"]
    detail = result.stderr.strip() or f"git push exited {result.returncode}"
    unauthenticated = any(marker in result.stderr.lower() for marker in _AUTH_MARKERS)
    refused: list[str] = [
        (
            PushRefusal(f"{remote}/{name}: {AUTH_FAILED_TEXT}", PushFailureKind.AUTHENTICATION)
            if unauthenticated and name not in outcomes
            else PushRefusal(
                f"{remote}/{name}: {_GIT_REFUSED_TEXT}: {outcomes.get(name) or detail}",
                PushFailureKind.REFUSED,
            )
        )
        for name in tips
        if name not in gone
    ]
    return gone, refused
