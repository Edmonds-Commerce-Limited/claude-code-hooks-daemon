"""Keep a merged branch: a git note on its tip (Plan 00571 DESIGN.md sections 2 and 4).

A merged branch is stale from day 0 unless somebody keeps it with a reason.
The keep is a note on the tip commit in ``refs/notes/hooks-daemon/keep``,
pushed so every clone sees it; a clone reads the remote's keeps from a
tracking ref (``refs/notes/hooks-daemon-remote/<remote>/keep``) that
:func:`fetch_keeps` refreshes. Reading is offline. A failed push leaves the
local keep standing and is reported with the command to retry.

A keep that no longer has a reason to stand is lifted by APPENDING a lift entry
(``Lifted-Reason``/``Lifted-By``/``Lifted-At``) to the same note: deleting the note
would not work, because the tracking ref still holds the keep and a union merge
brings it back. Keeps and lifts are events; the newest by timestamp decides, and
at equal timestamps the lift wins.

A keep is keyed by branch NAME and tip (issue #487): an entry names its branch,
and only the events naming a branch decide whether that branch is kept, so keeping
or lifting one branch never keeps or lifts another that merely sits at the same
commit. The tip still matters as DESIGN.md section 2 wants: a moved tip leaves the
note behind, so the keep lapses, and a local branch and its remote copy share one
keep because they share the name. The keep follows the NAME, not the ref: after
``git branch -m kept renamed`` the renamed branch is unkept (and sweepable) until
it is kept again under its new name. Every write is an append, so a keep of one
branch never overwrites another's.

The entry kinds, and what a daemon older than #487 makes of each (its reader
matches only ``^(Kept|Lifted)-(Reason|By|At):``, so it must always err towards
keeping too much, never too little):

- ``Kept-Reason``/``Kept-Branch``/``Kept-By``/``Kept-At`` -- a branch keep. An old
  reader skips ``Kept-Branch`` and sees a keep of the whole tip: it keeps more
  than asked, which is safe.
- ``Unkept-Reason``/``Unkept-Branch``/``Unkept-By``/``Unkept-At`` -- a branch lift.
  Deliberately NOT ``Lifted-*``: an old reader would read that as a lift of the
  whole tip and sweep another branch kept there. An old reader skips ``Unkept-*``
  entirely, so it still sees the branch kept, which is safe. An ``Unkept`` entry
  without a branch is ignored rather than widened to the whole tip.
- ``Lifted-*`` -- the legacy lift, never written now. Without a branch it lifts
  every branch at its tip; with one (the short-lived first #487 format) it lifts
  only that branch, the narrower reading.

An entry with no branch field (or an empty one) predates this and was written when
the tip was the key, so it still covers every branch at its tip: a legacy keep
keeps them all (until a branch's own lift, or a newer legacy lift). Old and new
entries parse side by side, so union-merged notes stay valid.
"""

from __future__ import annotations

import calendar
import logging
import re
import time
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env

logger = logging.getLogger(__name__)

KEEP_NOTES_REF: Final[str] = "refs/notes/hooks-daemon/keep"
_TRACKING_ROOT: Final[str] = "refs/notes/hooks-daemon-remote"
_ISO: Final[str] = "%Y-%m-%dT%H:%M:%SZ"
_FIELD: Final[re.Pattern[str]] = re.compile(
    r"^(Kept|Lifted|Unkept)-(Reason|Branch|By|At):[ \t]*(.*)$"
)
_KEEP: Final[str] = "Kept"
#: The branch-scoped lift; see the module docstring for why it is not ``Lifted``.
_UNKEEP: Final[str] = "Unkept"


class BranchKeepError(Exception):
    """The keep or lift did not take effect.

    Raised before any write (nothing changed), or after the write when the outcome
    check fails; then the message says whether the local note was written and
    whether the push landed.
    """


class BranchKeepSameReason(BranchKeepError):
    """The tip is already kept with this exact reason; a re-keep needs a new one."""


class BranchKeepNotKept(BranchKeepError):
    """The branch is kept at none of its tips, so there is no keep to lift."""


@dataclass(frozen=True)
class Keep:
    """One keep: why, who, and when (epoch seconds, UTC)."""

    reason: str
    by: str
    at: int


@dataclass(frozen=True)
class KeepResult:
    """Whether the push landed; on failure the command that retries it."""

    pushed: bool
    push_error: str | None
    retry_command: str | None


@dataclass(frozen=True)
class _Event:
    """One entry of a note body: a keep (``keep`` set) or a lift (``keep`` None).

    ``branch`` is the branch the entry names; None for a legacy entry, which
    covers every branch at its tip.
    """

    at: int
    keep: Keep | None
    branch: str | None

    def covers(self, branch: str) -> bool:
        """Whether this entry decides anything for ``branch``."""
        return self.branch is None or self.branch == branch


def keep_tracking_ref(remote: str) -> str:
    """The local ref that mirrors ``remote``'s keep notes."""
    return f"{_TRACKING_ROOT}/{remote}/keep"


def _epoch(stamp: str) -> int | None:
    """A ``Kept-At``/``Lifted-At`` as epoch seconds; None (logged) when not a valid UTC stamp."""
    try:
        return calendar.timegm(time.strptime(stamp, _ISO))
    except ValueError as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"branch_keep: stamp {stamp!r} is not a valid UTC stamp, so that "
            "entry is not an event and does not change whether the branch is kept",
        )
    return None


def _order(event: _Event) -> tuple[int, bool]:
    """Sort key: newest wins; at equal timestamps the lift (``keep is None``) wins."""
    return (event.at, event.keep is None)


def _events(body: str) -> list[_Event]:
    """Every complete keep or lift entry in a note body."""
    entries: list[dict[str, str]] = []
    for line in body.splitlines():
        match = _FIELD.match(line)
        if match is None:
            continue
        kind, field, value = match.group(1), match.group(2), match.group(3).strip()
        if field == "Reason":
            entries.append({"kind": kind})
        if entries and entries[-1]["kind"] == kind:
            entries[-1][field] = value
    events: list[_Event] = []
    for entry in entries:
        at = _epoch(entry.get("At", ""))
        branch = entry.get("Branch") or None
        if not entry.get("Reason") or at is None:
            continue
        if entry["kind"] == _UNKEEP and branch is None:
            # Never widen a branch lift to the whole tip: that would unkeep others.
            continue
        keep = Keep(entry["Reason"], entry.get("By", "unknown"), at)
        events.append(_Event(at, keep if entry["kind"] == _KEEP else None, branch))
    return events


def _newest(events: Iterable[_Event]) -> _Event | None:
    return max(events, key=_order, default=None)


def _standing(events: Iterable[_Event], branch: str) -> Keep | None:
    """The keep of ``branch`` among one tip's events: the newest event covering it decides."""
    newest = _newest(event for event in events if event.covers(branch))
    return None if newest is None else newest.keep


def parse_keep_note(body: str, branch: str) -> Keep | None:
    """The standing keep of ``branch`` in a note body; None when it holds none.

    A body can hold several entries after ``notes merge -s union``, a lift, or keeps
    of several branches at one tip. Of the entries naming ``branch`` (and legacy
    entries naming none), the newest (by its timestamp) decides: a keep stands, a
    lift means unkept.
    """
    return _standing(_events(body), branch)


def _kept_tips(repo: Path, ref: str) -> set[str]:
    """Tips annotated in ``ref``; empty when the ref is absent."""
    result = run_git(repo, "notes", f"--ref={ref}", "list", timeout=Timeout.GIT_CONTEXT)
    if result.returncode != 0:
        return set()
    return {
        parts[1]
        for parts in (line.split() for line in result.stdout.splitlines())
        if len(parts) == 2
    }


def _tip_events(repo: Path, tips: Iterable[str], remote: str) -> dict[str, list[_Event]]:
    """Every event (keep or lift, any branch) at each of ``tips`` across both refs (offline)."""
    wanted = set(tips)
    events: dict[str, list[_Event]] = {}
    for ref in (KEEP_NOTES_REF, keep_tracking_ref(remote)):
        for tip in _kept_tips(repo, ref) & wanted:
            shown = run_git(repo, "notes", f"--ref={ref}", "show", tip, timeout=Timeout.GIT_CONTEXT)
            if shown.returncode == 0:
                events.setdefault(tip, []).extend(_events(shown.stdout))
    return events


def _keeps_at(
    events: Mapping[str, list[_Event]], tips: Iterable[str], branch: str
) -> dict[str, Keep]:
    """The standing keep of ``branch`` at each of ``tips`` that holds one."""
    found: dict[str, Keep] = {}
    for tip in tips:
        keep = _standing(events.get(tip, ()), branch)
        if keep is not None:
            found[tip] = keep
    return found


def read_keeps(repo: Path, tips: Iterable[str], remote: str, *, branch: str) -> dict[str, Keep]:
    """The standing keep of ``branch`` at each of ``tips``, from both refs (offline).

    Only events naming ``branch`` (or a legacy event naming none) count, so a keep of
    another branch at the same tip is not a keep of this one. The newest such event
    across both refs decides: a lift in either ref cancels an older keep in the
    other, and a re-keep after a lift stands.
    """
    wanted = set(tips)
    return _keeps_at(_tip_events(repo, wanted, remote), wanted, branch)


def read_branch_keeps(
    repo: Path, branch_tips: Mapping[str, Iterable[str]], remote: str
) -> dict[str, Keep]:
    """The standing keep of each branch in ``branch_tips`` (name to its tips), offline.

    One notes read for all branches. A branch whose local and remote copies are kept
    at different tips gets the newer keep; a branch kept at none is absent.
    """
    tips_of = {name: set(tips) for name, tips in branch_tips.items()}
    events = _tip_events(repo, {tip for tips in tips_of.values() for tip in tips}, remote)
    found: dict[str, Keep] = {}
    for name, tips in tips_of.items():
        held = _keeps_at(events, tips, name).values()
        keep = max(held, key=lambda candidate: candidate.at, default=None)
        if keep is not None:
            found[name] = keep
    return found


def fetch_keeps(repo: Path, remote: str) -> str | None:
    """Refresh the tracking ref from ``remote``; the error text on failure, else None.

    A glob refspec: a remote that holds no keep notes succeeds and fetches nothing.
    """
    result = run_git(
        repo,
        "fetch",
        remote,
        f"+refs/notes/hooks-daemon/*:{_TRACKING_ROOT}/{remote}/*",
        timeout=scaled_timeout(Timeout.GIT_FETCH_SESSION, Timeout.GIT_FETCH_SESSION_MAX),
        env=remote_git_env(),
    )
    if result.returncode != 0:
        return result.stderr.strip() or "git fetch failed"
    return None


def _push(repo: Path, remote: str) -> str | None:
    result = run_git(
        repo,
        "push",
        remote,
        f"{KEEP_NOTES_REF}:{KEEP_NOTES_REF}",
        timeout=scaled_timeout(Timeout.GIT_FETCH_SESSION, Timeout.GIT_FETCH_SESSION_MAX),
        env=remote_git_env(),
    )
    return None if result.returncode == 0 else (result.stderr.strip() or "git push failed")


def _push_with_merge(repo: Path, remote: str) -> KeepResult:
    """Push the notes; on rejection fetch, union-merge the remote's notes and retry once."""
    error = _push(repo, remote)
    if error is not None and fetch_keeps(repo, remote) is None:
        merged = run_git(
            repo,
            "notes",
            f"--ref={KEEP_NOTES_REF}",
            "merge",
            "-s",
            "union",
            keep_tracking_ref(remote),
            timeout=Timeout.GIT_CONTEXT,
        )
        if merged.returncode == 0:
            error = _push(repo, remote)
    if error is None:
        return KeepResult(True, None, None)
    return KeepResult(False, error, f"git push {remote} {KEEP_NOTES_REF}")


def _what_happened(result: KeepResult) -> str:
    """What a failed outcome check must still tell the caller: the note and the push."""
    push = "push landed" if result.pushed else f"push failed: {result.push_error}"
    return f"local note written; {push}"


def _stamp(now: float, newest: _Event | None) -> str:
    """``now``, pushed to one second past the newest existing event so it cannot lose to it.

    Clone clocks can disagree; an event stamped at or before an existing one would
    report success and then lose to it (a lift wins only ties it creates itself).
    """
    at = max(int(now), newest.at + 1) if newest is not None else int(now)
    return time.strftime(_ISO, time.gmtime(at))


def _entry(kind: str, branch: str, reason: str, user: str, stamp: str) -> str:
    """One note entry; ``Reason`` comes first because it opens an entry when parsed."""
    return (
        f"{kind}-Reason: {reason}\n{kind}-Branch: {branch}\n"
        f"{kind}-By: {user}\n{kind}-At: {stamp}\n"
    )


def _validate_branch(branch: str) -> str:
    """The branch name an entry records; it must be one non-empty token."""
    stripped = branch.strip()
    if not stripped or any(char.isspace() for char in stripped):
        raise BranchKeepError(f"a keep needs the branch name it applies to, got {branch!r}")
    return stripped


def _newest_at(events: Mapping[str, list[_Event]], tip: str) -> _Event | None:
    """The newest event at ``tip`` for ANY branch: a new entry is stamped after all of them."""
    return _newest(events.get(tip, ()))


def _write_note(repo: Path, tip: str, body: str) -> None:
    """Append ``body`` to the local note of ``tip``; never replace, so other entries survive."""
    written = run_git(
        repo,
        "notes",
        f"--ref={KEEP_NOTES_REF}",
        "append",
        "-m",
        body,
        tip,
        timeout=Timeout.GIT_CONTEXT,
    )
    if written.returncode != 0:
        raise BranchKeepError(f"could not write the keep note: {written.stderr.strip()}")


def _single_line(reason: str) -> str:
    stripped = reason.strip()
    if not stripped or "\n" in stripped:
        raise BranchKeepError("a single-line, non-empty reason is required (--reason)")
    return stripped


def keep_branch(
    repo: Path,
    tips: Iterable[str],
    *,
    branch: str,
    reason: str,
    remote: str,
    user: str,
    now: float,
) -> KeepResult:
    """Keep ``branch`` at every one of its ``tips`` with ``reason`` and push the notes.

    The entry names ``branch``, so another branch at the same tip is not kept by it.

    Raises:
        BranchKeepError: The reason or branch is unusable or a note could not be written.
        BranchKeepSameReason: Every tip already keeps ``branch`` with exactly this reason.
    """
    stripped = _single_line(reason)
    name = _validate_branch(branch)
    distinct = sorted(set(tips))
    events = _tip_events(repo, distinct, remote)
    current = _keeps_at(events, distinct, name)
    if distinct and all(tip in current and current[tip].reason == stripped for tip in distinct):
        raise BranchKeepSameReason(
            "this branch is already kept with this reason; a re-keep needs a new reason "
            "(say why it is still needed), or delete the branch"
        )
    for tip in distinct:
        stamp = _stamp(now, _newest_at(events, tip))
        _write_note(repo, tip, _entry(_KEEP, name, stripped, user, stamp))
    result = _push_with_merge(repo, remote)
    outcome = read_keeps(repo, distinct, remote, branch=name)
    if any(tip not in outcome or outcome[tip].reason != stripped for tip in distinct):
        raise BranchKeepError(
            f"the branch does not read as kept after the keep ({_what_happened(result)})"
        )
    return result


def lift_keep(
    repo: Path,
    tips: Iterable[str],
    *,
    branch: str,
    reason: str,
    remote: str,
    user: str,
    now: float,
) -> KeepResult:
    """Lift the keep of ``branch`` at every tip that keeps it and push the notes.

    The lift is appended to the note body (the keep stays as history) and names
    ``branch``; the newest event covering a branch wins, so every clone sees
    ``branch`` as unkept while another branch's keep at the same tip stands.

    Raises:
        BranchKeepError: The reason or branch is unusable or a note could not be written.
        BranchKeepNotKept: ``branch`` is kept at none of the tips.
    """
    stripped = _single_line(reason)
    name = _validate_branch(branch)
    distinct = set(tips)
    events = _tip_events(repo, distinct, remote)
    current = _keeps_at(events, distinct, name)
    if not current:
        raise BranchKeepNotKept("this branch is not kept, so there is no keep to lift")
    for tip in sorted(current):
        stamp = _stamp(now, _newest_at(events, tip))
        _write_note(repo, tip, _entry(_UNKEEP, name, stripped, user, stamp))
    result = _push_with_merge(repo, remote)
    if read_keeps(repo, current, remote, branch=name):
        raise BranchKeepError(f"the branch is still kept after the lift ({_what_happened(result)})")
    return result


# --- the completion record of a vote-3 ``complete`` (Plan 00637 Task 4.4, D7) ---------
#
# A vote-3 ``complete`` says the branch's work has value: finish and merge it. That keep
# is tracked work that must end, so unlike a keep note it is keyed by the WORK, not the
# tip or the name: a branch moved forward still carries it (an empty commit does not
# renew it), and it ends once that work merges or no branch of its name carries it, so
# a name reused for other work never inherits it (:func:`completion_ended`). It uses
# the keep date rule (Plan 00641): a keep lives ``branches.merged.max_age_days`` from the
# day it was written, and one extension restarts that clock once. The record lives in
# the branch-reject state store beside the verdict that wrote it.

COMPLETION_LIVE: Final[str] = "live"
COMPLETION_OVERDUE: Final[str] = "overdue"
COMPLETION_ENDED: Final[str] = "ended"
_SECONDS_PER_DAY: Final[float] = 86_400.0
#: How far ahead of this clock a keep stamp may be and still be taken as clone clock skew.
KEEP_SKEW_TOLERANCE_SECONDS: Final[float] = _SECONDS_PER_DAY
#: What a citation may name: a plan (optionally its task) or a GitHub issue.
_CITATION: Final[re.Pattern[str]] = re.compile(
    r"(?i:plan) (?P<plan>\d{5})(?: (?i:task) \d+(?:\.\d+)*)?|(?:(?i:issue) )?#(?P<issue>\d+)"
)
CITED_PLAN: Final[str] = "plan"
CITED_ISSUE: Final[str] = "issue"


def completion_days(branches: BranchesConfig) -> int:
    """How long a vote-3 ``complete`` stays final: the keep date rule (Plan 00641)."""
    return branches.effective_pool_max_age("merged")


@dataclass(frozen=True)
class CompletionKeep:
    """The completion work a vote-3 ``complete`` created for one branch.

    ``commits`` are the branch's unique commits when it was kept, so a later request
    on a renamed or extended copy of the same work finds this record.
    """

    verdict_id: str
    branch: str
    tip: str
    commits: tuple[str, ...]
    remote: str
    recorded_at: float
    #: The plan task or issue the completion work is filed under; empty until cited.
    citation: str = ""
    #: When the one extension was granted, and why; None while unextended.
    extended_at: float | None = None
    extension_reason: str = ""
    #: When the work was reported finished in another commit (GitHub #1137), which commit
    #: (``owner/repo@sha``), and what it covers; None while it was not.
    completed_at: float | None = None
    completed_by: str = ""
    completed_reason: str = ""

    def to_dict(self) -> dict[str, object]:
        return {
            "verdict_id": self.verdict_id,
            "branch": self.branch,
            "tip": self.tip,
            "commits": list(self.commits),
            "remote": self.remote,
            "recorded_at": self.recorded_at,
            "citation": self.citation,
            "extended_at": self.extended_at,
            "extension_reason": self.extension_reason,
            "completed_at": self.completed_at,
            "completed_by": self.completed_by,
            "completed_reason": self.completed_reason,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> CompletionKeep:
        """Parse a stored record; raises BranchKeepError on any malformed field."""

        def text(key: str) -> str:
            value = data.get(key)
            if not isinstance(value, str):
                raise BranchKeepError(f"completion record field {key!r} is not a string")
            return value

        def stamp(key: str) -> float:
            value = data.get(key)
            if isinstance(value, bool) or not isinstance(value, int | float):
                raise BranchKeepError(f"completion record field {key!r} is not a time")
            return float(value)

        commits = data.get("commits")
        if not isinstance(commits, list) or not all(isinstance(c, str) for c in commits):
            raise BranchKeepError("completion record field 'commits' is not a list of strings")
        extended = None if data.get("extended_at") is None else stamp("extended_at")
        completed = None if data.get("completed_at") is None else stamp("completed_at")
        return cls(
            verdict_id=text("verdict_id"),
            branch=text("branch"),
            tip=text("tip"),
            commits=tuple(commits),
            remote=text("remote"),
            recorded_at=stamp("recorded_at"),
            citation=text("citation"),
            extended_at=extended,
            extension_reason=text("extension_reason"),
            completed_at=completed,
            completed_by="" if completed is None else text("completed_by"),
            completed_reason="" if completed is None else text("completed_reason"),
        )


def completion_due(keep: CompletionKeep, *, max_age_days: int) -> float:
    """When the completion work is due: the keep age from the record, or from its extension.

    Work reported finished elsewhere (:func:`mark_completed`) is due from that moment.
    """
    if keep.completed_at is not None:
        return keep.completed_at
    start = keep.recorded_at if keep.extended_at is None else keep.extended_at
    return start + max_age_days * _SECONDS_PER_DAY


def completion_lapsed(keep: CompletionKeep, *, now: float, max_age_days: int) -> bool:
    """Whether the due date has passed; the tip is never consulted (D7: moved or not).

    A record stamped further ahead of ``now`` than clock skew explains lapses at once
    (:func:`keep_lapsed`), so a fast clock cannot hold the work open for years.
    """
    start = keep.recorded_at if keep.extended_at is None else keep.extended_at
    if start - now > KEEP_SKEW_TOLERANCE_SECONDS:
        return True
    return now >= completion_due(keep, max_age_days=max_age_days)


def keep_lapsed(kept_at: float, *, now: float, max_age_days: float) -> bool:
    """Whether a ``branch-keep`` note stamped ``kept_at`` has used up ``max_age_days``.

    A stamp a little ahead of ``now`` (clone clocks differ) counts as made now. One
    ahead by more than :data:`KEEP_SKEW_TOLERANCE_SECONDS` cannot be honest skew: the
    clock that wrote it was wrong, its age cannot be trusted, and it lapses, instead of
    reading as age zero until real time catches up with a stamp years away.
    """
    age = now - kept_at
    if age < -KEEP_SKEW_TOLERANCE_SECONDS:
        return True
    return max(0.0, age) / _SECONDS_PER_DAY >= max_age_days


def completion_default_refs(default: str, remote: str) -> tuple[str, ...]:
    """The refs whose history means "merged": the local default and its remote copy.

    The remote copy counts because a merge made on the forge reaches the remote-tracking
    ref before anyone fast-forwards the local default.
    """
    if not default:
        return ()
    if not remote:
        return (f"refs/heads/{default}",)
    return (f"refs/heads/{default}", f"refs/remotes/{remote}/{default}")


def completion_ref(keep: CompletionKeep) -> str:
    """The ref of the record's own scope: the local branch, or its remote copy."""
    if keep.remote:
        return f"refs/remotes/{keep.remote}/{keep.branch}"
    return f"refs/heads/{keep.branch}"


def _commit_of(repo: Path, rev: str) -> str | None:
    """The commit ``rev`` names, or None when it names none; BranchKeepError when git fails."""
    result = run_git(
        repo, "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}", timeout=Timeout.GIT_CONTEXT
    )
    if result.returncode == 0:
        return result.stdout.strip()
    if result.returncode == 1:
        return None
    raise BranchKeepError(f"cannot read {rev}: {result.stderr.strip()}")


def _contains(repo: Path, ancestor: str, descendant: str) -> bool:
    """Whether ``descendant``'s history holds ``ancestor``; BranchKeepError when git cannot say."""
    result = run_git(
        repo, "merge-base", "--is-ancestor", ancestor, descendant, timeout=Timeout.GIT_CONTEXT
    )
    if result.returncode not in (0, 1):
        raise BranchKeepError(
            f"cannot tell whether {descendant} holds {ancestor[:12]}: {result.stderr.strip()}"
        )
    return result.returncode == 0


def completion_ended(
    repo: Path, keep: CompletionKeep, *, default_refs: Sequence[str], ref: str | None = None
) -> bool:
    """Whether the kept WORK has ended: merged, or no longer carried by the branch.

    A record is bound to the work it was written for (its tip), not to the branch name,
    so a name reused for other work never inherits it. The work has ended when:

    - its tip is in a default ref's history (merged; ancestry-preserving merges keep it);
    - ``ref`` (default: the record's own scope) is gone (the branch was deleted);
    - ``ref`` no longer holds the kept tip (the name now holds other work);
    - this repository no longer has the kept commit at all.

    A branch that only moved forward still holds the kept tip, so it stays live.
    Raises BranchKeepError when git cannot answer, so an unanswered read never reads
    as "ended".
    """
    kept = _commit_of(repo, keep.tip)
    if kept is None:
        return True
    for default in default_refs:
        target = _commit_of(repo, default)
        if target is not None and _contains(repo, kept, target):
            return True
    branch_tip = _commit_of(repo, ref or completion_ref(keep))
    if branch_tip is None:
        return True
    return not _contains(repo, kept, branch_tip)


def completion_state(
    repo: Path,
    keep: CompletionKeep,
    *,
    default_refs: Sequence[str],
    now: float,
    max_age_days: int,
    ref: str | None = None,
) -> str:
    """``ended`` once the kept work ended (:func:`completion_ended`), else ``live`` or ``overdue``.

    ``ref`` is the branch the work is judged on; by default the record's own scope.
    Raises BranchKeepError when git cannot answer.
    """
    if completion_ended(repo, keep, default_refs=default_refs, ref=ref):
        return COMPLETION_ENDED
    if completion_lapsed(keep, now=now, max_age_days=max_age_days):
        return COMPLETION_OVERDUE
    return COMPLETION_LIVE


def citation_target(citation: str) -> tuple[str, int]:
    """What a citation names: (``CITED_PLAN``, plan number) or (``CITED_ISSUE``, issue number).

    Raises:
        BranchKeepError: The citation names neither a plan task nor an issue.
    """
    match = _CITATION.fullmatch(citation.strip())
    if match is None:
        raise BranchKeepError(
            f"a completion keep cites a plan task or a GitHub issue ('Plan 00637 Task 4.4', "
            f"'#512'), got {citation!r}"
        )
    if match["plan"] is not None:
        return CITED_PLAN, int(match["plan"])
    return CITED_ISSUE, int(match["issue"])


def cite_completion(keep: CompletionKeep, citation: str) -> CompletionKeep:
    """The record citing ``citation``: ``Plan NNNNN [Task X.Y]`` or ``[issue ]#N``.

    Checks the shape only; the caller resolves what it names.

    Raises:
        BranchKeepError: The citation names neither a plan task nor an issue.
    """
    citation_target(citation)
    return replace(keep, citation=citation.strip())


def extend_completion(
    keep: CompletionKeep, *, reason: str, now: float, max_age_days: int
) -> CompletionKeep:
    """The record with its one extension: the date restarts from ``now``.

    Raises:
        BranchKeepError: No reason, already extended once, or already overdue (an
            overdue keep has returned to the vote; it is finished or voted on).
    """
    stripped = _single_line(reason)
    if keep.extended_at is not None:
        raise BranchKeepError(
            "a completion keep is extended once; it was extended already. Finish and merge "
            "the work, or lodge a `branch-reject request`"
        )
    if completion_lapsed(keep, now=now, max_age_days=max_age_days):
        raise BranchKeepError(
            "this completion keep is overdue, so the branch has returned to the vote: finish "
            "and merge it, or lodge a `branch-reject request`"
        )
    return replace(keep, extended_at=now, extension_reason=stripped)


def mark_completed(
    keep: CompletionKeep, *, commit: str, reason: str, now: float, max_age_days: int
) -> CompletionKeep:
    """The record naming the ``commit`` that finished the work, due from ``now``.

    Checks no commit; the caller does.

    Raises:
        BranchKeepError: The record is overdue already, so the vote is open as it is.
    """
    if completion_lapsed(keep, now=now, max_age_days=max_age_days):
        raise BranchKeepError(
            "this completion keep is past its date, so the branch has returned to the vote: "
            "lodge a `branch-reject request` and name the commit in its reasons"
        )
    return replace(keep, completed_at=now, completed_by=commit, completed_reason=reason)


# --- kept work: what the creation guard and the inventory count as open (D7) ---------


def read_completion_keeps(repo: Path, config: BranchesConfig) -> tuple[list[CompletionKeep], str]:
    """The completion records vote 3's ``complete`` wrote (Plan 00637 D7), or why unread.

    Function-local import: handler discovery must not load ``branch_reject``
    (pinned by ``test_branch_reject_markers``), and this module loads with the guards.
    """
    from claude_code_hooks_daemon.core.branch_reject import RejectError, RejectStore, main_checkout

    try:
        store = RejectStore(main_checkout(repo) / config.reject.state_dir)
        return store.completions(), ""
    except RejectError as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch_keep: the completion records are unreadable, so kept branches "
            "are neither named nor counted open; the creation report says so",
        )
        return [], str(exc)


@dataclass(frozen=True)
class KeptWork:
    """A kept branch whose work has not ended: its newest standing record and state."""

    keep: CompletionKeep
    #: ``live`` or ``overdue``; empty when git could not answer (``error`` says why).
    state: str
    error: str = ""


def standing_kept_work(
    repo: Path,
    keeps: Sequence[CompletionKeep],
    default: str | None,
    config: BranchesConfig,
    now: float,
) -> list[KeptWork]:
    """The kept branches still holding completion work (D7), newest record per scope.

    A record whose work has ended (merged, deleted, or the name now holds other work:
    :func:`completion_ended`) holds nothing, so a reused name is never named or counted
    by an earlier keep. A record git cannot judge is kept, with the error, so an
    unanswered read is reported rather than read as ended. With no default branch
    nothing can be judged and nothing is returned.
    """
    if default is None:
        return []
    days = completion_days(config)
    refs = completion_default_refs(default, config.remote)
    newest: dict[tuple[str, str], KeptWork] = {}
    for keep in sorted(keeps, key=lambda candidate: candidate.recorded_at):
        try:
            state = completion_state(repo, keep, default_refs=refs, now=now, max_age_days=days)
        except BranchKeepError as exc:
            newest[(keep.branch, keep.remote)] = KeptWork(keep, "", str(exc))
            continue
        if state != COMPLETION_ENDED:
            newest[(keep.branch, keep.remote)] = KeptWork(keep, state)
    return list(newest.values())


def kept_branch_names(
    repo: Path, config: BranchesConfig, default: str | None, now: float
) -> frozenset[str]:
    """The branch names a standing completion record holds: open work, parked or not (D7).

    The one reading the creation guard's pools and the inventory's both count by.
    """
    keeps, _ = read_completion_keeps(repo, config)
    return frozenset(
        work.keep.branch for work in standing_kept_work(repo, keeps, default, config, now)
    )
