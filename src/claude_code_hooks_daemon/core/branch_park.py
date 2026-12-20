"""Park a branch: an empty trailer commit at its tip (Plan 00558 Task 4.3, DESIGN section 5).

``git commit-tree`` writes a commit with the tip's own tree plus the
``Parked-Reason``/``Parked-By`` trailers (``Unparked`` to clear), and
``git update-ref <ref> <new> <old>`` moves the branch only if its tip has not
moved meanwhile. No checkout is needed. When ``commit.gpgsign`` is true the commit
is signed (``commit-tree`` ignores that key itself); a failed signing aborts the
park before any ref moves. A branch already published on its push remote
(``branch.<name>.pushRemote``, ``remote.pushDefault``, then the configured remote)
is then pushed with a plain fast-forward ``git push``; a branch never published
there, or whose push remote is not configured, is never pushed. A failed push
leaves the local park standing and is reported with the command to retry.

The park record in git config is the park itself, written before any push. The
trailer commit and the push are optional: ``commit=False`` records the park with
the tip untouched (and so never pushes), ``push=False`` commits but does not push.
A park with no commit is local to this clone: no other checkout can see it.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.branch_guard import REASONS_ARGUMENT
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.cli_command import daemon_cli_command_for_docs
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_config_write import (
    GitConfigLockError,
    run_git_config_write,
)
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, GitResult, read_blobs, run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env

logger = logging.getLogger(__name__)

_SECONDS_PER_DAY = 86400
#: The remote whose HEAD names the default branch when a caller does not say.
_DEFAULT_REMOTE = "origin"
_HEADS = "refs/heads/"
_REMOTES = "refs/remotes/"
#: The namespaces whose refs keep a commit reachable when a branch is parked (#1012).
_REAL_REF_PREFIXES = (_HEADS, _REMOTES, "refs/tags/")

#: ``branch-park`` exit status for a park that stands locally but was not pushed.
EXIT_PARKED_NOT_PUSHED = 3

#: ``git config`` exit status for "no such key".
_CONFIG_KEY_ABSENT = 1

_GPGSIGN_KEY = "commit.gpgsign"
_SIGN_FLAG = "-S"
_SIGNING_HINT = (
    "commit.gpgsign is true here, so the park commit must be signed: check user.signingkey, "
    "gpg.format and gpg.program, or unset commit.gpgsign for this repository"
)

_SHA_KEY = "hooksDaemonParked"
_REASON_KEY = "hooksDaemonParkedReason"
_AT_KEY = "hooksDaemonParkedAt"
_BY_KEY = "hooksDaemonParkedBy"
_RECORD_KEYS = (_SHA_KEY, _REASON_KEY, _AT_KEY, _BY_KEY)
#: A parked-at epoch: an optional sign, then at most 18 ASCII digits, which
#: ``int()`` always reads (it refuses a string past 4300 digits).
_INTEGER = re.compile(r"[+-]?[0-9]{1,18}")


class BranchParkError(Exception):
    """The park could not be written; nothing changed."""


class BranchParkSameReason(BranchParkError):
    """The tip already carries this exact ``Parked-Reason``; a re-park needs a new one."""


class BranchParkExpired(BranchParkError):
    """The park clock of this work ran out; it can no longer be re-parked (Plan 00637 D9)."""


#: The two ways out of an expired park, said the same by every guard that names it.
EXPIRED_PARK_ROUTES = (
    "resume and complete it, or request its removal with "
    f"`branch-reject request <branch> {REASONS_ARGUMENT}` "
    "(an adversarial review decides whether it holds value)"
)

#: The park history of one piece of work is a ``[hooksdaemon "park-<first tip>"]`` section of
#: git config, so it depends on neither a branch name nor the branch existing: copying a
#: branch, deleting the original and parking the copy is the same work with the same clock.
_HISTORY_SECTION = "hooksdaemon"
_HISTORY_PREFIX = "park-"
_FIRST_AT = "firstat"
_PAUSED = "paused"
_BLOCKED_AT = "blockedat"
_NAMES = "names"
_COMMITS = "commits"
_HISTORY_LEAVES = (_FIRST_AT, _PAUSED, _BLOCKED_AT, _NAMES, _COMMITS)
#: The most unique commits a history remembers (the newest ones).
_MAX_HISTORY_COMMITS = 200
_SHA = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")


@dataclass(frozen=True)
class ParkHistory:
    """The park clock of one piece of work: first park, paused time, and who has carried it.

    Outlives an unpark and a branch delete (only a merge ends it): parking, resuming and
    parking again is one piece of work with one clock. ``first_tip`` is the tip the work
    stood at when it was first parked, ``names`` every branch name it was parked under and
    ``commits`` its unique commits then. ``paused_seconds`` is the time blocked work
    (Plan 00637 D10) did not run the clock, and ``blocked_at`` the start of a block that
    still stands.
    """

    first_parked_at: int
    first_tip: str
    paused_seconds: int = 0
    names: tuple[str, ...] = ()
    commits: tuple[str, ...] = ()
    blocked_at: int | None = None


@dataclass(frozen=True)
class ParkResult:
    """The new tip and whether the fast-forward push landed."""

    sha: str
    pushed: bool
    push_error: str | None
    retry_command: str | None
    #: No push was attempted by choice (no commit, or push off): the park is this clone's alone.
    local_only: bool = False
    #: Why nothing was pushed, when the park chose not to (never published, no push remote).
    note: str | None = None
    #: The branch that holds a finished branch's work, when an unpark found it finished.
    finished_by: str | None = None


@dataclass(frozen=True)
class ParkRecord:
    """The local park record of a branch: the park commit, why, when and by whom."""

    sha: str
    reason: str
    parked_at: int
    parked_by: str
    #: When the work was first parked (:class:`ParkHistory`); None reads as ``parked_at``.
    first_parked_at: int | None = None
    #: Seconds a block (Plan 00637 D10) paused the park clock.
    paused_seconds: int = 0
    #: Start of a block that still stands: the clock is frozen there.
    blocked_at: int | None = None


def _record_key(name: str, key: str) -> str:
    return f"branch.{name}.{key}"


def write_park_record(repo: Path, name: str, record: ParkRecord) -> None:
    """Write the park record into git config, before any push is attempted."""
    values = {
        _SHA_KEY: record.sha,
        _REASON_KEY: record.reason,
        _AT_KEY: str(record.parked_at),
        _BY_KEY: record.parked_by,
    }
    # Git offers no multi-key write in one invocation, so each key waits out the
    # shared config lock on its own (N621).
    for key, value in values.items():
        _config_write(repo, _record_key(name, key), value)


def read_park_record(repo: Path, name: str) -> ParkRecord | None:
    """The park record of ``name``; None when it has none (or an incomplete one)."""
    return read_park_records(repo).get(name)


def read_park_records(repo: Path, remote: str = _DEFAULT_REMOTE) -> dict[str, ParkRecord]:
    """Every complete, readable park record in ``repo``, by branch name.

    Costs one git process to read the config fields, plus a few more per record that has
    park history (one to relate each history to the branch tip).

    A branch with an incomplete record, or one whose ``ParkedAt`` is not an integer,
    is left out: an unreadable record is not a park, so every guard judges that
    branch as unparked, which is never laxer than the record it could not read.

    A record carries the clock of a history only when the work at the branch's tip (the
    park commit, when the branch is gone) is that history's work (`_history_relates`):
    a reused branch name inherits nothing.
    """
    branch_fields, section_fields = _read_config_fields(repo)
    histories = _histories_from_sections(section_fields)
    records: dict[str, ParkRecord] = {}
    for name, found in branch_fields.items():
        record = _record_from_fields(name, found)
        if record is None:
            continue
        history = _related_history(repo, histories.values(), name, record, remote)
        if history is not None:
            record = replace(
                record,
                first_parked_at=history.first_parked_at,
                paused_seconds=history.paused_seconds,
                blocked_at=history.blocked_at,
            )
        records[name] = record
    return records


def read_park_histories(repo: Path) -> dict[str, ParkHistory]:
    """Every readable park history in ``repo``, by the work's first tip."""
    return _histories_from_sections(_read_config_fields(repo)[1])


def park_history_for(repo: Path, name: str) -> ParkHistory | None:
    """The park history of the work ``name`` was parked as, or None when it never was."""
    return _history_carrying(read_park_histories(repo).values(), name)


def _related_history(
    repo: Path, histories: Iterable[ParkHistory], name: str, record: ParkRecord, remote: str
) -> ParkHistory | None:
    """The oldest history that carried ``name`` and whose work ``name``'s tip still holds."""
    carried = [history for history in histories if name in history.names]
    if not carried:
        return None
    verified = run_git(repo, "rev-parse", "--verify", "--quiet", f"{_HEADS}{name}^{{commit}}")
    tip = verified.stdout.strip() if verified.returncode == 0 else record.sha
    commits = _unique_commits(repo, tip, remote)
    default = default_ref_of(repo, remote)
    related = [h for h in carried if _history_relates(repo, h, tip, commits, default)]
    return min(related, key=lambda history: history.first_parked_at, default=None)


def _history_carrying(histories: Iterable[ParkHistory], name: str) -> ParkHistory | None:
    """The oldest history that ``name`` was parked under."""
    carried = [history for history in histories if name in history.names]
    return min(carried, key=lambda history: history.first_parked_at, default=None)


_SECTION_KEY = re.compile(
    rf"{_HISTORY_SECTION}\.{_HISTORY_PREFIX}(?P<tip>[0-9a-f]+)\.(?P<leaf>[a-z]+)"
)


def _read_config_fields(
    repo: Path,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, str]]]:
    """The park record leaves by branch and the history leaves by first tip, in ONE git process."""
    leaves = "|".join(key.lower() for key in _RECORD_KEYS)
    history_leaves = "|".join(_HISTORY_LEAVES)
    pattern = (
        rf"^(branch\..+\.({leaves})|{_HISTORY_SECTION}\.{_HISTORY_PREFIX}[0-9a-f]+"
        rf"\.({history_leaves}))$"
    )
    result = run_git(repo, "config", "-z", "--get-regexp", pattern)
    if result.returncode == _CONFIG_KEY_ABSENT:
        return {}, {}
    if result.returncode != 0:
        raise BranchParkError(f"git config --get-regexp failed: {result.stderr.strip()}")
    branches: dict[str, dict[str, str]] = {}
    sections: dict[str, dict[str, str]] = {}
    for entry in result.stdout.split("\0"):
        key, _sep, value = entry.partition("\n")
        if key.startswith("branch."):
            name, _dot, leaf = key[len("branch.") :].rpartition(".")
            branches.setdefault(name, {})[leaf] = value
        elif (matched := _SECTION_KEY.fullmatch(key)) is not None:
            sections.setdefault(matched["tip"], {})[matched["leaf"]] = value
    return branches, sections


def _histories_from_sections(sections: dict[str, dict[str, str]]) -> dict[str, ParkHistory]:
    """The histories the lower-cased config leaves in ``sections`` hold, by first tip.

    An incomplete history, or one with a non-integer time, is logged and ignored: the
    clock then runs from the record's own park time.
    """
    histories: dict[str, ParkHistory] = {}
    for tip, found in sections.items():
        at, paused = found.get(_FIRST_AT, "").strip(), found.get(_PAUSED, "0").strip()
        blocked = found.get(_BLOCKED_AT, "").strip()
        if _INTEGER.fullmatch(at) is None or _INTEGER.fullmatch(paused) is None:
            logger.warning("park history of %s has a non-integer time; ignored", tip)
            continue
        if blocked and _INTEGER.fullmatch(blocked) is None:
            logger.warning("park history of %s has a non-integer block time; ignored", tip)
            continue
        histories[tip] = ParkHistory(
            int(at),
            tip,
            int(paused),
            tuple(found.get(_NAMES, "").split()),
            tuple(found.get(_COMMITS, "").split()),
            int(blocked) if blocked else None,
        )
    return histories


def _record_from_fields(name: str, found: dict[str, str]) -> ParkRecord | None:
    """The record held by the lower-cased config leaves in ``found``, or None."""
    leaves = [key.lower() for key in _RECORD_KEYS]
    if any(leaf not in found for leaf in leaves):
        return None
    sha, reason, at, by = (found[leaf] for leaf in leaves)
    if _INTEGER.fullmatch(at.strip()) is None:
        logger.warning("park record of %s has a non-integer %s; ignored", name, _AT_KEY)
        return None
    return ParkRecord(sha.strip(), reason.strip(), int(at.strip()), by.strip())


def _history_key(first_tip: str, leaf: str) -> str:
    return f"{_HISTORY_SECTION}.{_HISTORY_PREFIX}{first_tip}.{leaf}"


def write_park_history(repo: Path, history: ParkHistory) -> None:
    """Write one work's park history into git config (the section is named by its first tip)."""
    values = {
        _FIRST_AT: str(history.first_parked_at),
        _PAUSED: str(history.paused_seconds),
        _NAMES: " ".join(history.names),
        _COMMITS: " ".join(history.commits),
    }
    for leaf, value in values.items():
        _config_write(repo, _history_key(history.first_tip, leaf), value)
    if history.blocked_at is None:
        if park_history_blocked(repo, history.first_tip):
            _config_write(repo, "--unset-all", _history_key(history.first_tip, _BLOCKED_AT))
    else:
        _config_write(repo, _history_key(history.first_tip, _BLOCKED_AT), str(history.blocked_at))


def park_history_blocked(repo: Path, first_tip: str) -> bool:
    """Whether the history of ``first_tip`` carries a block start in git config."""
    result = run_git(repo, "config", "--get", _history_key(first_tip, _BLOCKED_AT))
    return result.returncode == 0


def clear_park_history(repo: Path, name: str) -> None:
    """Remove the park history of the work ``name`` carried: it merged, so the work is done."""
    history = park_history_for(repo, name)
    if history is not None:
        _remove_history(repo, history)


def _remove_history(repo: Path, history: ParkHistory) -> None:
    """Unset every config leaf of ``history``."""
    for leaf in _HISTORY_LEAVES:
        key = _history_key(history.first_tip, leaf)
        if run_git(repo, "config", "--get", key).returncode == 0:
            _config_write(repo, "--unset-all", key)


def begin_park_block(repo: Path, name: str, *, now: float) -> None:
    """Freeze the park clock of the work ``name`` carried: a block starts (Plan 00637 D10)."""
    history = park_history_for(repo, name)
    if history is not None and history.blocked_at is None:
        write_park_history(repo, replace(history, blocked_at=int(now)))


def end_park_block(repo: Path, name: str, *, now: float) -> None:
    """Resume the park clock where it left off: the blocked time joins ``paused_seconds``."""
    history = park_history_for(repo, name)
    if history is not None and history.blocked_at is not None:
        paused = history.paused_seconds + max(0, int(now) - history.blocked_at)
        write_park_history(repo, replace(history, paused_seconds=paused, blocked_at=None))


def park_age_days(record: ParkRecord, *, now: float) -> float:
    """Days the park clock has run: from the FIRST park of the work, minus paused time.

    A block that still stands (Plan 00637 D10) freezes the clock at its start. A block whose
    blocker has resolved is still "standing" here until ``announce_ended_blocks`` (the
    SessionStart sweep and ``branch-sweep``) or ``branch-block --clear`` ends it: the moment
    an issue, PR or plan resolved is not recorded, so no honest pause end can be computed
    before then. The pause therefore runs to the sweep, which errs toward the owner of the
    work, and the sweep adds the full blocked time to ``paused_seconds``.
    """
    start = record.parked_at if record.first_parked_at is None else record.first_parked_at
    end = now if record.blocked_at is None else min(now, record.blocked_at)
    return max(0.0, end - start - record.paused_seconds) / _SECONDS_PER_DAY


def park_expired(record: ParkRecord, max_age_days: int, *, now: float) -> bool:
    """Whether the work's total parked time is past ``max_age_days`` (Plan 00637 D9)."""
    return park_age_days(record, now=now) > max_age_days


def clear_park_record(repo: Path, name: str) -> ParkRecord | None:
    """Remove the park record of ``name`` and return it, or None when it had none."""
    record = read_park_record(repo, name)
    if record is None:
        return None
    for key in _RECORD_KEYS:
        _config_write(repo, "--unset-all", _record_key(name, key))
    return record


def _recorded_park_names(repo: Path) -> list[str]:
    """Every branch that carries a park record (git lower-cases the key's last segment)."""
    result = run_git(repo, "config", "--get-regexp", rf"^branch\..+\.{_SHA_KEY.lower()}$")
    if result.returncode == _CONFIG_KEY_ABSENT:
        return []
    if result.returncode != 0:
        raise BranchParkError(f"git config --get-regexp failed: {result.stderr.strip()}")
    prefix, suffix = "branch.", f".{_SHA_KEY.lower()}"
    names: list[str] = []
    for line in result.stdout.splitlines():
        key = line.split(" ", 1)[0]
        names.append(key[len(prefix) : -len(suffix)])
    return names


def park_covers_tip(
    park: ParkRecord,
    tip: str,
    *,
    max_age_days: int,
    is_ancestor: Callable[[str, str], bool],
) -> bool:
    """Whether ``park`` still covers a branch whose tip is ``tip`` (Plan 00640).

    The one rule every park consumer applies (the stop guard, the inventory, the
    creation pools and :func:`announce_ended_parks`):

    - the tip IS the parked commit: the park covers it, however old the park is.
      An unmoved park is not ended by age; the parked pool reports it STALE once
      it passes ``max_age_days`` (``branch-sweep``, the creation guard), so it
      stays visible with its reason.
    - the parked commit is an ancestor of the tip (later commits landed on top of
      it): the park FOLLOWS the branch, for EVERY park (not only one whose push was
      refused), and only while the park is no older than ``max_age_days``.
    - anything else (rewritten or unrelated history, or a follow past
      ``max_age_days``): the park does not cover the tip.

    ``is_ancestor(park_sha, tip)`` is supplied by the caller so each keeps its own
    git budget; it must answer False when git cannot say, so a failure ends the
    park rather than extending it.
    """
    if park.sha == tip:
        return True
    if (time.time() - park.parked_at) / _SECONDS_PER_DAY > max_age_days:
        return False
    return is_ancestor(park.sha, tip)


def announce_ended_parks(
    repo: Path, *, max_age_days: int, remote: str = _DEFAULT_REMOTE
) -> list[str]:
    """Report each park that has ended, then remove its record, so it is said once.

    A park ends when the branch is gone, its tip does not build on the park
    commit (rewritten or unrelated history), or later commits sit on top of it and
    the park outlived ``max_age_days`` (:func:`park_covers_tip`); later commits
    inside ``max_age_days`` do not end it, and a branch still AT the parked commit
    is not ended by age. A merge clears its record itself and says so (``cleanup_after_merge``).
    The line is the one the merge path prints: ``Park cleared: <name> (<reason>)``.
    Nothing is reported for a park that still stands.
    """

    def is_ancestor(ancestor: str, descendant: str) -> bool:
        probe = run_git(repo, "merge-base", "--is-ancestor", ancestor, descendant)
        return probe.returncode == 0

    lines: list[str] = []
    # A history is cleared only once the default holds all of its work: a branch that is gone
    # but not merged leaves its work parked, and the same work parked under another name
    # keeps the clock.
    for name in _recorded_park_names(repo):
        record = read_park_record(repo, name)
        if record is None:
            continue
        tip = run_git(repo, "rev-parse", "--verify", "--quiet", f"{_HEADS}{name}^{{commit}}")
        if tip.returncode == 0 and park_covers_tip(
            record, tip.stdout.strip(), max_age_days=max_age_days, is_ancestor=is_ancestor
        ):
            continue
        clear_park_record(repo, name)
        lines.append(f"Park cleared: {name} ({record.reason})")
    _clear_merged_histories(repo, remote)
    return lines


def _clear_merged_histories(repo: Path, remote: str) -> None:
    """Remove every park history whose work the default branch already contains."""
    default = default_ref_of(repo, remote)
    if default is None:
        return
    for history in read_park_histories(repo).values():
        if _history_merged(repo, history, default):
            _remove_history(repo, history)


def _config_write(repo: Path, *args: str) -> None:
    """``git config <args>`` waiting out ``config.lock``; a failure is a park error."""
    try:
        result = run_git_config_write(repo, *args)
    except GitConfigLockError as exc:
        raise BranchParkError(str(exc)) from exc
    if result.returncode != 0:
        raise BranchParkError(f"git config failed: {result.stderr.strip()}")


def _git_out(repo: Path, *args: str) -> str:
    result = run_git(repo, *args)
    if result.returncode != 0:
        raise BranchParkError(f"git {args[0]} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def _message(reason: str | None, user: str, *, clear: bool) -> str:
    if clear:
        return f"{_UNPARK_SUBJECT}\n\n{_UNPARKED_BY}{user}\n"
    return f"{_PARK_SUBJECT}{reason}\n\nParked-Reason: {reason}\n{_PARKED_BY}{user}\n"


_PARK_SUBJECT = "Park branch: "
_UNPARK_SUBJECT = "Unpark branch"
_PARKED_BY = "Parked-By: "
_UNPARKED_BY = "Unparked: "


# --- the park-commit classifier (Plan 00617) ------------------------------------------

_WALK_UNIT = "\x1f"
_WALK_FIELDS = 4
_BOUNDARY_MARK = "-"
_WALK_FORMAT = "--format=%m%x1f%H%x1f%T%x1f%P"


@dataclass(frozen=True)
class _RangeShape:
    """``target..tip`` read structurally: each commit with its parents, and the empty ones."""

    in_range: tuple[tuple[str, tuple[str, ...]], ...]
    empties: tuple[str, ...]


#: The commit-graph is a cache git fills a commit's tree and parents from when it
#: reaches that commit through a parent, so a forged graph (the repository's or an
#: alternate store's) can make a content commit read as empty or drop it from the
#: range (Plan 00622 R2-1). The walk turns it off; ``GIT_TEST_COMMIT_GRAPH`` would
#: override the config, so it is pinned off too. The stored objects decide anyway.
_NO_COMMIT_GRAPH: tuple[str, ...] = ("-c", "core.commitGraph=false")
_NO_COMMIT_GRAPH_ENV: dict[str, str] = {"GIT_TEST_COMMIT_GRAPH": "0"}
_HEADER_END = b"\n\n"
_TREE_HEADER = b"tree "
_PARENT_HEADER = b"parent "


def _stored_header(body: bytes) -> tuple[str, tuple[str, ...]] | None:
    """The ``tree`` and ``parent`` headers of a raw commit object; None if it has no tree.

    Only the header block is read (up to the first blank line), so a message line that
    starts with ``parent`` is never taken for one, and a continuation line (a signature)
    starts with a space and matches neither.
    """
    header = body.split(_HEADER_END, 1)[0]
    tree: str | None = None
    parents: list[str] = []
    for line in header.split(b"\n"):
        if line.startswith(_TREE_HEADER) and tree is None:
            tree = line[len(_TREE_HEADER) :].decode("ascii", "replace")
        elif line.startswith(_PARENT_HEADER):
            parents.append(line[len(_PARENT_HEADER) :].decode("ascii", "replace"))
    return None if tree is None else (tree, tuple(parents))


def _stored_objects_agree(
    repo: Path,
    trees: dict[str, str],
    candidates: list[tuple[str, tuple[str, ...]]],
    timeout: float,
) -> bool:
    """Whether the STORED commits back every tree the walk reported and each empty candidate.

    One ``cat-file --batch`` read of the raw commit objects, which no commit-graph,
    replace ref or graft can change. Every walked commit's stored tree must be the
    walk's; each empty candidate's stored parents must be exactly the walk's one
    parent, so a forged parent cannot hide a commit beneath it. A commit that is not
    a candidate already counts as content, so its parents are not compared: a shallow
    clone's cut commit reads as parentless while its stored header names a parent.
    A failed read or a missing object is a no.
    """
    stored = read_blobs(repo, list(trees), timeout=timeout)
    if stored is None:
        return False
    headers: dict[str, tuple[str, tuple[str, ...]]] = {}
    for sha in trees:
        body = stored.get(sha)
        parsed = None if body is None else _stored_header(body)
        if parsed is None or parsed[0] != trees[sha]:
            return False
        headers[sha] = parsed
    return all(headers[sha][1] == parents for sha, parents in candidates)


def _walk_shape(repo: Path, target: str, tip: str, timeout: float) -> _RangeShape | None:
    """Shas, trees and parents of ``target..tip`` (no free text); None on any git failure.

    A commit is empty when it has exactly one parent and that parent's tree. A merge
    is never empty, even with its first parent's tree (``-s ours`` carries a whole
    side history), and a root commit has nothing to be empty against. Every tree and
    parent the walk reports is confirmed against the stored commit objects before any
    commit is called empty (:func:`_stored_objects_agree`).
    """
    log = run_git(
        repo,
        *_NO_COMMIT_GRAPH,
        "log",
        "--boundary",
        _WALK_FORMAT,
        f"{target}..{tip}",
        timeout=timeout,
        env=_NO_COMMIT_GRAPH_ENV,
    )
    if log.returncode != 0:
        return None
    trees: dict[str, str] = {}
    in_range: list[tuple[str, str, tuple[str, ...]]] = []
    for line in log.stdout.split("\n"):
        if not line:
            continue
        parts = line.split(_WALK_UNIT)
        if len(parts) != _WALK_FIELDS:
            return None
        mark, sha, tree, parents = parts
        trees[sha] = tree
        if mark != _BOUNDARY_MARK:
            in_range.append((sha, tree, tuple(parents.split())))
    candidates: list[tuple[str, tuple[str, ...]]] = [
        (sha, parents)
        for sha, tree, parents in in_range
        if len(parents) == 1 and parents[0] in trees and trees[parents[0]] == tree
    ]
    if trees and not _stored_objects_agree(repo, trees, candidates, timeout):
        return None
    empties = tuple(sha for sha, _parents in candidates)
    return _RangeShape(
        in_range=tuple((sha, parents) for sha, _tree, parents in in_range), empties=empties
    )


@dataclass(frozen=True)
class EmptyTop:
    """The run of empty-tree commits at the top of a branch, and what lies beneath it.

    ``dropped`` are the empty commits, newest first, from the tip down the first parent
    chain. ``effective_tip`` is the first commit below them (the tip itself when none).
    """

    effective_tip: str
    dropped: tuple[str, ...]


def tips_may_be_empty(
    repo: Path, tips: Sequence[str], timeout: float = Timeout.GIT_CONTEXT
) -> dict[str, bool | None]:
    """For each tip: whether its STORED commit has one parent and that parent's tree.

    The cheap gate before a range walk: a run of empties starts at the tip, so a tip
    that is a merge, a root or a content commit has none. Two batched raw object reads
    for all of ``tips`` (no commit-graph, replace ref or graft involved), not two per
    tip. A tip git cannot read, or whose parent it cannot read, maps to None.
    """
    unique = sorted(set(tips))
    stored = read_blobs(repo, unique, timeout=timeout)
    headers: dict[str, tuple[str, tuple[str, ...]] | None] = {}
    for tip in unique:
        body = None if stored is None else stored.get(tip)
        headers[tip] = None if body is None else _stored_header(body)
    parent_shas = sorted(
        {header[1][0] for header in headers.values() if header is not None and len(header[1]) == 1}
    )
    parents = read_blobs(repo, parent_shas, timeout=timeout) if parent_shas else {}
    answers: dict[str, bool | None] = {}
    for tip, header in headers.items():
        if header is None:
            answers[tip] = None
            continue
        tree, parent_list = header
        if len(parent_list) != 1:
            answers[tip] = False
            continue
        parent_body = None if parents is None else parents.get(parent_list[0])
        parent_header = None if parent_body is None else _stored_header(parent_body)
        answers[tip] = None if parent_header is None else parent_header[0] == tree
    return answers


def empty_top_run(
    repo: Path,
    tip: str,
    target: str,
    *,
    timeout: float = Timeout.GIT_CONTEXT,
    known_empty: bool = False,
) -> EmptyTop | None:
    """The empty-tree commits at the top of ``target..tip``; None when git cannot say.

    An empty commit has exactly one parent and that parent's tree, confirmed against the
    stored objects (:func:`_walk_shape`); a merge or a root commit never is. Only a
    run that starts AT the tip counts, so an empty commit beneath real work is left
    where it is. The message plays no part: a park marker is one empty commit among others.
    A tip that is not itself empty is answered without walking the range.

    ``known_empty`` says the caller already read the tip with :func:`tips_may_be_empty`
    and got True, so the gate is not read again.
    """
    if not known_empty:
        may_be_empty = tips_may_be_empty(repo, [tip], timeout)[tip]
        if may_be_empty is None:
            return None
        if not may_be_empty:
            return EmptyTop(effective_tip=tip, dropped=())
    shape = _walk_shape(repo, target, tip, timeout)
    if shape is None:
        return None
    return _top_run(shape, tip)


def _top_run(shape: _RangeShape, tip: str) -> EmptyTop:
    """The first-parent run of empty commits that starts at ``tip`` in ``shape``."""
    parents = dict(shape.in_range)
    empties = set(shape.empties)
    current = tip
    dropped: list[str] = []
    while current in empties:
        dropped.append(current)
        current = parents[current][0]
    return EmptyTop(effective_tip=current, dropped=tuple(dropped))


@dataclass(frozen=True)
class RangeWalk:
    """``target..tip`` as the branch tools count it: commits, merges and the empty top run."""

    commits: int
    merges: int
    top: EmptyTop


def walk_range(repo: Path, target: str, tip: str, *, timeout: float) -> RangeWalk | None:
    """Count ``target..tip`` and find its empty top run in one walk; None on any git failure."""
    shape = _walk_shape(repo, target, tip, timeout)
    if shape is None:
        return None
    return RangeWalk(
        commits=len(shape.in_range),
        merges=sum(1 for _sha, parents in shape.in_range if len(parents) > 1),
        top=_top_run(shape, tip),
    )


def _refuse_same_reason(repo: Path, tip: str, name: str, reason: str) -> None:
    """Raise when ``tip`` is already parked with exactly ``reason``.

    A re-park with the same reason would add an empty commit that renews the
    park's age without anyone saying why the work is still waiting.
    """
    current = run_git(
        repo,
        "log",
        "-1",
        "--format=%(trailers:key=Parked-Reason,valueonly,unfold)",
        tip,
    )
    if current.returncode == 0 and current.stdout.strip() == reason:
        raise BranchParkSameReason(
            f"{name} is already parked with this reason; a re-park needs a new reason "
            "(say why it is still waiting), or merge or delete the branch"
        )


def default_ref_of(repo: Path, remote: str) -> str | None:
    """The ref a branch's unique commits are counted from: the remote's HEAD, else a local main."""
    head = run_git(repo, "symbolic-ref", "--quiet", f"{_REMOTES}{remote}/HEAD")
    if head.returncode == 0 and head.stdout.strip():
        return head.stdout.strip()
    for candidate in ("main", "master"):
        found = run_git(repo, "rev-parse", "--verify", "--quiet", f"{_HEADS}{candidate}")
        if found.returncode == 0:
            return f"{_HEADS}{candidate}"
    return None


def _unique_commits(repo: Path, tip: str, remote: str) -> tuple[str, ...]:
    """The commits ``tip`` holds beyond the default branch (the newest ``_MAX_HISTORY_COMMITS``).

    A tip the default already holds has none: it is not work of its own, so it matches no
    history. When the default cannot be found or git cannot list them, the tip alone stands
    for the work.
    """
    default = default_ref_of(repo, remote)
    if default is None:
        return (tip,)
    listing = run_git(
        repo, "rev-list", f"--max-count={_MAX_HISTORY_COMMITS}", tip, "--not", default
    )
    if listing.returncode != 0:
        return (tip,)
    return tuple(listing.stdout.split())


def _history_of_same_work(
    repo: Path, tip: str, remote: str
) -> tuple[ParkHistory | None, tuple[str, ...]]:
    """The park history of the work at ``tip`` belongs to, and the tip's unique commits.

    A history relates to a branch only through work the default branch does not hold: a
    commit the tip has beyond the default that the history remembers, or a tip built on a
    first-parked tip the default does not contain. A name match alone relates nothing, and
    a history whose work already merged relates to no later branch. The histories are keyed
    by the work, not a branch name, so deleting or renaming the branch changes nothing. The
    oldest related history is the work's clock. None when the work was never parked.
    """
    commits = _unique_commits(repo, tip, remote)
    default = default_ref_of(repo, remote)
    related = [
        history
        for history in read_park_histories(repo).values()
        if _history_relates(repo, history, tip, commits, default)
    ]
    found = min(related, key=lambda history: history.first_parked_at, default=None)
    return found, commits


def _is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    """Whether ``ancestor`` is reachable from ``descendant``; False when git cannot say."""
    return run_git(repo, "merge-base", "--is-ancestor", ancestor, descendant).returncode == 0


def remote_holds_tip(repo: Path, name: str, remote: str) -> bool:
    """Whether ``<remote>/<name>`` already holds the local tip of ``name``.

    A clear pushes its unpark by default only then (#922 review): the park it undoes
    is already on the remote, so leaving the unpark local would leave the remote parked,
    while pushing any other clear would publish work the agent chose not to push.
    False when the remote-tracking ref is missing or git cannot say.
    """
    tracking = f"refs/remotes/{remote}/{name}"
    if run_git(repo, "rev-parse", "--verify", "--quiet", tracking).returncode != 0:
        return False
    return _is_ancestor(repo, f"refs/heads/{name}", tracking)


def _history_relates(
    repo: Path, history: ParkHistory, tip: str, commits: Iterable[str], default: str | None
) -> bool:
    """Whether the work at ``tip`` (its unmerged ``commits``) is the work ``history`` clocks.

    ``commits`` are beyond the default, so a shared one is unmerged work by construction. The
    first-parked tip counts only while the default does not contain it.
    """
    if set(commits) & set(history.commits):
        return True
    if default is not None and _is_ancestor(repo, history.first_tip, default):
        return False
    return _is_ancestor(repo, history.first_tip, tip)


def _unmerged(repo: Path, commits: Iterable[str], default: str | None) -> tuple[str, ...]:
    """The ``commits`` the default does not contain, in order (all of them when git cannot say)."""
    wanted = tuple(dict.fromkeys(commits))
    if default is None or not wanted:
        return wanted
    listing = run_git(repo, "rev-list", *wanted, "--not", default)
    if listing.returncode != 0:
        return wanted
    beyond = set(listing.stdout.split())
    return tuple(sha for sha in wanted if sha in beyond)


def _history_merged(repo: Path, history: ParkHistory, default: str) -> bool:
    """Whether the default holds the whole work of ``history`` (git unable to say is no)."""
    if not _is_ancestor(repo, history.first_tip, default):
        return False
    return not _unmerged(repo, history.commits, default)


def _total_elapsed_days(history: ParkHistory) -> float:
    """Days the work has been parked, the paused time left out, a block's freeze honoured."""
    end = time.time() if history.blocked_at is None else history.blocked_at
    return max(0.0, end - history.first_parked_at - history.paused_seconds) / _SECONDS_PER_DAY


def _refuse_expired(repo: Path, name: str, tip: str, max_age_days: int, remote: str) -> None:
    """Raise when the work at ``tip`` has been parked, in total, longer than ``max_age_days``."""
    history, _commits = _history_of_same_work(repo, tip, remote)
    if history is None:
        standing = read_park_record(repo, name)
        if standing is None or not _standing_is_this_work(repo, standing, tip, remote):
            return
        # A park written before histories were kept: its own time is the first park.
        history = ParkHistory(standing.parked_at, standing.sha)
    days = _total_elapsed_days(history)
    if days > max_age_days:
        raise BranchParkExpired(
            f"{name} has been parked for {days:.0f} days in total "
            f"(first parked {history.first_parked_at}), past branches.parked.max_age_days "
            f"{max_age_days}; it cannot be parked again. Either {EXPIRED_PARK_ROUTES}"
        )


def _standing_is_this_work(repo: Path, standing: ParkRecord, tip: str, remote: str) -> bool:
    """Whether the standing record parks work that ``tip`` carries and the default lacks."""
    default = default_ref_of(repo, remote)
    if default is not None and _is_ancestor(repo, standing.sha, default):
        return False
    return _is_ancestor(repo, standing.sha, tip)


def _note_park_history(repo: Path, name: str, old_tip: str, remote: str) -> None:
    """Record the first park of the work, or add this name and its commits to the clock."""
    found, commits = _history_of_same_work(repo, old_tip, remote)
    if found is None:
        standing = read_park_record(repo, name)
        own = standing is not None and _standing_is_this_work(repo, standing, old_tip, remote)
        started = standing.parked_at if standing is not None and own else int(time.time())
        found = ParkHistory(started, old_tip)
    names = found.names if name in found.names else (*found.names, name)
    kept = _unmerged(repo, (*found.commits, *commits), default_ref_of(repo, remote))
    merged = kept[-_MAX_HISTORY_COMMITS:]
    updated = replace(found, names=names, commits=merged)
    if updated != found or park_history_for(repo, name) is None:
        write_park_history(repo, updated)


def _write_park_commit(repo: Path, parent: str, reason: str, *, clear: bool) -> str:
    """A trailer commit on ``parent``'s own tree; returns its sha."""
    tree = _git_out(repo, "rev-parse", f"{parent}^{{tree}}")
    user = run_git(repo, "config", "user.name").stdout.strip() or "unknown"
    args = ["commit-tree", tree, "-p", parent, "-m", _message(reason, user, clear=clear)]
    if not _signing_requested(repo):
        return _git_out(repo, *args)
    result = run_git(repo, *args, _SIGN_FLAG)
    if result.returncode != 0:
        raise BranchParkError(
            f"signing the park commit failed, so nothing was changed: {result.stderr.strip()}. "
            f"{_SIGNING_HINT}"
        )
    return result.stdout.strip()


def _signing_requested(repo: Path) -> bool:
    """True when the repository asks for signed commits (``commit.gpgsign``).

    ``git commit-tree`` does not read that key itself, so the park asks for it.
    """
    result = run_git(repo, "config", "--type=bool", "--get", _GPGSIGN_KEY)
    if result.returncode == _CONFIG_KEY_ABSENT:
        return False
    if result.returncode != 0:
        raise BranchParkError(f"git config {_GPGSIGN_KEY} failed: {result.stderr.strip()}")
    return result.stdout.strip() == "true"


def resolve_push_target(repo: Path, name: str, remote: str) -> tuple[str | None, str | None]:
    """The remote a park of ``name`` may push to, or None and why not.

    Follows git's own push target (``branch.<name>.pushRemote``, then
    ``remote.pushDefault``, then ``remote``). Nothing is pushed to a remote that is
    not configured, nor to one the branch was never published to (no remote-tracking
    ref ``<remote>/<name>``): a park must not publish a branch.
    """
    target = ""
    for key in (f"branch.{name}.pushRemote", "remote.pushDefault"):
        found = run_git(repo, "config", "--get", key)
        if found.returncode == 0 and found.stdout.strip():
            target = found.stdout.strip()
            break
    target = target or remote
    if run_git(repo, "config", "--get", f"remote.{target}.url").returncode != 0:
        return None, f"not pushed: the push remote {target!r} is not a configured remote"
    tracking = run_git(repo, "rev-parse", "--verify", "--quiet", f"{_REMOTES}{target}/{name}")
    if tracking.returncode != 0:
        return None, (
            f"not pushed: {name} has no {target}/{name} remote-tracking ref, and parking "
            "does not publish a branch (fetch first if it was pushed from another clone)"
        )
    return target, None


def _run_push(repo: Path, remote: str, refspec: str) -> GitResult:
    """``git push <remote> <refspec>`` with a budget that covers a slow pre-push hook."""
    return run_git(
        repo,
        "push",
        remote,
        refspec,
        timeout=scaled_timeout(Timeout.GIT_PUSH_HOOK, Timeout.GIT_PUSH_HOOK_MAX),
        env=remote_git_env(),
    )


def _push_failure(pushed: GitResult) -> str:
    """Why a park push failed; a timeout names itself and the pre-push hook."""
    if pushed.returncode == GIT_TIMED_OUT:
        return (
            f"git push timed out (limit {Timeout.GIT_PUSH_HOOK:g}s before load scaling; a "
            "slow pre-push hook counts against it): the park commit is kept locally and "
            "may not have been pushed (a push killed after its hook can still land)"
        )
    return pushed.stderr.strip() or "git push failed"


def _keep_remote_park_locally(
    repo: Path, name: str, why: str, new: str, reason: str, clear: bool
) -> None:
    """Keep a remote-only park that is not on the remote: a local branch plus the record.

    ``why`` is the head of the error raised when the local branch cannot be made.
    """
    created = run_git(repo, "update-ref", f"{_HEADS}{name}", new, "")
    if created.returncode != 0:
        raise BranchParkError(
            f"{why} and the park could not be kept locally: {created.stderr.strip()}"
        )
    _record_park(repo, name, new, reason, clear=clear)


def _keep_refused_remote_park(
    repo: Path, name: str, remote: str, new: str, reason: str, clear: bool, stderr: str
) -> ParkResult:
    """Keep a remote-only park whose push failed: a local branch at ``new`` plus the record.

    The park then stands locally exactly as it does for a local branch, so the
    pool counts, the retry command and the exit status all agree with that path.
    """
    _keep_remote_park_locally(repo, name, f"push of {name} to {remote} failed", new, reason, clear)
    return ParkResult(new, False, stderr.strip() or "git push failed", f"git push {remote} {name}")


def _record_park(repo: Path, name: str, sha: str, reason: str, *, clear: bool) -> None:
    """Write the park record of a fresh park, or remove it on an unpark."""
    if clear:
        clear_park_record(repo, name)
        return
    user = run_git(repo, "config", "user.name").stdout.strip() or "unknown"
    write_park_record(repo, name, ParkRecord(sha, reason, int(time.time()), user))


def _restore_tip(
    repo: Path, ref: str, name: str, old: str, new: str, cause: BranchParkError
) -> BranchParkError:
    """Move ``ref`` back to ``old`` after its record could not be written; the error to raise.

    The park commit has already moved the branch; without a record the park does
    not stand, so the error's "nothing changed" has to be made true.
    """
    back = run_git(repo, "update-ref", ref, old, new)
    if back.returncode != 0:
        return BranchParkError(
            f"{name} was moved to the park commit {new} but its record could not be written "
            f"({cause}) and the branch could not be moved back: {back.stderr.strip()}"
        )
    return BranchParkError(f"{cause}; the branch was put back, nothing changed")


def _park_remote_only(
    repo: Path,
    name: str,
    remote: str,
    remote_ref: str,
    old: str,
    reason: str,
    *,
    clear: bool,
    max_age_days: int | None = None,
) -> ParkResult:
    """Park a branch only ``remote`` holds, with no local branch.

    The park commit is pushed as a plain fast-forward. On success no local branch
    exists and the remote-tracking ref follows the push so the inventory sees the
    park without a fetch. A failed push keeps the park in a local branch with its
    record (``_keep_refused_remote_park``).
    """
    if not clear:
        _check_clock(repo, name, old, max_age_days, remote)
        _refuse_same_reason(repo, old, name, reason)
    new = _write_park_commit(repo, old, reason, clear=clear)
    if not clear:
        _note_park_history(repo, name, old, remote)
    target, why_not = resolve_push_target(repo, name, remote)
    if target is None:
        _keep_remote_park_locally(
            repo, name, f"{name} was not pushed ({why_not})", new, reason, clear
        )
        return ParkResult(new, False, None, None, local_only=True, note=why_not)
    remote = target
    remote_ref = f"{_REMOTES}{remote}/{name}"
    pushed = _run_push(repo, remote, f"{new}:{_HEADS}{name}")
    if pushed.returncode != 0:
        return _keep_refused_remote_park(
            repo, name, remote, new, reason, clear, _push_failure(pushed)
        )
    # ``git push`` already advances the tracking ref when the remote has the default
    # fetch refspec; setting it to ``new`` is idempotent and covers a remote without one.
    moved = run_git(repo, "update-ref", remote_ref, new)
    if moved.returncode != 0:
        raise BranchParkError(
            f"{name} was parked on {remote} but {remote_ref} could not follow: "
            f"{moved.stderr.strip()}"
        )
    return ParkResult(new, True, None, None)


def _is_record_only_park(repo: Path, name: str, tip: str) -> bool:
    """True when ``tip`` is the recorded park of ``name`` and carries no park trailer."""
    record = read_park_record(repo, name)
    if record is None or record.sha != tip:
        return False
    trailers = run_git(
        repo, "log", "-1", "--format=%(trailers:key=Parked-Reason,valueonly,unfold)", tip
    )
    return trailers.returncode == 0 and not trailers.stdout.strip()


def _check_clock(repo: Path, name: str, tip: str, max_age_days: int | None, remote: str) -> None:
    """Refuse a park whose work has used up ``max_age_days``; a None limit checks nothing."""
    if max_age_days is not None:
        _refuse_expired(repo, name, tip, max_age_days, remote)


def _park_record_only(
    repo: Path, name: str, tip: str, reason: str, max_age_days: int | None, remote: str
) -> ParkResult:
    """Record the park of ``name`` at its unchanged ``tip``: no commit, no push."""
    _check_clock(repo, name, tip, max_age_days, remote)
    existing = read_park_record(repo, name)
    if existing is not None and existing.sha == tip and existing.reason == reason:
        raise BranchParkSameReason(
            f"{name} is already parked with this reason; a re-park needs a new reason "
            "(say why it is still waiting), or merge or delete the branch"
        )
    _refuse_same_reason(repo, tip, name, reason)
    _record_park(repo, name, tip, reason, clear=False)
    _note_park_history(repo, name, tip, remote)
    return ParkResult(tip, False, None, None, local_only=True)


_SUPERSEDED_CLAIM = re.compile(r"\bsuperseded\b", re.IGNORECASE)


def _require_superseding_proof(
    repo: Path,
    name: str,
    remote: str,
    tip: str,
    reason: str,
    superseded_by: str | None,
    branches: BranchesConfig | None = None,
) -> None:
    """Refuse a park whose reason claims supersession without a ref that contains it.

    The branch is superseded only when ``superseded_by`` names an existing ref, other
    than the branch itself, holding all of its work: every commit of
    ``superseded_by..tip`` is an empty-tree commit, which changes nothing
    (:func:`walk_range`, :func:`empty_top_run`). A ref in the branch's own history
    supersedes it only when, with ``branches`` given, everything else on the branch is
    on the default line or a clean merge onto it (:func:`_require_only_clean_merges`):
    a failed integration branch, holding merges of its topic and nothing of its own
    (GitHub #1012).
    """
    if _SUPERSEDED_CLAIM.search(reason) is None:
        return
    if not superseded_by:
        raise BranchParkError(
            "the reason claims the branch is superseded; name the superseding ref with "
            "--superseded-by <ref> so the claim can be proved, or give a different reason"
        )
    itself = {
        name,
        f"{remote}/{name}",
        f"{_HEADS}{name}",
        f"{_REMOTES}{remote}/{name}",
    }
    if superseded_by in itself:
        raise BranchParkError(
            f"--superseded-by {superseded_by} is the branch itself, which cannot supersede it"
        )
    found = run_git(repo, "rev-parse", "--verify", "--quiet", f"{superseded_by}^{{commit}}")
    if found.returncode != 0:
        raise BranchParkError(f"--superseded-by {superseded_by}: no such ref")
    superseding = found.stdout.strip()
    if run_git(repo, "merge-base", "--is-ancestor", superseding, tip).returncode == 0:
        own = (
            f"--superseded-by {superseded_by} is at or behind the branch tip, so it is the "
            "branch's own history"
        )
        if superseding == tip or branches is None:
            raise BranchParkError(f"{own} and cannot supersede it")
        # Only a ref keeps the commits below it reachable once the branch is parked:
        # a revision such as `ci~1` or a SHA would hide the branch's own work from the
        # listing with nothing else holding it (review of GitHub #1012).
        full = run_git(repo, "rev-parse", "--symbolic-full-name", superseded_by).stdout.strip()
        if not full.startswith(_REAL_REF_PREFIXES) or full in itself:
            raise BranchParkError(
                f"{own}, and it is not a branch or tag other than the branch itself, so "
                "nothing would hold the branch's own commits below it"
            )
        _require_only_clean_merges(repo, own, superseding, tip, branches)
        return
    walked = walk_range(repo, superseding, tip, timeout=Timeout.GIT_CONTEXT)
    if walked is None:
        raise BranchParkError(
            f"--superseded-by {superseded_by}: git could not prove containment; nothing changed"
        )
    if len(walked.top.dropped) != walked.commits:
        unique = walked.commits - len(walked.top.dropped)
        raise BranchParkError(
            f"the branch is not contained in {superseded_by}: it has {unique} commit(s) "
            f"{superseded_by} lacks, so it is not superseded"
        )


def _tree_of(repo: Path, commit: str) -> str | None:
    found = run_git(repo, "rev-parse", f"{commit}^{{tree}}", timeout=Timeout.GIT_CONTEXT)
    return found.stdout.strip() if found.returncode == 0 else None


def _require_only_clean_merges(
    repo: Path, own: str, superseding: str, tip: str, branches: BranchesConfig
) -> None:
    """Refuse unless every commit of ``tip`` beyond ``superseding`` and the line loses nothing.

    Each such commit must be a two-parent merge whose tree is exactly what
    ``git merge-tree`` makes of its parents (a conflict, or any hand edit, is work of
    its own), or a commit whose tree is its parent's (an earlier park trailer). Then
    everything on the branch is on the superseding ref or on the default line, and
    parking it loses nothing (GitHub #1012). Anything git cannot answer refuses.
    """
    from claude_code_hooks_daemon.utils.git_sync import resolve_default_branch

    default = resolve_default_branch(branches, repo)
    lines = [
        ref
        for ref in (f"{_REMOTES}{branches.remote}/{default}", f"{_HEADS}{default}")
        if default is not None
        and run_git(repo, "rev-parse", "--verify", "--quiet", ref).returncode == 0
    ]
    if not lines:
        raise BranchParkError(f"{own}, and the default line cannot be read to prove the rest")
    listing = run_git(
        repo,
        "rev-list",
        "--parents",
        tip,
        f"^{superseding}",
        *(f"^{line}" for line in lines),
        timeout=Timeout.GIT_CONTEXT,
    )
    if listing.returncode != 0:
        raise BranchParkError(f"{own}, and git could not list the rest; nothing changed")
    for row in listing.stdout.splitlines():
        sha, *parents = row.split()
        short = sha[:12]
        if len(parents) == 1:
            if _tree_of(repo, sha) is None or _tree_of(repo, sha) != _tree_of(repo, parents[0]):
                raise BranchParkError(
                    f"{own}, and {short} above it is not a merge onto "
                    f"{default}: the branch holds work of its own, so it is not superseded"
                )
            continue
        if len(parents) != 2:
            raise BranchParkError(f"{own}, and {short} is not a two-parent merge to prove")
        made = run_git(
            repo, "merge-tree", "--write-tree", parents[0], parents[1], timeout=Timeout.GIT_CONTEXT
        )
        tree = _tree_of(repo, sha)
        if made.returncode != 0 or tree is None or made.stdout.split()[:1] != [tree]:
            raise BranchParkError(
                f"{own}, and {short} is not a clean merge of its parents (its tree is not "
                "what git makes of them), so it may hold work of its own"
            )


def _finished_holder(
    repo: Path, name: str, local_tip: str | None, branches: BranchesConfig
) -> str | None:
    """The default or declared line whose live remote copy holds the branch; None when none does.

    The branch's remote copy must be the live remote tip and (when a local branch exists)
    the local tip, so the proof is about the commit a park would move. Anything that
    cannot be read, or a refused decision of any kind, reads as not finished: a pause
    loses nothing, so doubt never blocks a park.
    """
    from claude_code_hooks_daemon.core.branch_delete_decision import (
        Scope,
        decide_deletions,
        live_heads,
        never_a_candidate,
    )
    from claude_code_hooks_daemon.core.merged_worktree_disposal import (
        default_merged_commit_proof,
    )
    from claude_code_hooks_daemon.utils.git_repo import GIT_COMMAND_ERRORS
    from claude_code_hooks_daemon.utils.git_sync import resolve_default_branch

    default = resolve_default_branch(branches, repo)
    if default is None or never_a_candidate(name, branches, default) is not None:
        return None
    try:
        decision = decide_deletions(
            repo, branches, default, [name], scope=Scope.REMOTE, refusals=[]
        ).get(name)
        if (
            decision is not None
            and decision.allowed
            and decision.holder is not None
            and (local_tip is None or decision.tip == local_tip)
        ):
            return decision.holder
        if local_tip is None:
            return None
        # Only when the live remote has no copy of the branch (deleted after the merge, or
        # never pushed) is the local tip proved against the live default and declared
        # lines; a live copy may hold newer work, and doubt never blocks a park.
        live = live_heads(repo, branches.remote)
        if live is None or name in live:
            return None
        proof = default_merged_commit_proof(branches, default)
        if proof(repo, local_tip) is None:
            return f"{default} or a declared integration line"
    except GIT_COMMAND_ERRORS as exc:
        log_and_continue(
            logger, exc, reason=f"git could not prove {name} finished, so the park goes ahead"
        )
        return None
    return None


def _checkout_of(repo: Path, name: str) -> Path | None:
    """The worktree (or the main checkout) that has ``name`` checked out; None when none."""
    from claude_code_hooks_daemon.utils.git_repo import parse_worktree_porcelain

    listing = run_git(repo, "worktree", "list", "--porcelain")
    if listing.returncode != 0:
        return None
    for record in parse_worktree_porcelain(listing.stdout):
        if record.branch == name:
            return record.path
    return None


def _refuse_finished(name: str, holder: str, checkout: Path | None) -> BranchParkError:
    """The refusal of a park of finished work: what holds it and the valid routes."""
    reap = daemon_cli_command_for_docs("worktree-reap")
    routes = (
        f"it is checked out at {checkout}, which a delete refuses: switch away from it first, "
        f"or let `{reap}` remove the worktree and the branch"
        if checkout is not None
        else f"delete it with `{daemon_cli_command_for_docs('delete-branch', name)}`, or let "
        f"`{reap}` remove it and its worktree"
    )
    return BranchParkError(
        f"{name} is already finished work: its tip is merged into {holder}. Parking it would "
        f"write a marker commit that moves the tip off the merged line; {routes}. "
        "Nothing was changed."
    )


def park_branch(
    repo: Path,
    name: str,
    *,
    reason: str | None,
    remote: str,
    clear: bool = False,
    commit: bool = True,
    push: bool = True,
    max_age_days: int | None = None,
    superseded_by: str | None = None,
    branches: BranchesConfig | None = None,
) -> ParkResult:
    """Park (or, with ``clear``, unpark) branch ``name`` and push it.

    With ``branches`` given, a branch that is already finished work (its tip an ancestor
    of the live remote default or of a declared integration line) is refused, and
    nothing is written or pushed; an unpark of it drops the record and writes no commit.

    A branch with no local ref but a ``<remote>/<name>`` tracking ref is parked on
    the remote alone (no local branch is created).

    With ``commit=False`` the park is only the record in git config (the tip is
    untouched, so QA run on it stays valid) and nothing is pushed: such a park is
    local to this clone. With ``push=False`` the trailer commit is written but the
    branch is not pushed. Clearing a record-only park just removes the record.

    ``max_age_days`` is ``branches.parked.max_age_days``: the park clock runs from the
    FIRST park of the same work, so a park past it is refused whatever its reason
    (:class:`BranchParkExpired`). None checks no clock.

    Raises:
        BranchParkError: The reason is unusable, the branch is missing, the tip
            moved while the park commit was written, or a record-only park was
            asked of a branch no local ref holds.
        BranchParkExpired: The work's total parked time is past ``max_age_days``.
    """
    stripped = reason.strip() if reason is not None else ""
    if not clear and (not stripped or "\n" in stripped):
        raise BranchParkError("a single-line, non-empty reason is required (--reason)")
    ref = f"{_HEADS}{name}"
    verified = run_git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
    remote_ref = f"{_REMOTES}{remote}/{name}"
    local_tip = verified.stdout.strip() if verified.returncode == 0 else None
    holder = _finished_holder(repo, name, local_tip, branches) if branches is not None else None
    if holder is not None:
        if not clear:
            raise _refuse_finished(name, holder, _checkout_of(repo, name))
        tip = local_tip or run_git(repo, "rev-parse", f"{remote_ref}^{{commit}}").stdout.strip()
        clear_park_record(repo, name)
        return ParkResult(tip, False, None, None, local_only=True, finished_by=holder)
    if verified.returncode != 0:
        if not commit and not clear:
            raise BranchParkError(
                f"a park with no commit needs a local branch, and {name} has none; "
                "pass --commit to park the remote branch with a trailer commit"
            )
        remote_tip = run_git(repo, "rev-parse", "--verify", "--quiet", f"{remote_ref}^{{commit}}")
        if remote_tip.returncode != 0:
            raise BranchParkError(f"no local branch {name} and no {remote}/{name}")
        if not clear:
            _require_superseding_proof(
                repo, name, remote, remote_tip.stdout.strip(), stripped, superseded_by, branches
            )
        return _park_remote_only(
            repo,
            name,
            remote,
            remote_ref,
            remote_tip.stdout.strip(),
            stripped,
            clear=clear,
            max_age_days=max_age_days,
        )
    old = verified.stdout.strip()
    if not clear:
        _require_superseding_proof(repo, name, remote, old, stripped, superseded_by, branches)
    if clear and _is_record_only_park(repo, name, old):
        clear_park_record(repo, name)
        return ParkResult(old, False, None, None, local_only=True)
    if not clear and not commit:
        return _park_record_only(repo, name, old, stripped, max_age_days, remote)
    if not clear:
        _check_clock(repo, name, old, max_age_days, remote)
        _refuse_same_reason(repo, old, name, stripped)
    new = _write_park_commit(repo, old, stripped, clear=clear)
    moved = run_git(repo, "update-ref", ref, new, old)
    if moved.returncode != 0:
        raise BranchParkError(
            f"{name} moved while parking; nothing changed: {moved.stderr.strip()}"
        )
    try:
        _record_park(repo, name, new, stripped, clear=clear)
        if not clear:
            _note_park_history(repo, name, old, remote)
    except BranchParkError as exc:
        raise _restore_tip(repo, ref, name, old, new, exc) from exc
    if not push:
        return ParkResult(new, False, None, None, local_only=True)
    target, why_not = resolve_push_target(repo, name, remote)
    if target is None:
        return ParkResult(new, False, None, None, local_only=True, note=why_not)
    remote = target
    retry = f"git push {remote} {name}"
    pushed = _run_push(repo, remote, name)
    if pushed.returncode != 0:
        return ParkResult(new, False, _push_failure(pushed), retry)
    return ParkResult(new, True, None, None)
