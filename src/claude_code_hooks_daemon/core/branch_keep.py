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
"""

from __future__ import annotations

import calendar
import logging
import re
import time
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.remote_refs import remote_git_env

logger = logging.getLogger(__name__)

KEEP_NOTES_REF: Final[str] = "refs/notes/hooks-daemon/keep"
_TRACKING_ROOT: Final[str] = "refs/notes/hooks-daemon-remote"
_ISO: Final[str] = "%Y-%m-%dT%H:%M:%SZ"
_FIELD: Final[re.Pattern[str]] = re.compile(r"^(Kept|Lifted)-(Reason|By|At):[ \t]*(.*)$")


class BranchKeepError(Exception):
    """The keep or lift did not take effect.

    Raised before any write (nothing changed), or after the write when the outcome
    check fails; then the message says whether the local note was written and
    whether the push landed.
    """


class BranchKeepSameReason(BranchKeepError):
    """The tip is already kept with this exact reason; a re-keep needs a new one."""


class BranchKeepNotKept(BranchKeepError):
    """None of the tips is kept, so there is no keep to lift."""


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
    """One entry of a note body: a keep (``keep`` set) or a lift (``keep`` None)."""

    at: int
    keep: Keep | None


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
        if not entry.get("Reason") or at is None:
            continue
        keep = Keep(entry["Reason"], entry.get("By", "unknown"), at)
        events.append(_Event(at, keep if entry["kind"] == "Kept" else None))
    return events


def _newest(events: Iterable[_Event]) -> _Event | None:
    return max(events, key=_order, default=None)


def parse_keep_note(body: str) -> Keep | None:
    """The standing keep of a note body; None when it holds none.

    A body can hold several entries after ``notes merge -s union`` or a lift. The
    newest event (by its timestamp) decides: a keep stands, a lift means unkept.
    """
    newest = _newest(_events(body))
    return None if newest is None else newest.keep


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


def _newest_events(repo: Path, tips: Iterable[str], remote: str) -> dict[str, _Event]:
    """The newest event (keep or lift) of each of ``tips`` across both refs (offline)."""
    wanted = set(tips)
    events: dict[str, list[_Event]] = {}
    for ref in (KEEP_NOTES_REF, keep_tracking_ref(remote)):
        for tip in _kept_tips(repo, ref) & wanted:
            shown = run_git(repo, "notes", f"--ref={ref}", "show", tip, timeout=Timeout.GIT_CONTEXT)
            if shown.returncode == 0:
                events.setdefault(tip, []).extend(_events(shown.stdout))
    newest: dict[str, _Event] = {}
    for tip, tip_events in events.items():
        latest = _newest(tip_events)
        if latest is not None:
            newest[tip] = latest
    return newest


def read_keeps(repo: Path, tips: Iterable[str], remote: str) -> dict[str, Keep]:
    """The standing keep of each of ``tips``, from the local and the tracking ref (offline).

    The newest event across both refs decides: a lift in either ref cancels an older
    keep in the other, and a re-keep after a lift stands.
    """
    return {
        tip: event.keep
        for tip, event in _newest_events(repo, tips, remote).items()
        if event.keep is not None
    }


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


def _body(reason: str, user: str, stamp: str) -> str:
    return f"Kept-Reason: {reason}\nKept-By: {user}\nKept-At: {stamp}\n"


def _lift_body(reason: str, user: str, stamp: str) -> str:
    return f"Lifted-Reason: {reason}\nLifted-By: {user}\nLifted-At: {stamp}\n"


def _write_note(repo: Path, tip: str, body: str, *, append: bool) -> None:
    """Write (``add -f``) or append (``append``) ``body`` to the local note of ``tip``."""
    args = ("append", "-m", body, tip) if append else ("add", "-f", "-m", body, tip)
    written = run_git(repo, "notes", f"--ref={KEEP_NOTES_REF}", *args, timeout=Timeout.GIT_CONTEXT)
    if written.returncode != 0:
        raise BranchKeepError(f"could not write the keep note: {written.stderr.strip()}")


def _single_line(reason: str) -> str:
    stripped = reason.strip()
    if not stripped or "\n" in stripped:
        raise BranchKeepError("a single-line, non-empty reason is required (--reason)")
    return stripped


def keep_branch(
    repo: Path, tips: Iterable[str], *, reason: str, remote: str, user: str, now: float
) -> KeepResult:
    """Keep every tip of one branch with ``reason`` and push the notes.

    Raises:
        BranchKeepError: The reason is unusable or a note could not be written.
        BranchKeepSameReason: Every tip is already kept with exactly this reason.
    """
    stripped = _single_line(reason)
    distinct = sorted(set(tips))
    current = read_keeps(repo, distinct, remote)
    if distinct and all(tip in current and current[tip].reason == stripped for tip in distinct):
        raise BranchKeepSameReason(
            "this branch is already kept with this reason; a re-keep needs a new reason "
            "(say why it is still needed), or delete the branch"
        )
    newest = _newest_events(repo, distinct, remote)
    for tip in distinct:
        body = _body(stripped, user, _stamp(now, newest.get(tip)))
        _write_note(repo, tip, body, append=False)
    result = _push_with_merge(repo, remote)
    outcome = read_keeps(repo, distinct, remote)
    if any(tip not in outcome or outcome[tip].reason != stripped for tip in distinct):
        raise BranchKeepError(
            f"the branch does not read as kept after the keep ({_what_happened(result)})"
        )
    return result


def lift_keep(
    repo: Path, tips: Iterable[str], *, reason: str, remote: str, user: str, now: float
) -> KeepResult:
    """Lift the keep on every kept tip of one branch and push the notes.

    The lift is appended to the note body (the keep stays as history); the newest
    event wins, so every clone that reads the notes sees the branch as unkept.

    Raises:
        BranchKeepError: The reason is unusable or a note could not be written.
        BranchKeepNotKept: None of the tips is currently kept.
    """
    stripped = _single_line(reason)
    current = read_keeps(repo, tips, remote)
    if not current:
        raise BranchKeepNotKept("this branch is not kept, so there is no keep to lift")
    newest = _newest_events(repo, current, remote)
    for tip in sorted(current):
        body = _lift_body(stripped, user, _stamp(now, newest.get(tip)))
        _write_note(repo, tip, body, append=True)
    result = _push_with_merge(repo, remote)
    if read_keeps(repo, current, remote):
        raise BranchKeepError(f"the branch is still kept after the lift ({_what_happened(result)})")
    return result
