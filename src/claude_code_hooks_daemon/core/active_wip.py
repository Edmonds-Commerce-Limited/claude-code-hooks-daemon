"""The active-wip ledger: branches held open on purpose, shared across clones.

A branch in the ledger is KEPT on every cleanup route, whatever proof a delete
brings. Active wip is limited by ``branches.wip.cap``, but it is allowed.

The ledger is NAME-keyed and SHARED, because a per-clone record cannot protect a
branch that is live on another machine. It is one JSON blob in the ref
``refs/hooks-daemon/active-wip``: a commit whose tree holds a single file. Like
the keep notes (:mod:`branch_keep`) it is pushed to the remote and fetched back
into a tracking ref (``refs/hooks-daemon-remote/<remote>/active-wip``).

Every write is fetch, apply, commit, compare-and-swap the local ref, then push
with ``--force-with-lease=<ref>:<oid>`` (a lease on the remote value just
fetched; never a bare force). A lost race, local or remote, refetches and
re-applies the change on the newer ledger, so no entry from another seat is
lost. A failed push is reported with the command that retries it; the local
entry stands.

Reads fetch first. When the fetch fails or times out the last local copy is
read and the result is marked ``stale`` and ``ledger_unavailable``: a delete
decision then fails CLOSED (:func:`ledger_refusal` refuses every branch), since
any branch might be ledgered on a ledger that cannot be seen.

The ref is pushed to the hosting service, so seat labels and reasons are as
public as the repository. Keep both short and neutral.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BRANCH_DEFAULT_AUTO
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_delete_decision import (
    LiveRemote,
    live_read_run,
    read_live_remote,
)
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env

logger = logging.getLogger(__name__)

ACTIVE_WIP_REF: Final[str] = "refs/hooks-daemon/active-wip"
_TRACKING_ROOT: Final[str] = "refs/hooks-daemon-remote"
_FILE: Final[str] = "active-wip.json"
_ISO: Final[str] = "%Y-%m-%dT%H:%M:%SZ"
_ATTEMPTS: Final[int] = 5
_ZERO: Final[str] = "0" * 40
#: ``git show-ref --exists`` is unknown to git before 2.43; git then exits 129 (usage).
_OLD_GIT_EXIT: Final[int] = 129
#: A reason is short neutral text: the ref is pushed to the hosting service.
MAX_REASON_LENGTH: Final[int] = 120
MAX_SEAT_LENGTH: Final[int] = 60
PUBLIC_NOTICE: Final[str] = (
    "Note: the active-wip ledger is pushed to the remote, so the seat and reason are "
    "as public as the repository. Keep them short and neutral."
)
_COMMIT_IDENTITY: Final[tuple[str, ...]] = (
    "-c",
    "user.name=hooks-daemon",
    "-c",
    "user.email=hooks-daemon@localhost",
)


class ActiveWipError(Exception):
    """The ledger could not be read or the change could not be written."""


class ActiveWipNotLedgered(ActiveWipError):
    """The branch is not in the ledger, so there is nothing to clear."""


@dataclass(frozen=True)
class Entry:
    """One ledgered branch: who holds it open, why, and since when (UTC ISO)."""

    branch: str
    seat: str
    reason: str
    set_at: str
    #: The branch's tip when the entry was added; None for an entry written without one,
    #: which clear-on-merge never releases (it cannot tell progress from a fresh branch).
    tip: str | None = None


@dataclass(frozen=True)
class LedgerReading:
    """The ledger as read, and whether it can be trusted.

    ``stale`` means the fetch failed, so the entries are the last local copy.
    ``ledger_unavailable`` means a delete decision must not rely on the
    entries: it fails closed and treats any branch as possibly ledgered.
    """

    entries: tuple[Entry, ...]
    stale: bool = False
    ledger_unavailable: bool = False
    error: str | None = None
    #: The ledger could not be read at all (not even a local copy), so ``entries`` is
    #: empty by default rather than by fact.
    unreadable: bool = False


@dataclass(frozen=True)
class WriteResult:
    """Whether the push landed; on failure why, and the command that retries it."""

    pushed: bool
    push_error: str | None
    retry_command: str | None


@dataclass(frozen=True)
class _Base:
    """The ledger a change is applied on: the refs it was read from and its entries."""

    local: str | None
    remote: str | None
    parent: str | None
    entries: dict[str, Entry]


def tracking_ref(remote: str) -> str:
    """The local ref that mirrors ``remote``'s ledger."""
    return f"{_TRACKING_ROOT}/{remote}/active-wip"


def _default_remote(repo: Path) -> str:
    """``branches.remote`` of the project configuration."""
    from claude_code_hooks_daemon.config.models import Config

    return Config.load_or_default(Config.project_config_path(repo)).branches.remote


def _resolve_remote(repo: Path, remote: str | None) -> str:
    return remote if remote is not None else _default_remote(repo)


def _has_remote(repo: Path, remote: str) -> bool:
    """Whether ``remote`` is configured; False only when the repository has NO remote.

    A lookup that fails (a timeout, git unable to run) or a ``remote`` that is not
    among the configured ones (a wrong ``branches.remote``) is an error, not an
    absence: trusting the local copy then would fail open.

    Raises:
        ActiveWipError: The lookup failed, or ``remote`` is not one of the remotes.
    """
    found = run_git(repo, "remote", "get-url", remote, timeout=Timeout.GIT_CONTEXT)
    if found.returncode == 0:
        return True
    listed = run_git(repo, "remote", timeout=Timeout.GIT_CONTEXT)
    if listed.returncode != 0:
        raise ActiveWipError(f"cannot look up remote {remote!r}: {listed.stderr.strip()}")
    names = listed.stdout.split()
    if not names:
        return False
    raise ActiveWipError(
        f"remote {remote!r} is not configured (remotes: {', '.join(names)}); "
        "check branches.remote"
    )


def _remote_budget() -> float:
    """The load-scaled time one fetch or push of the ledger ref may take."""
    return scaled_timeout(Timeout.GIT_FETCH_SESSION, Timeout.GIT_FETCH_SESSION_MAX)


def _fetch(repo: Path, remote: str) -> str | None:
    """Refresh the tracking ref; the error text on failure (or timeout), else None."""
    result = run_git(
        repo,
        "fetch",
        remote,
        f"+refs/hooks-daemon/*:{_TRACKING_ROOT}/{remote}/*",
        timeout=_remote_budget(),
        env=remote_git_env(),
    )
    if result.returncode != 0:
        return result.stderr.strip() or "git fetch failed"
    return None


def _ref_file_present(repo: Path, ref: str) -> bool:
    """Whether ``ref`` is a loose ref file or a line of ``packed-refs`` (no git ref logic).

    Raises:
        ActiveWipError: The git directory cannot be found or ``packed-refs`` is unreadable.
    """
    found = run_git(repo, "rev-parse", "--git-common-dir", timeout=Timeout.GIT_CONTEXT)
    if found.returncode != 0:
        raise ActiveWipError(f"cannot find the git directory: {found.stderr.strip()}")
    common = repo / found.stdout.strip()
    loose = common / ref
    if loose.exists() or loose.is_symlink():
        return True
    packed = common / "packed-refs"
    if not packed.exists():
        return False
    try:
        lines = packed.read_text(errors="replace").splitlines()
    except OSError as exc:
        raise ActiveWipError(f"cannot read packed-refs: {exc}") from exc
    return any(line.split(" ", 1)[-1] == ref for line in lines if not line.startswith(("#", "^")))


def _ref_present(repo: Path, ref: str) -> bool:
    """Whether the ref NAME exists, whatever it holds; only a definite absence is False.

    ``git show-ref --exists`` (git 2.43+): 0 present, 2 absent, anything else an
    error. Where git rejects the flag (129) the ref files decide. Either way a
    ref file that is there counts as present, so a garbage ref or a symref to a
    missing target is "present" and then fails to resolve, never "absent".

    Raises:
        ActiveWipError: Git answered with an error.
    """
    result = run_git(repo, "show-ref", "--exists", ref, timeout=Timeout.GIT_CONTEXT)
    if result.returncode == 0:
        return True
    if result.returncode not in (2, _OLD_GIT_EXIT):
        raise ActiveWipError(f"cannot tell whether {ref} exists: {result.stderr.strip()}")
    return _ref_file_present(repo, ref)


def _resolve(repo: Path, ref: str) -> str | None:
    """The commit ``ref`` names; None only when the ref does not exist at all.

    Existence is decided by :func:`_ref_present`, from the ref name alone. A ref that
    is present but does not resolve (garbage, a symref to a missing target) or names
    a missing object, a tree or a blob is an error, never "missing": reading it as
    empty would let a delete through (fail open).
    """
    if not _ref_present(repo, ref):
        return None
    named = run_git(repo, "rev-parse", "--verify", "--quiet", ref, timeout=Timeout.GIT_CONTEXT)
    if named.returncode != 0:
        raise ActiveWipError(f"{ref} is present but does not resolve to an object")
    oid = named.stdout.strip()
    kind = run_git(repo, "cat-file", "-t", oid, timeout=Timeout.GIT_CONTEXT)
    if kind.returncode != 0:
        raise ActiveWipError(f"{ref} names {oid[:12]}, which this clone does not hold")
    if kind.stdout.strip() != "commit":
        raise ActiveWipError(f"{ref} exists but is a {kind.stdout.strip()}, not a ledger commit")
    return oid


def _is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    result = run_git(
        repo, "merge-base", "--is-ancestor", ancestor, descendant, timeout=Timeout.GIT_CONTEXT
    )
    if result.returncode not in (0, 1):
        raise ActiveWipError(f"cannot compare ledger commits: {result.stderr.strip()}")
    return result.returncode == 0


def _entry_from(raw: object) -> Entry:
    if not isinstance(raw, dict):
        raise ActiveWipError("an active-wip entry is not an object")
    values = []
    for key in ("branch", "seat", "reason", "set_at"):
        value = raw.get(key)
        if not isinstance(value, str) or not value:
            raise ActiveWipError(f"an active-wip entry has no usable {key!r}")
        values.append(value)
    tip = raw.get("tip")
    if tip is not None and (not isinstance(tip, str) or not tip):
        raise ActiveWipError("an active-wip entry has an unusable 'tip'")
    return Entry(values[0], values[1], values[2], values[3], tip)


def _load(repo: Path, commit: str) -> dict[str, Entry]:
    """The entries stored in ``commit``; ActiveWipError when the blob is malformed."""
    shown = run_git(repo, "cat-file", "blob", f"{commit}:{_FILE}", timeout=Timeout.GIT_CONTEXT)
    if shown.returncode != 0:
        raise ActiveWipError(f"the ledger commit holds no {_FILE}: {shown.stderr.strip()}")
    try:
        document = json.loads(shown.stdout)
    except json.JSONDecodeError as exc:
        raise ActiveWipError(f"the ledger is not valid JSON: {exc}") from exc
    rows = document.get("entries") if isinstance(document, dict) else None
    if not isinstance(rows, list):
        raise ActiveWipError("the ledger has no entries list")
    entries = [_entry_from(row) for row in rows]
    return {entry.branch: entry for entry in entries}


def _union(left: dict[str, Entry], right: dict[str, Entry]) -> dict[str, Entry]:
    """Both ledgers' entries; for one branch the newer ``set_at`` wins."""
    merged = dict(left)
    for branch, entry in right.items():
        held = merged.get(branch)
        if held is None or entry.set_at >= held.set_at:
            merged[branch] = entry
    return merged


def _merge_base(repo: Path, left: str, right: str) -> str | None:
    """The newest common ancestor of two ledger commits; None when they share none."""
    result = run_git(repo, "merge-base", left, right, timeout=Timeout.GIT_CONTEXT)
    if result.returncode == 1:
        return None
    if result.returncode != 0:
        raise ActiveWipError(f"cannot compare ledger commits: {result.stderr.strip()}")
    return result.stdout.strip() or None


def _without_cleared(
    merged: dict[str, Entry],
    common: dict[str, Entry],
    left: dict[str, Entry],
    right: dict[str, Entry],
) -> dict[str, Entry]:
    """``merged`` less every entry one side cleared and the other left as it was.

    A clear wins over a union with an untouched copy of the same entry; an entry the
    other side changed or re-added since the common ledger is a newer write and stays.
    """
    kept = dict(merged)
    for name, base_entry in common.items():
        gone_left, gone_right = name not in left, name not in right
        if (gone_left and right.get(name) in (None, base_entry)) or (
            gone_right and left.get(name) in (None, base_entry)
        ):
            kept.pop(name, None)
    return kept


def _read_base(repo: Path, remote: str) -> _Base:
    """The ledger from the local ref and the tracking ref, merged.

    The newer of two ledgers where one descends from the other; a union where
    they diverged (an unpushed local entry beside a remote that moved).
    """
    local = _resolve(repo, ACTIVE_WIP_REF)
    remote_oid = _resolve(repo, tracking_ref(remote))
    if local is None and remote_oid is None:
        return _Base(None, None, None, {})
    if remote_oid is None or local == remote_oid:
        assert local is not None
        return _Base(local, remote_oid, local, _load(repo, local))
    if local is None:
        return _Base(None, remote_oid, remote_oid, _load(repo, remote_oid))
    if _is_ancestor(repo, local, remote_oid):
        return _Base(local, remote_oid, remote_oid, _load(repo, remote_oid))
    if _is_ancestor(repo, remote_oid, local):
        return _Base(local, remote_oid, local, _load(repo, local))
    left, right = _load(repo, local), _load(repo, remote_oid)
    merged = _union(left, right)
    common = _merge_base(repo, local, remote_oid)
    if common is not None:
        merged = _without_cleared(merged, _load(repo, common), left, right)
    return _Base(local, remote_oid, remote_oid, merged)


def read_active_wip(repo: Path, *, remote: str | None = None, fetch: bool = True) -> LedgerReading:
    """The ledger, fetched first; marked stale and unavailable when it cannot be.

    A repository without ``remote`` has no shared ledger to miss: its local copy
    is the whole truth. Otherwise a failed or timed-out fetch leaves the last
    local copy, ``stale`` and ``ledger_unavailable``, so a delete fails closed.
    """
    name = _resolve_remote(repo, remote)
    error: str | None = None
    try:
        if fetch and _has_remote(repo, name):
            error = _fetch(repo, name)
        base = _read_base(repo, name)
    except ActiveWipError as exc:
        return LedgerReading(
            (), stale=True, ledger_unavailable=True, error=str(exc), unreadable=True
        )
    entries = tuple(sorted(base.entries.values(), key=lambda entry: entry.branch))
    return LedgerReading(
        entries, stale=error is not None, ledger_unavailable=error is not None, error=error
    )


def active_wip_entries(repo: Path, *, remote: str | None = None) -> list[Entry]:
    """Every ledgered entry (see :func:`read_active_wip` for the stale marking)."""
    return list(read_active_wip(repo, remote=remote).entries)


def active_wip_entry(repo: Path, branch: str, *, remote: str | None = None) -> Entry | None:
    """The entry of ``branch`` (``refs/heads/`` forms too), or None when not ledgered."""
    reading = read_active_wip(repo, remote=remote)
    name = _short_name(branch, _resolve_remote(repo, remote))
    for entry in reading.entries:
        if entry.branch == name:
            return entry
    return None


def _single_line(text: str, what: str, limit: int) -> str:
    stripped = text.strip()
    if not stripped or "\n" in stripped or "\r" in stripped:
        raise ActiveWipError(f"a single-line, non-empty {what} is required")
    if len(stripped) > limit:
        raise ActiveWipError(f"the {what} is limited to {limit} characters, got {len(stripped)}")
    return stripped


def _short_name(branch: str, remote: str) -> str:
    """``branch`` without a ``refs/heads/`` or ``refs/remotes/<remote>/`` prefix."""
    stripped = branch.strip()
    for prefix in ("refs/heads/", f"refs/remotes/{remote}/"):
        if stripped.startswith(prefix):
            return stripped[len(prefix) :]
    return stripped


def _branch_name(repo: Path, branch: str, remote: str, *, validate: bool) -> str:
    """The short branch name an entry is keyed by.

    ``validate`` (a write that creates an entry) also asks git whether it is a
    legal branch name; a lookup only normalises, so an odd name just finds nothing.
    """
    name = _short_name(branch, remote)
    if not name or any(char.isspace() for char in name):
        raise ActiveWipError(f"a ledger entry needs one branch name, got {branch!r}")
    if validate:
        checked = run_git(repo, "check-ref-format", "--branch", name, timeout=Timeout.GIT_CONTEXT)
        if checked.returncode != 0 or checked.stdout.strip() != name:
            raise ActiveWipError(f"{branch!r} is not a valid branch name")
    return name


def _commit(repo: Path, entries: dict[str, Entry], parent: str | None, message: str) -> str:
    """A commit whose tree is one file holding ``entries``; the commit is not yet a ref."""
    rows: list[dict[str, str]] = []
    for _, e in sorted(entries.items()):
        row = {"branch": e.branch, "seat": e.seat, "reason": e.reason, "set_at": e.set_at}
        if e.tip is not None:
            row["tip"] = e.tip
        rows.append(row)
    body = json.dumps({"version": 1, "entries": rows}, indent=2) + "\n"
    blob = run_git(
        repo, "hash-object", "-w", "--stdin", stdin_text=body, timeout=Timeout.GIT_CONTEXT
    )
    if blob.returncode != 0:
        raise ActiveWipError(f"could not store the ledger: {blob.stderr.strip()}")
    tree = run_git(
        repo,
        "mktree",
        stdin_text=f"100644 blob {blob.stdout.strip()}\t{_FILE}\n",
        timeout=Timeout.GIT_CONTEXT,
    )
    if tree.returncode != 0:
        raise ActiveWipError(f"could not build the ledger tree: {tree.stderr.strip()}")
    parents = ["-p", parent] if parent else []
    made = run_git(
        repo,
        *_COMMIT_IDENTITY,
        "commit-tree",
        tree.stdout.strip(),
        *parents,
        "-m",
        message,
        timeout=Timeout.GIT_CONTEXT,
    )
    if made.returncode != 0:
        raise ActiveWipError(f"could not commit the ledger: {made.stderr.strip()}")
    return made.stdout.strip()


def _cas(repo: Path, new: str, old: str | None) -> bool:
    """Move the local ref ``old`` to ``new`` only if it still holds ``old``."""
    result = run_git(
        repo,
        "update-ref",
        ACTIVE_WIP_REF,
        new,
        old if old is not None else _ZERO,
        timeout=Timeout.GIT_CONTEXT,
    )
    return result.returncode == 0


def _push(repo: Path, remote: str, new: str, lease: str | None) -> tuple[bool, bool, str]:
    """Push ``new`` with a lease on the remote's value; (landed, rejected, error text).

    ``lease`` is the remote oid the ledger was built on, None when the remote
    holds none. A lost lease is a rejection (retry), not a failure.
    """
    result = run_git(
        repo,
        "push",
        f"--force-with-lease={ACTIVE_WIP_REF}:{lease or ''}",
        remote,
        f"{new}:{ACTIVE_WIP_REF}",
        timeout=_remote_budget(),
        env=remote_git_env(),
    )
    if result.returncode == 0:
        return True, False, ""
    error = result.stderr.strip() or "git push failed"
    rejected = "stale info" in error or "[rejected]" in error or "[remote rejected]" in error
    return False, rejected, error


def _retry_command(remote: str) -> str:
    return f"git push {remote} {ACTIVE_WIP_REF}:{ACTIVE_WIP_REF}"


def _record_tracking(repo: Path, remote: str, new: str) -> None:
    run_git(repo, "update-ref", tracking_ref(remote), new, timeout=Timeout.GIT_CONTEXT)


def _write(
    repo: Path,
    remote: str,
    apply: Callable[[dict[str, Entry]], None],
    message: str,
) -> WriteResult:
    """Fetch, apply ``apply`` to the ledger, commit, CAS the ref and push with a lease.

    Retries on a lost local CAS or a lost push lease, re-applying on the newer
    ledger. ``apply`` raises to refuse (nothing is written then).

    Raises:
        ActiveWipError: The ledger could not be read, or the local ref could not be
            updated in any attempt, so nothing was recorded.
    """
    has_remote = _has_remote(repo, remote)
    last_error = "the ledger changed under every attempt"
    recorded = False
    for _ in range(_ATTEMPTS):
        fetch_error = _fetch(repo, remote) if has_remote else None
        base = _read_base(repo, remote)
        entries = dict(base.entries)
        apply(entries)
        new = _commit(repo, entries, base.parent, message)
        if not _cas(repo, new, base.local):
            continue
        recorded = True
        if not has_remote:
            return WriteResult(
                False,
                f"no remote {remote!r} is configured; the ledger is recorded in this clone only",
                None,
            )
        if fetch_error is not None:
            return WriteResult(False, f"fetch failed: {fetch_error}", _retry_command(remote))
        landed, rejected, error = _push(repo, remote, new, base.remote)
        if landed:
            _record_tracking(repo, remote, new)
            return WriteResult(True, None, None)
        if not rejected:
            return WriteResult(False, error, _retry_command(remote))
        last_error = error
    if not recorded:
        raise ActiveWipError(
            f"the change was not recorded: the local ledger ref could not be updated "
            f"in {_ATTEMPTS} attempts"
        )
    return WriteResult(False, last_error, _retry_command(remote))


def add_active_wip(
    repo: Path,
    branch: str,
    seat: str,
    reason: str,
    *,
    remote: str | None = None,
    now: float | None = None,
) -> WriteResult:
    """Ledger ``branch`` as active wip; idempotent, and it updates the reason.

    Raises:
        ActiveWipError: The branch, seat or reason is unusable (nothing written),
            or the ledger cannot be read or written.
    """
    remote_name = _resolve_remote(repo, remote)
    name = _branch_name(repo, branch, remote_name, validate=True)
    entry = Entry(
        name,
        _single_line(seat, "seat", MAX_SEAT_LENGTH),
        _single_line(reason, "reason", MAX_REASON_LENGTH),
        time.strftime(_ISO, time.gmtime(time.time() if now is None else now)),
        _commit_of(repo, f"refs/heads/{name}"),
    )

    def apply(entries: dict[str, Entry]) -> None:
        entries[name] = entry

    return _write(repo, remote_name, apply, f"active-wip: add {name}")


def clear_active_wip(
    repo: Path,
    branch: str,
    by: str,
    *,
    remote: str | None = None,
    expected_tip: str | None = None,
) -> WriteResult:
    """Remove ``branch`` from the ledger; ``by`` is recorded in the commit message.

    With ``expected_tip`` the entry is removed only while it still records that tip, so
    an entry re-added after the caller read it is left alone.

    Raises:
        ActiveWipNotLedgered: ``branch`` is not in the ledger (or, with ``expected_tip``,
            its entry changed since it was read).
        ActiveWipError: The ledger cannot be read or written.
    """
    remote_name = _resolve_remote(repo, remote)
    name = _branch_name(repo, branch, remote_name, validate=False)
    who = _single_line(by, "name of who clears it", MAX_SEAT_LENGTH)

    def apply(entries: dict[str, Entry]) -> None:
        if name not in entries:
            raise ActiveWipNotLedgered(f"{name} is not in the active-wip ledger")
        if expected_tip is not None and entries[name].tip != expected_tip:
            raise ActiveWipNotLedgered(f"{name} changed in the active-wip ledger since it was read")
        del entries[name]

    return _write(repo, remote_name, apply, f"active-wip: clear {name} (by {who})")


@dataclass(frozen=True)
class LedgerClearReport:
    """What :func:`clear_ledger_on_merge` cleared, and the problems it reports."""

    cleared: tuple[str, ...] = ()
    problems: tuple[str, ...] = ()


def _commit_of(repo: Path, ref: str) -> str | None:
    """The commit ``ref`` names, or None when it names none."""
    found = run_git(
        repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", timeout=Timeout.GIT_CONTEXT
    )
    return found.stdout.strip() if found.returncode == 0 and found.stdout.strip() else None


def _tips_of(repo: Path, remote: str, name: str) -> list[str]:
    """The tips of ``name`` as a local branch and as a remote-tracking copy (those present)."""
    refs = (f"refs/heads/{name}", f"refs/remotes/{remote}/{name}")
    return [tip for tip in (_commit_of(repo, ref) for ref in refs) if tip is not None]


def _merged_by_merge(repo: Path, tip: str, default_ref: str) -> bool:
    """True when ``tip`` is in ``default_ref`` through a merge, not by being on its mainline.

    Fast-forward merges are banned, so a real merge reaches a branch tip through the
    merge commit's second parent. A tip on the default's first-parent chain is a branch
    that was fast-forwarded to, synced with, or reset onto the default: it holds no work.
    """
    if not _is_ancestor(repo, tip, default_ref):
        return False
    mainline = run_git(repo, "rev-list", "--first-parent", default_ref, timeout=Timeout.GIT_CONTEXT)
    if mainline.returncode != 0:
        raise ActiveWipError(f"cannot list the default's mainline: {mainline.stderr.strip()}")
    return tip not in set(mainline.stdout.split())


def _ancestry_proof(
    repo: Path, remote: str, default_ref: str, *, live: bool = False
) -> Callable[[str], bool]:
    """A proof that every tip of a branch was merged into ``default_ref`` (and one exists).

    With ``live`` the branch's tip on the remote is read from the remote itself, not
    from this clone's tracking ref; a remote that cannot be read proves nothing.
    """
    use_live = live and _has_remote(repo, remote)

    def merged(name: str) -> bool:
        if use_live:
            live = read_live_remote(repo, remote)
            if live is None:
                return False
            remote_tip = live.heads.get(name)
            tips = [tip for tip in (_commit_of(repo, f"refs/heads/{name}"), remote_tip) if tip]
        else:
            tips = _tips_of(repo, remote, name)
        if not tips:
            return False
        try:
            return all(
                _commit_of(repo, tip) is not None and _merged_by_merge(repo, tip, default_ref)
                for tip in tips
            )
        except ActiveWipError:
            return False

    return merged


class _LiveDefault:
    """Whether a ledgered branch made progress since it was added and the default holds it.

    The default's tip is read LIVE from the remote (never a local tracking ref, which may
    be stale); a repository with no remote uses its local default. A failed read, an
    entry with no recorded tip, a branch still at its recorded tip, or a tip this clone
    cannot compare all mean "no": the entry stays.
    """

    def __init__(self, repo: Path, remote: str, default_ref: str | None) -> None:
        self._repo = repo
        self._remote = remote
        self._default_ref = default_ref
        self._read = False
        self._tip: str | None = None

    def _default_tip(self) -> str | None:
        if not self._read:
            if _has_remote(self._repo, self._remote):
                self._tip = _live_default_ref(self._repo, self._remote)
            else:
                self._tip = _commit_of(self._repo, self._default_ref) if self._default_ref else None
            self._read = True
        return self._tip

    def holds_progress(self, name: str, recorded: str | None) -> bool:
        """True only when ``name`` moved off ``recorded`` and its tip is in the default."""
        if recorded is None:
            return False
        current = _commit_of(self._repo, f"refs/heads/{name}")
        default_tip = self._default_tip()
        if current is None or current == recorded or default_tip is None:
            return False
        try:
            return _merged_by_merge(self._repo, current, default_tip)
        except ActiveWipError:
            return False


def stale_ledger_reasons(
    repo: Path,
    names: Sequence[str],
    *,
    remote: str | None = None,
    default_ref: str | None = None,
) -> dict[str, str]:
    """Why each of ``names`` no longer needs its entry: the branch is absent, or merged.

    Read-only, and judged on the LIVE remote (one shared read per run), never on this
    clone's tracking refs. A branch with no local branch, no tracking copy and none on the
    live remote is reported absent: a report only, since another clone may still hold it,
    and the entry keeps counting until someone runs ``active-wip clear``. One whose every
    tip (local and live remote) is merged into ``default_ref`` (default: the live default
    branch's tip) is merged. When the remote cannot be read, nothing is judged merged and
    an entry with no local or tracking branch is listed as absent-here with the remote
    unread; when the default is unknown nothing is judged merged. A name that is none of
    these is absent from the result.
    """
    remote_name = _resolve_remote(repo, remote)
    reasons: dict[str, str] = {}
    with live_read_run():
        has_remote = _has_remote(repo, remote_name)
        live = read_live_remote(repo, remote_name) if has_remote else None
        if has_remote and live is None:
            # Nothing is judged merged without the live read, but an entry whose branch is
            # absent here is still listed, with the reason it cannot be called gone.
            return {
                name: _ABSENT_UNREAD_REASON
                for name in names
                if not _tips_of(repo, remote_name, name)
            }
        default_tip = _stale_default_tip(repo, live, default_ref)
        for name in names:
            tips = _tips_of(repo, remote_name, name)
            live_tip = live.heads.get(name) if live is not None else None
            if not tips and live_tip is None:
                reasons[name] = _ABSENT_REASON
                continue
            held = [tip for tip in (_commit_of(repo, f"refs/heads/{name}"), live_tip) if tip]
            if default_tip is not None and _all_merged(repo, held, default_tip):
                reasons[name] = "the branch is merged into the default"
    return reasons


_ABSENT_REASON: Final[str] = (
    "the branch is absent here and on the remote (another clone may still hold it)"
)
_ABSENT_UNREAD_REASON: Final[str] = (
    "absent here; the remote could not be read, so whether another clone holds it is unknown"
)


def _stale_default_tip(repo: Path, live: LiveRemote | None, default_ref: str | None) -> str | None:
    """The commit a stale-entry check measures merges against, or None when it is unknown."""
    if default_ref:
        return _commit_of(repo, default_ref)
    if live is None or live.default is None:
        return None
    return live.heads.get(live.default)


def _all_merged(repo: Path, tips: Sequence[str], default_tip: str) -> bool:
    """True when there are tips and each is held locally and merged by a merge into the default."""
    try:
        return bool(tips) and all(
            _commit_of(repo, tip) is not None and _merged_by_merge(repo, tip, default_tip)
            for tip in tips
        )
    except ActiveWipError:
        return False


def clear_ledger_on_merge(
    repo: Path,
    names: Sequence[str],
    *,
    remote: str | None = None,
    default_ref: str | None = None,
    is_merged: Callable[[str], bool] | None = None,
) -> LedgerClearReport:
    """Clear the ledger entry of each of ``names`` that is proven merged into the default.

    A merged branch is no longer held open, so its entry must not keep charging
    ``branches.wip.cap``. Only the entries of ``names`` are looked at, so a caller
    decides whose entries it may release. The proof is ``is_merged`` (the caller's
    own, such as the shared delete decision's); with none it is ancestry only (no squash
    or cherry-pick proof): every tip of the branch, the remote one read live, is
    contained in ``default_ref`` (default: the live remote HEAD's branch tip, never the
    tracking ref) through a merge, not by lying on its mainline, and the branch moved
    after it was added, and the live default holds it. A fast-forwarded or synced branch
    is kept. A name that is not ledgered or not proven is left alone. A remote whose
    default cannot be read clears nothing. A failure to read or write the ledger is
    returned in ``problems`` and never raised, and the other names are still judged.
    """
    with live_read_run():
        return _clear_ledger_on_merge(repo, names, remote, default_ref, is_merged)


def _live_default_ref(repo: Path, remote: str) -> str | None:
    """The tip of the branch ``remote``'s HEAD names right now; None when it cannot be read."""
    live = read_live_remote(repo, remote)
    if live is None or live.default is None:
        return None
    return live.heads.get(live.default)


def _clear_ledger_on_merge(
    repo: Path,
    names: Sequence[str],
    remote: str | None,
    default_ref: str | None,
    is_merged: Callable[[str], bool] | None,
) -> LedgerClearReport:
    """:func:`clear_ledger_on_merge` inside one shared live read."""
    if not names:
        return LedgerClearReport()
    remote_name = _resolve_remote(repo, remote)
    proof = is_merged
    if proof is None:
        ref: str | None
        if default_ref is not None or not _has_remote(repo, remote_name):
            ref = default_ref or f"refs/remotes/{remote_name}/HEAD"
        else:
            ref = _live_default_ref(repo, remote_name)
        if ref is None or _commit_of(repo, ref) is None:
            return LedgerClearReport(
                problems=(
                    f"the default branch ({ref or 'the live remote HEAD'}) is unknown, so no "
                    "ledger entry is cleared",
                )
            )
        proof = _ancestry_proof(repo, remote_name, ref, live=True)
    reading = read_active_wip(repo, remote=remote_name, fetch=False)
    if reading.ledger_unavailable:
        return LedgerClearReport(
            problems=(f"the active-wip ledger is unavailable ({reading.error}); no entry cleared",)
        )
    tips = {entry.branch: entry.tip for entry in reading.entries}
    landing = _LiveDefault(repo, remote_name, default_ref)
    cleared: list[str] = []
    problems: list[str] = []
    for name in dict.fromkeys(names):
        try:
            if not proof(name) or not landing.holds_progress(name, tips.get(name)):
                continue
            written = clear_active_wip(
                repo, name, "merge-clear", remote=remote_name, expected_tip=tips.get(name)
            )
        except ActiveWipNotLedgered as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"{name} has no ledger entry, so there is nothing to clear for it",
                level=logging.DEBUG,
            )
            continue
        except ActiveWipError as exc:
            logger.warning("active-wip: the entry of merged %s was not cleared: %s", name, exc)
            problems.append(f"{name}: its ledger entry was not cleared: {exc}")
            continue
        cleared.append(name)
        if not written.pushed and written.retry_command is not None:
            problems.append(
                f"{name}: the clearing of its ledger entry was not pushed: "
                f"{written.push_error}; retry with `{written.retry_command}`"
            )
    return LedgerClearReport(cleared=tuple(cleared), problems=tuple(problems))


def _is_orphaned(repo: Path, name: str, heads: Mapping[str, str], default_tip: str | None) -> bool:
    """Whether the entry of ``name`` is stale, judged against the live remote.

    Only a live remote tip the live default holds through a merge proves it. A branch gone
    here and on the remote is NOT stale: another clone may hold it unpushed. A merge test
    that cannot run proves nothing, so the entry is kept (logged, never cleared on a guess).
    """
    live_tip = heads.get(name)
    if live_tip is None or default_tip is None or _commit_of(repo, live_tip) is None:
        return False
    try:
        return _merged_by_merge(repo, live_tip, default_tip)
    except ActiveWipError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"whether the live tip of {name} is merged could not be tested, so its entry stays",
        )
        return False


def clear_orphaned_ledger_entries(
    repo: Path, *, remote: str | None = None, default: str | None = None
) -> LedgerClearReport:
    """Clear every ledger entry whose live remote tip the live default holds.

    Stale entries charge ``branches.wip.cap``, so they clear themselves. An entry is
    stale only when its branch's live remote tip is in the live ``default`` through a
    real merge. ``default`` is the configured ``branches.default``; ``auto`` (or none)
    means the branch the remote's ``HEAD`` names right now. A branch gone here and on the
    remote is never cleared (another clone may hold it unpushed): it stays and keeps
    counting until ``active-wip clear``. A remote that cannot be read clears nothing; a
    failure to read or write the ledger is returned in ``problems``.
    """
    remote_name = _resolve_remote(repo, remote)
    if not _has_remote(repo, remote_name):
        return LedgerClearReport()
    reading = read_active_wip(repo, remote=remote_name, fetch=False)
    if reading.ledger_unavailable or not reading.entries:
        return LedgerClearReport()
    with live_read_run():
        live = read_live_remote(repo, remote_name)
    if live is None:
        return LedgerClearReport()
    resolved = live.default if default in (None, BRANCH_DEFAULT_AUTO) else default
    default_tip = live.heads.get(resolved) if resolved else None
    heads = live.heads
    cleared: list[str] = []
    problems: list[str] = []
    for entry in reading.entries:
        if not _is_orphaned(repo, entry.branch, heads, default_tip):
            continue
        try:
            written = clear_active_wip(
                repo, entry.branch, "orphan-clear", remote=remote_name, expected_tip=entry.tip
            )
        except ActiveWipNotLedgered as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"{entry.branch} has no ledger entry any more, so there is nothing to clear",
                level=logging.DEBUG,
            )
            continue
        except ActiveWipError as exc:
            problems.append(f"{entry.branch}: its stale ledger entry was not cleared: {exc}")
            continue
        cleared.append(entry.branch)
        if not written.pushed and written.retry_command is not None:
            problems.append(
                f"{entry.branch}: the clearing of its ledger entry was not pushed: "
                f"{written.push_error}; retry with `{written.retry_command}`"
            )
    return LedgerClearReport(cleared=tuple(cleared), problems=tuple(problems))


def ledger_refuser(repo: Path, *, remote: str | None = None) -> Callable[[str], str | None]:
    """A ``branch -> reason or None`` check over ONE read of the ledger.

    A batch of branches asks the same ledger, so it is read (and fetched) once, on
    the first question, and every later question answers from that reading.
    """
    readings: list[LedgerReading] = []

    def refusal(branch: str) -> str | None:
        if not readings:
            readings.append(read_active_wip(repo, remote=remote))
        reading = readings[0]
        if reading.ledger_unavailable:
            return (
                f"the active-wip ledger is unavailable ({reading.error}), so {branch} cannot "
                "be shown to be free of it and is kept; restore access to the remote and retry"
            )
        name = _short_name(branch, _resolve_remote(repo, remote))
        for entry in reading.entries:
            if entry.branch == name:
                return (
                    f"{name} is active wip (seat {entry.seat}, since {entry.set_at}: "
                    f"{entry.reason}) and is kept on every cleanup route; release it with "
                    f"`hooks-daemon active-wip clear {name}`"
                )
        return None

    return refusal


def ledger_refusal(repo: Path, branch: str, *, remote: str | None = None) -> str | None:
    """Why ``branch`` must be kept, or None when no cleanup route is held off by the ledger.

    The one check every cleanup route (automatic or typed, by any proof) calls. It
    refuses when ``branch`` is ledgered, and, failing closed, when the ledger
    cannot be read: any branch might be ledgered on a ledger that cannot be seen.
    """
    return ledger_refuser(repo, remote=remote)(branch)
