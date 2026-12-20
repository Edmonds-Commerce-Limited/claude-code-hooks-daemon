"""Daemon-side goal ledger (Plan 00276).

Claude Code's ``/goal`` slot holds exactly ONE session-scoped condition, so
under concurrent plan execution each newly injected goal silently displaces
the previous one. This ledger is the daemon-side memory of every goal the
``goal_injection`` handler emits: it detects displacement (a new goal while a
prior ledgered plan is still ``In Progress``), lets the Stop handler defend
EVERY still-live ledgered goal, and retires entries when their plan reaches a
terminal status or leaves the active plan directory.

Contract:

- **Fail-open**: a missing, corrupt, or unwritable ledger never raises out of
  the public API — failures are logged and behave as an empty ledger.
- **Concurrency-safe**: hook events dispatch on concurrent threads of the one
  daemon process, so every public read-modify-write holds an exclusive
  ``flock`` on a sibling lock file (same idiom as the daemon start sequence),
  and the atomic-replace tmp file is unique per writer, not per process.
- **Status parsing is delegated** to :class:`plan_qa.model.PlanDoc` — the
  tested parser that handles date qualifiers, trailing icons, and fenced
  code blocks — never a hand-rolled regex.
- **Bounded**: retired entries are pruned once the ledger exceeds a cap.
"""

import fcntl
import json
import logging
import os
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.plan_qa.model import GOAL_DROPPING_STATUSES, PlanDoc, PlanStatus
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.git_sync import remote_default_ref
from claude_code_hooks_daemon.utils.path_predicates import path_is_file

logger = logging.getLogger(__name__)

# Ledger file, placed under ``ProjectContext.daemon_untracked_dir()`` by callers.
LEDGER_FILENAME: Final[str] = "goal-ledger.json"
_LOCK_SUFFIX: Final[str] = ".lock"
# Owner read/write only — consistent with the daemon's private-state posture.
_PRIVATE_FILE_MODE: Final[int] = 0o600
_LOCK_FILE_MODE: Final[int] = _PRIVATE_FILE_MODE

_ENTRIES_KEY: Final[str] = "entries"
# RV3-n2: sessions that have EVER performed a real emission
# (record_emission), tracked as its OWN ledger-wide, bounded, order-
# preserving list -- independent of any per-entry field, so it survives
# both record_emission overwriting an entry's single session_id (the
# latest re-flipper wins there) and _prune dropping the entry entirely.
# Deliberately NOT touched by reassert_session (see session_has_entries).
_EVER_RECORDED_KEY: Final[str] = "ever_recorded_sessions"
_MAX_ENTRIES: Final[int] = 100
# Same order of magnitude as _MAX_ENTRIES, but a distinct cap: one SESSION
# can persist across many entries over the ledger's lifetime, so bounding
# it to the entry cap would undercount long-lived, frequently-flipping
# sessions.
_MAX_EVER_RECORDED_SESSIONS: Final[int] = 200
# RV3-m5: bounds ONE entry's owner set, distinct from _MAX_ENTRIES above
# (which bounds the number of ENTRIES). A rolling ledger plan touched by
# dozens of teammates can otherwise accumulate owners without bound, each
# one a combined-signal write on every later terminal transition. RV4-M1:
# the entry's primary_owner (the flipper) is exempt from this cap's
# eviction (see _add_bounded's protect param) -- only ABSORBED owners are
# FIFO-capped against it.
_MAX_OWNERS_PER_ENTRY: Final[int] = 50

_PLAN_MD_FILENAME: Final[str] = "PLAN.md"

# Retirement reasons recorded on an entry.
RETIRED_TERMINAL_STATUS: Final[str] = "terminal-status"
RETIRED_ARCHIVED: Final[str] = "archived"

# Per-plan states computed by ``_plan_state``.
_STATE_IN_PROGRESS: Final[str] = "in-progress"
_STATE_TERMINAL: Final[str] = "terminal"
_STATE_OTHER: Final[str] = "other"
_STATE_MISSING: Final[str] = "missing"
_STATE_UNREADABLE: Final[str] = "unreadable"


class LedgerUnreadable(Exception):
    """Raised when the ledger file exists but cannot be read or parsed.

    Reserved for a GENUINE anomaly (permission error, corrupt JSON,
    non-UTF-8 bytes) -- a missing file (nothing written yet, the ordinary
    first-ever-use case) is not this and is never raised for. Every public
    caller catches this explicitly, logs a WARNING naming the path and
    cause, and takes its own documented fail-open branch.
    """


def resolve_plan_dir(project_root: Path, configured: str | None) -> Path:
    """Resolve the active plan directory from the plan-workflow config.

    ``configured`` is the ``track_plans_in_project`` value the registry
    injects into planning-tagged handlers (``plan_workflow.directory``); when
    absent, the config model's own default is used — no second copy of the
    literal here.
    """
    from claude_code_hooks_daemon.config.models import PlanWorkflowConfig

    return project_root / (configured or PlanWorkflowConfig().directory)


@dataclass
class GoalLedgerEntry:
    """One recorded goal emission and its lifecycle markers.

    ``session_id`` names the session that produced the most recent real
    emission (:meth:`GoalLedger.record_emission`) — display/debugging only.
    Ownership for every read that decides "does THIS session have a stake
    in this plan's goal" is ``sessions`` instead (review RV-M1): the set of
    every session ever handed this plan's goal, additive from both a real
    emission and a resumed-session reassertion. A single-valued transfer
    would let a later session's reassertion strip the original flipping
    session of the only fact that lets it retract its OWN signal when the
    plan goes terminal; additive membership means BOTH sessions keep their
    claim, and a terminal write can refresh/clear every one of them, not
    just whichever session's write happened to trigger it.

    ``primary_owner`` (RV4-M1) is the session whose ``record_emission`` call
    CREATED this entry -- the flipper -- set once and never reassigned.
    ``sessions`` still holds every owner, primary included, but eviction at
    :data:`_MAX_OWNERS_PER_ENTRY` (:func:`_add_bounded`) skips whichever
    entry equals ``primary_owner``: a rolling ledger plan absorbing dozens
    of teammates' combined-signal touches (RV3-m3's ``_extend_ownership``)
    must not, as a side effect of that absorption, push the flipper itself
    out of its own plan's owner set -- the exact regression that left the
    flipper's own ``/goal`` unrefreshed on completion (main never had this
    bug; RV3-m5's cap introduced it once combined with RV3-m3's absorption).
    """

    plan_number: str
    session_id: str
    rendered_line: str
    emitted_at: float
    displaced_by: str | None = None
    displaced_at: float | None = None
    retired_at: float | None = None
    retired_reason: str | None = None
    sessions: list[str] = field(default_factory=list)
    primary_owner: str | None = None


@dataclass(frozen=True)
class LivePlanRef:
    """One still-live ledgered plan, resolved against the plan directory.

    Feeds ``goal_injection``'s combined-``/goal`` renderer (Plan 00299),
    which needs the plan's title (parsed from ``plan_text``) and folder to
    build a rendered line — without a second directory scan of its own.
    """

    plan_number: str
    plan_folder: str
    plan_text: str


def _add_bounded(items: list[str], value: str, cap: int, *, protect: str | None = None) -> None:
    """Append ``value`` to ``items`` if absent, evicting the OLDEST entry
    when doing so would exceed ``cap``. Shared by every bounded,
    order-preserving membership list this module grows: RV3-m5's per-entry
    ``sessions`` owner set, and RV3-n2's ledger-wide ``ever_recorded_sessions``.

    ``protect`` (RV4-M1) names ONE value that must never be evicted --
    :func:`_add_owner` passes the entry's ``primary_owner`` (the flipper).
    Eviction picks the OLDEST item that is NOT ``protect`` instead of always
    index 0, so the FIFO discipline still applies to every OTHER item; if
    every current item happens to equal ``protect`` (only possible when
    ``cap`` is 1), nothing is evicted and the list grows one over cap rather
    than evicting the one thing the caller asked to keep.
    """
    if value in items:
        return
    if len(items) >= cap:
        evict_at = next((i for i, v in enumerate(items) if v != protect), None)
        if evict_at is not None:
            del items[evict_at]
    items.append(value)


def _add_owner(sessions: list[str], session_id: str, *, primary_owner: str | None) -> None:
    """Append ``session_id`` to ``sessions`` if absent, with FIFO eviction
    of the OLDEST *non-primary* owner at :data:`_MAX_OWNERS_PER_ENTRY`
    (RV3-m5, narrowed by RV4-M1). Shared by :meth:`GoalLedger.record_emission`
    and :meth:`GoalLedger.reassert_session` -- both grow the same additive
    ``sessions`` set and both need the same bound, and both must never evict
    ``primary_owner`` (the entry's flipper) regardless of how many other
    sessions later absorb ownership of the same plan.
    """
    _add_bounded(sessions, session_id, _MAX_OWNERS_PER_ENTRY, protect=primary_owner)


def _optional_str(value: Any) -> str | None:
    return None if value is None else str(value)


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _candidate_folders(plan_dir: Path, plan_number: str) -> list[Path] | None:
    """Sorted ``<plan_number>-*`` folders under ``plan_dir``, or None on OSError."""
    try:
        return sorted(plan_dir.glob(f"{plan_number}-*"))
    except OSError as e:
        log_and_continue(
            logger,
            e,
            reason=f"a plan dir {plan_dir} that cannot be scanned yields None, which callers read as plan folders unknown; the goal injection proceeds without plan text",
        )
        return None


def _find_plan_md_text(plan_dir: Path, plan_number: str) -> tuple[str, str] | None:
    """Return ``(folder_name, plan_md_text)`` for the first readable match.

    Used by :meth:`GoalLedger.live_plan_refs` to resolve a live plan's
    folder/title source without a second directory scan; unreadable
    candidates are skipped (mirrors ``_plan_state``'s tolerance).

    RV5-m6: the existence check goes through
    :func:`~claude_code_hooks_daemon.utils.path_predicates.path_is_file`
    with ``unreadable_means=True`` (the same RV4-m3 pattern
    ``plan_status_snapshot.py``'s ``_read_plan`` already uses) -- a raw
    ``Path.is_file()`` can itself raise (``EACCES`` on an unreadable
    parent directory), and that used to escape this function unwrapped
    instead of being treated as "cannot read this candidate, try the
    next". ``unreadable_means=True`` falls through to the read attempt
    below, which hits the identical error and IS already caught.
    """
    if not plan_dir.is_dir():
        return None
    folders = _candidate_folders(plan_dir, plan_number)
    if folders is None:
        return None
    for folder in folders:
        plan_md = folder / _PLAN_MD_FILENAME
        if not path_is_file(plan_md, unreadable_means=True):
            continue
        try:
            text = plan_md.read_text(encoding="utf-8")
        except (OSError, ValueError) as e:
            # RV3-m8: ValueError catches read_text's UnicodeDecodeError too
            # (a non-UTF-8 PLAN.md), the same tolerance review RV-m5 gave
            # the ledger file itself -- a binary/corrupt sibling plan must
            # not crash a live plan's own refresh.
            log_and_continue(
                logger,
                e,
                reason=f"an unreadable {plan_md} is skipped so the search moves on to the next candidate; a corrupt sibling plan must not crash a live plan's own refresh",
            )
            continue
        return folder.name, text
    return None


def _plan_state(plan_dir: Path, plan_number: str) -> str:
    """Classify the plan's current state for ledger reconciliation.

    ``missing`` is asserted ONLY when ``plan_dir`` itself exists but holds no
    matching folder — a genuinely archived/removed plan. A nonexistent or
    unscannable ``plan_dir`` (wrong config, transient IO error) reports
    ``unreadable``, which never retires anything: retirement is persisted, so
    a misresolved directory must not wipe the ledger on the first consult.

    RV5-m6: same ``path_is_file(unreadable_means=True)`` fix as
    ``_find_plan_md_text`` above -- a raw ``Path.is_file()`` here let an
    ``EACCES`` on an unreadable parent directory escape ``live_plan_numbers``
    (via ``_reconcile``) as a raw, unwrapped ``PermissionError`` instead of
    the ``unreadable`` state this function already has a name for.
    """
    if not plan_dir.is_dir():
        return _STATE_UNREADABLE
    folders = _candidate_folders(plan_dir, plan_number)
    if folders is None:
        return _STATE_UNREADABLE
    for folder in folders:
        plan_md = folder / _PLAN_MD_FILENAME
        if not path_is_file(plan_md, unreadable_means=True):
            continue
        try:
            text = plan_md.read_text(encoding="utf-8")
        except (OSError, ValueError) as e:
            # RV3-m8: same ValueError tolerance as _find_plan_md_text above.
            logger.warning("goal_ledger: cannot read %s: %s", plan_md, e)
            return _STATE_UNREADABLE
        doc = PlanDoc.parse(text)
        if doc.status is None:
            return _STATE_UNREADABLE
        if doc.status in GOAL_DROPPING_STATUSES:
            return _STATE_TERMINAL
        if doc.status is PlanStatus.IN_PROGRESS:
            return _STATE_IN_PROGRESS
        return _STATE_OTHER
    return _STATE_MISSING


def _default_branch_plan_states(plan_dir: Path, plan_numbers: list[str]) -> dict[str, str]:
    """States the default branch's remote-tracking ref gives these plans (#1008).

    A checkout behind the default branch still reads a finished plan as In
    Progress. For each plan number, one ``ls-tree`` of the plan dir at the
    remote-tracking ref says whether the plan folder is still live there, and one
    ``git show`` reads its PLAN.md. Only plans the ref positively shows as done
    appear in the result (``terminal``, or ``missing`` when archived under
    ``Completed/``), and only while the checkout is behind the ref (HEAD an
    ancestor of it) and that plan's PLAN.md is unmodified against HEAD. A plan
    the ref does not list, any other ref status, local work, or any git failure
    yields no entry so the working-tree verdict stands. Four git calls plus the
    ref lookup, then one diff and at most one show per pending plan.
    """
    ref = remote_default_ref(plan_dir)
    if ref is None:
        return {}
    # The ref speaks only for a checkout that is behind it: HEAD an ancestor of
    # the ref. A checkout with commits the ref lacks may have reopened a plan.
    behind = run_git(plan_dir, "merge-base", "--is-ancestor", "HEAD", ref)
    if behind.returncode != 0:
        return {}
    # One level of the plan dir and of Completed/, never recursive: a recursive
    # listing walks every archived plan's JOURNAL/ on each stop.
    listing = run_git(plan_dir, "ls-tree", "--name-only", ref, "--", "./", "Completed/")
    if listing.returncode != 0:
        logger.info("goal_ledger: cannot list %s at %s: %s", plan_dir, ref, listing.stderr.strip())
        return {}
    folders = listing.stdout.splitlines()
    result: dict[str, str] = {}
    for number in plan_numbers:
        prefix = f"{number}-"
        live = [f for f in folders if f.startswith(prefix)]
        archived = [f for f in folders if f.startswith(f"Completed/{prefix}")]
        if not live and not archived:
            continue
        # A plan whose working-tree PLAN.md differs from HEAD carries local work
        # (an uncommitted edit, or an unreadable answer): the ref does not speak for it.
        clean = run_git(
            plan_dir, "diff", "--quiet", "HEAD", "--", f"./{number}-*/{_PLAN_MD_FILENAME}"
        )
        if clean.returncode != 0:
            continue
        if live:
            state = _state_of_ref_plan(plan_dir, ref, f"{live[0]}/{_PLAN_MD_FILENAME}")
            if state == _STATE_TERMINAL:
                result[number] = state
        else:
            result[number] = _STATE_MISSING
    return result


def _state_of_ref_plan(plan_dir: Path, ref: str, relative_path: str) -> str | None:
    """Classify the PLAN.md at ``ref:./<relative_path>``; None when unreadable."""
    try:
        shown = run_git(plan_dir, "show", f"{ref}:./{relative_path}")
    except ValueError as e:
        log_and_continue(
            logger,
            e,
            reason=f"a non-UTF-8 {relative_path} at {ref} leaves the working-tree verdict standing (None)",
        )
        return None
    if shown.returncode != 0:
        logger.info("goal_ledger: cannot read %s at %s: %s", relative_path, ref, shown.stderr)
        return None
    status = PlanDoc.parse(shown.stdout).status
    if status is None:
        return None
    if status in GOAL_DROPPING_STATUSES:
        return _STATE_TERMINAL
    if status is PlanStatus.IN_PROGRESS:
        return _STATE_IN_PROGRESS
    return _STATE_OTHER


class GoalLedger:
    """Read/write access to the goal ledger file. All public methods fail open."""

    def __init__(self, path: Path) -> None:
        self._path = path

    # ── locking ────────────────────────────────────────────────────────────

    @contextmanager
    def _locked(self) -> Iterator[None]:
        """Hold an exclusive flock over the whole read-modify-write.

        Fail-open: if the lock file cannot be created or locked, proceed
        unlocked (logged) — a degraded write beats breaking the tool call.
        The file handle is closed in the finally block.
        """
        lock_path = self._path.parent / f"{self._path.name}{_LOCK_SUFFIX}"
        lock_fd: int | None = None
        locked = False
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            lock_fd = os.open(lock_path, os.O_CREAT | os.O_WRONLY, _LOCK_FILE_MODE)
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            locked = True
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason=f"a lock {lock_path} that cannot be taken lets the ledger operation proceed unlocked (fail-open); a goal-state race is a smaller harm than blocking the hook",
            )
        try:
            yield
        finally:
            if lock_fd is not None:
                if locked:
                    try:
                        fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    except OSError as e:
                        log_and_continue(
                            logger,
                            e,
                            reason=f"a failed unlock of {lock_path} is cleared when the lock descriptor is closed just after, so nothing stays held",
                        )
                os.close(lock_fd)

    # ── persistence ────────────────────────────────────────────────────────

    def _load_raw(self) -> Any:
        """Parse the raw ledger JSON (any shape); ``None`` when no ledger
        has been written yet (the existence check sits inside the try body
        below, so this branch never touches an except handler -- a missing
        file is not an error; see RV4-m3 below).

        Raises:
            LedgerUnreadable: the file exists but could not be read
                (``OSError``) or parsed (``ValueError`` -- invalid JSON, or
                a non-UTF-8 ``UnicodeDecodeError``, itself a ``ValueError``
                subclass). Every caller catches this explicitly, logs a
                WARNING naming the path and cause, and takes its own
                documented fail-open branch -- this repo's config declares
                ``daemon.strict_mode: true``, which, were it to reach the
                live daemon, would make an UNCAUGHT exception here DENY
                every PLAN.md edit with a system error instead (N24: the
                setting is currently inert and never reaches the live
                daemon, so every caller's fail-open branch is what actually
                runs).

        Shared by :meth:`entries` and every other caller needing the raw
        ``ever_recorded_sessions`` list too (RV3-n2), so code needing BOTH
        reads the file once, not twice.

        RV4-m3: the existence check runs INSIDE this try, not before it --
        ``Path.is_file()`` itself can raise (``EACCES`` on an unreadable
        parent directory, ``ENAMETOOLONG``), and a pre-check placed outside
        the try let exactly that escape as a raw, unwrapped ``OSError``.
        ``return None`` here sits in the TRY body, not an except handler,
        so it is not the shape ``audit_error_hiding.py`` flags -- only a
        ``return None`` inside an except clause is.
        """
        try:
            if not self._path.is_file():
                return None
            return json.loads(self._path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise LedgerUnreadable(f"cannot read ledger {self._path}: {e}") from e

    def entries(self) -> list[GoalLedgerEntry]:
        """Load all entries; an unreadable or corrupt ledger yields ``[]``."""
        try:
            raw = self._load_raw()
        except LedgerUnreadable as e:
            log_and_continue(
                logger,
                e,
                reason="an unreadable or corrupt ledger reads as no entries ([]), the documented fail-open contract: a broken ledger must not block the hooks that consult it",
            )
            return []
        return self._parse_entries(raw)

    def _parse_entries(self, raw: Any) -> list[GoalLedgerEntry]:
        # ``raw is None`` means _load_raw already handled (and, for a real
        # read/parse error, already logged) the failure -- a missing file is
        # the ordinary "no ledger written yet" case and must stay silent, so
        # only a SUCCESSFULLY parsed but wrongly-shaped payload warns here.
        if raw is None:
            return []
        raw_entries = raw.get(_ENTRIES_KEY) if isinstance(raw, dict) else None
        if not isinstance(raw_entries, list):
            logger.warning("goal_ledger: malformed ledger %s; treating as empty", self._path)
            return []
        parsed: list[GoalLedgerEntry] = []
        for item in raw_entries:
            entry = self._parse_entry(item)
            if entry is not None:
                parsed.append(entry)
        return parsed

    @staticmethod
    def _parse_ever_recorded(raw: Any) -> list[str]:
        """RV3-n2: the ledger-wide "ever recorded" session list from a raw
        parse. No warning on absence -- an old ledger written before this
        key existed, or a brand-new one, is not malformed.
        """
        if not isinstance(raw, dict):
            return []
        raw_sessions = raw.get(_EVER_RECORDED_KEY)
        if not isinstance(raw_sessions, list):
            return []
        return [str(s) for s in raw_sessions]

    @staticmethod
    def _parse_entry(item: Any) -> GoalLedgerEntry | None:
        if not isinstance(item, dict):
            return None
        try:
            session_id = str(item.get("session_id", ""))
            raw_sessions = item.get("sessions")
            if isinstance(raw_sessions, list) and raw_sessions:
                sessions = [str(s) for s in raw_sessions]
            elif session_id:
                # Pre-RV-M1 ledger on disk: back-fill from the single owner
                # field so an entry written before this schema change is not
                # silently treated as ownerless.
                sessions = [session_id]
            else:
                sessions = []
            # RV4-M1: a ledger entry written before primary_owner existed
            # carries no such field -- back-fill from session_id (the
            # creator, for an entry that has never since been re-emitted)
            # or else the earliest surviving owner, the closest available
            # approximation of "who originally flipped this".
            primary_owner = (
                _optional_str(item.get("primary_owner"))
                or session_id
                or (sessions[0] if sessions else None)
            )
            return GoalLedgerEntry(
                plan_number=str(item["plan_number"]),
                session_id=session_id,
                rendered_line=str(item.get("rendered_line", "")),
                emitted_at=float(item.get("emitted_at", 0.0)),
                displaced_by=_optional_str(item.get("displaced_by")),
                displaced_at=_optional_float(item.get("displaced_at")),
                retired_at=_optional_float(item.get("retired_at")),
                retired_reason=_optional_str(item.get("retired_reason")),
                sessions=sessions,
                primary_owner=primary_owner,
            )
        except (KeyError, TypeError, ValueError) as e:
            log_and_continue(
                logger,
                e,
                reason="a malformed ledger entry is skipped (None) so the other entries still load; one bad record must not discard the whole ledger",
            )
            return None

    def _save(self, entries: list[GoalLedgerEntry], ever_recorded: list[str]) -> None:
        """Atomically persist ``entries`` (pruned) and ``ever_recorded``
        (RV3-n2, defensively capped here too); failures are logged only.

        The tmp filename carries a uuid, not a pid: hook events run on
        concurrent THREADS of the one daemon process, so a pid-only suffix
        would let two writers share a tmp path and corrupt each other.
        """
        pruned = self._prune(entries)
        payload = {
            _ENTRIES_KEY: [asdict(e) for e in pruned],
            _EVER_RECORDED_KEY: ever_recorded[-_MAX_EVER_RECORDED_SESSIONS:],
        }
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            tmp_path = self._path.parent / f".{self._path.name}.{uuid.uuid4().hex}.tmp"
            # Owner-only, matching the 0600 lock file and the daemon's
            # private-state posture (v3.55.0 release code review).
            fd = os.open(tmp_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _PRIVATE_FILE_MODE)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload))
            tmp_path.replace(self._path)
        except OSError as e:
            log_and_continue(
                logger,
                e,
                reason=f"an unwritable ledger {self._path} loses this update only; the ledger is fail-open state and a goal that is not recorded is re-declared by the next injection",
            )

    @staticmethod
    def _prune(entries: list[GoalLedgerEntry]) -> list[GoalLedgerEntry]:
        """Bound the ledger: drop oldest RETIRED entries first, then oldest.

        Victims are removed by IDENTITY, never by equality — two entries with
        identical field values must not cause the wrong one to be dropped.
        """
        if len(entries) <= _MAX_ENTRIES:
            return entries
        retired_oldest_first = sorted(
            (e for e in entries if e.retired_at is not None), key=lambda e: e.emitted_at
        )
        excess = len(entries) - _MAX_ENTRIES
        victim_ids = {id(victim) for victim in retired_oldest_first[:excess]}
        keep = [e for e in entries if id(e) not in victim_ids]
        if len(keep) > _MAX_ENTRIES:
            keep = sorted(keep, key=lambda e: e.emitted_at)[-_MAX_ENTRIES:]
        return keep

    # ── reconciliation ─────────────────────────────────────────────────────

    def _reconcile(
        self, entries: list[GoalLedgerEntry], plan_dir: Path
    ) -> tuple[bool, dict[str, str]]:
        """Retire entries whose plan is terminal or gone.

        Returns ``(changed, states)`` where ``states`` maps each visited plan
        number to its computed state, so callers never re-derive it.
        """
        changed = False
        now = time.time()
        states: dict[str, str] = {}
        for entry in entries:
            if entry.plan_number not in states:
                states[entry.plan_number] = _plan_state(plan_dir, entry.plan_number)
        # The working tree may be behind the default branch: a plan it shows In
        # Progress can already be Complete or archived there (#1008).
        pending = sorted(
            {
                e.plan_number
                for e in entries
                if e.retired_at is None and states[e.plan_number] == _STATE_IN_PROGRESS
            }
        )
        if pending:
            states.update(_default_branch_plan_states(plan_dir, pending))
        for entry in entries:
            if entry.retired_at is not None:
                continue
            state = states[entry.plan_number]
            if state == _STATE_MISSING:
                entry.retired_at = now
                entry.retired_reason = RETIRED_ARCHIVED
                changed = True
            elif state == _STATE_TERMINAL:
                entry.retired_at = now
                entry.retired_reason = RETIRED_TERMINAL_STATUS
                changed = True
        return changed, states

    # ── public API ─────────────────────────────────────────────────────────

    def record_emission(
        self, session_id: str, plan_number: str, rendered_line: str, plan_dir: Path
    ) -> list[str]:
        """Record one goal emission; return plan numbers it newly displaces.

        A displaced plan is a DIFFERENT ledgered plan that is still
        ``In Progress`` and not yet marked displaced — its ``/goal`` condition
        has been overwritten while its work remains unfinished. A re-emission
        for the same plan (e.g. the new-session re-fire) refreshes the
        existing live entry rather than double-counting it.
        """
        with self._locked():
            now = time.time()
            try:
                raw = self._load_raw()
            except LedgerUnreadable as e:
                # RV4-n3: this WRITES an empty ledger back over whatever is
                # on disk (self._save below), including for a transient
                # OSError (as opposed to corrupt JSON) where the prior
                # entries and ever_recorded_sessions were otherwise intact
                # -- say so plainly, since this is the one fail-open branch
                # in this module where "proceed" also means "overwrite".
                logger.warning(
                    "goal_ledger: %s; record_emission proceeds from an empty ledger "
                    "and will OVERWRITE the unreadable file with just this one emission",
                    e,
                )
                entries: list[GoalLedgerEntry] = []
                ever_recorded: list[str] = []
            else:
                entries = self._parse_entries(raw)
                ever_recorded = self._parse_ever_recorded(raw)
            _, states = self._reconcile(entries, plan_dir)

            displaced: list[str] = []
            for entry in entries:
                if (
                    entry.plan_number != plan_number
                    and entry.retired_at is None
                    and entry.displaced_by is None
                    and states.get(entry.plan_number) == _STATE_IN_PROGRESS
                ):
                    entry.displaced_by = plan_number
                    entry.displaced_at = now
                    displaced.append(entry.plan_number)

            existing = next(
                (e for e in entries if e.plan_number == plan_number and e.retired_at is None),
                None,
            )
            if existing is not None:
                existing.session_id = session_id
                existing.rendered_line = rendered_line
                existing.emitted_at = now
                # A re-emission re-arms the /goal slot for this plan.
                existing.displaced_by = None
                existing.displaced_at = None
                # RV4-M1: primary_owner is NOT reassigned to this
                # re-emitter -- it stays whoever's record_emission call
                # created the entry below, so a later re-flip of the SAME
                # still-live entry does not silently hand pinned-owner
                # protection to someone new.
                if existing.primary_owner is None:
                    existing.primary_owner = session_id
                _add_owner(existing.sessions, session_id, primary_owner=existing.primary_owner)
            else:
                entries.append(
                    GoalLedgerEntry(
                        plan_number=plan_number,
                        session_id=session_id,
                        rendered_line=rendered_line,
                        emitted_at=now,
                        sessions=[session_id],
                        primary_owner=session_id,
                    )
                )
            if session_id:
                _add_bounded(ever_recorded, session_id, _MAX_EVER_RECORDED_SESSIONS)
            self._save(entries, ever_recorded)
        return sorted(displaced)

    def has_live_entry(self, session_id: str, plan_number: str) -> bool:
        """True when a not-yet-retired entry exists that THIS session owns.

        Read-only, no reconciliation, no lock. Review M2: a caller deciding
        whether ITS session is responsible for a plan needs an answer that
        survives a process restart -- an in-memory latch does not, since a
        fresh process starts with none. The persisted ledger does: an entry
        written before a restart is still on disk, unaffected by the
        restart, so this is the question to ask instead of any in-memory
        state.

        Review RV-M1: ownership is membership in ``sessions``, not equality
        against the single ``session_id`` field -- a session that later
        reasserted the SAME plan must not make the original flipping
        session's own membership disappear.
        """
        return any(
            e.plan_number == plan_number and session_id in e.sessions and e.retired_at is None
            for e in self.entries()
        )

    def owning_sessions(self, plan_number: str) -> list[str]:
        """Every session with a stake in this plan's goal right now.

        Review RV-M1/RV-m2: feeds a terminal-write caller that must refresh
        or clear EACH owning session's own signal, not just whichever
        session's write happened to trigger the check -- the pre-fix
        single-owner design meant a session that reasserted ownership away
        from the original flipping session left that session's own goal
        stuck forever. An entry retired a moment ago with
        ``RETIRED_TERMINAL_STATUS`` is included too (not just a still-live
        one): a concurrent reconciliation racing between this plan's
        terminal write landing on disk and this read must not silently
        suppress every owning session's retraction just because it won the
        race to reconcile first.

        RV3-M1: answers from the LIVE entry when one exists (at most one
        ever does -- ``record_emission`` only reuses a not-yet-retired
        entry, so a reopened plan appends a NEW one rather than reviving
        the old), or else the MOST RECENTLY retired terminal entry.
        ``record_emission`` appends a fresh entry every time a retired plan
        is reopened, so a plan with more than one completed lifecycle has
        several retired entries for the same ``plan_number`` -- answering
        from the first one in the list handed a reopened-and-recompleted
        plan's retraction to the ORIGINAL session instead of whoever
        actually reopened and recompleted it.
        """
        matches = [e for e in self.entries() if e.plan_number == plan_number]
        live = next((e for e in matches if e.retired_at is None), None)
        if live is not None:
            return list(live.sessions)
        retired_terminal = [e for e in matches if e.retired_reason == RETIRED_TERMINAL_STATUS]
        if not retired_terminal:
            return []
        most_recent = max(retired_terminal, key=lambda e: e.retired_at or 0.0)
        return list(most_recent.sessions)

    def is_plan_live(self, plan_number: str) -> bool:
        """True when a not-yet-retired entry exists for this plan number.

        Read-only, no reconciliation, no lock -- same posture as
        :meth:`has_live_entry`, but ownership-independent: RV3-m6's Write
        flip detector needs "has ANYONE already ledgered this plan as
        started", which git HEAD cannot answer when the flip landed on
        disk before it was committed.
        """
        return any(e.plan_number == plan_number and e.retired_at is None for e in self.entries())

    def session_has_entries(self, session_id: str) -> bool:
        """True when the ledger has EVER recorded a real emission
        (:meth:`record_emission`) for this session.

        Review M3: distinguishes a genuinely NEW session (no entries at
        all, so nothing here has told it about any goal yet) from a session
        that already went through the injection flow itself (which does not
        need re-arming — it already has its own live signal).

        RV3-n2: answered from a ledger-wide, bounded ``ever_recorded_sessions``
        set (:data:`_EVER_RECORDED_KEY`), not any per-entry field: the
        single ``session_id`` field on an entry does not mean "has ever
        recorded a session" -- ``record_emission`` OVERWRITES that field
        with whoever re-emits for the SAME plan next (so a session whose
        plan was later re-flipped by someone else would wrongly count as
        new again), and ``_prune`` can drop the entry out of the ledger
        entirely once it exceeds its cap (silently losing the record along
        with it). The durable set survives both.

        Deliberately NOT populated by :meth:`reassert_session` -- a session
        that has only ever been ADDED to another plan's ownership, without
        ever performing a real emission of its own, is not "new" in the
        sense this method exists to detect (Plan 00269's own motivating
        case: nothing here should stop it from also becoming a stakeholder
        of a second, unrelated live plan it is asked to track).
        """
        try:
            raw = self._load_raw()
        except LedgerUnreadable as e:
            log_and_continue(
                logger,
                e,
                reason="an unreadable ledger reads as the session having no entries (False), the documented fail-open contract",
            )
            return False
        return session_id in self._parse_ever_recorded(raw)

    def reassert_session(self, session_id: str, plan_number: str) -> bool:
        """Add ``session_id`` to a still-live entry's set of owning sessions.

        Review M3: restores Plan 00269's "the goal survives a session
        restart" intent for a session that resumes an already-ledgered plan
        without a real flip, WITHOUT the side effects a full
        :meth:`record_emission` would have — no displacement of any OTHER
        live plan, because none of the bookkeeping that computes
        displacement runs here at all. Returns ``True`` (and updates the
        entry) only when a not-yet-retired entry for ``plan_number`` exists;
        ``False`` means there is nothing this ledger can vouch for, and the
        caller must not treat the touch as a resumed goal.

        Review RV-M1: this is ADDITIVE, not a transfer — ``session_id`` is
        added to ``sessions`` alongside whoever already owns the entry,
        never replacing them. A transfer would break the original flipping
        session's own retraction the moment a second session touched the
        plan: ``has_live_entry``'s ownership check would stop matching it,
        so its own goal signal could never be cleared when the plan went
        terminal. The idempotent no-op here (calling this
        again for a session already in ``sessions``) is deliberate: the
        caller latches in memory to avoid the redundant write, not this
        method, which stays simple and safe to call repeatedly.
        """
        with self._locked():
            try:
                raw = self._load_raw()
            except LedgerUnreadable as e:
                log_and_continue(
                    logger,
                    e,
                    reason="an unreadable ledger leaves nothing to reassert the session onto (False); the next write recreates the ledger",
                )
                return False
            entries = self._parse_entries(raw)
            existing = next(
                (e for e in entries if e.plan_number == plan_number and e.retired_at is None),
                None,
            )
            if existing is None:
                return False
            if existing.primary_owner is None:
                existing.primary_owner = existing.session_id or session_id
            _add_owner(existing.sessions, session_id, primary_owner=existing.primary_owner)
            existing.emitted_at = time.time()
            # RV3-n2: ever_recorded is preserved UNCHANGED here -- a
            # reassertion is deliberately not a "real emission" (see
            # session_has_entries).
            self._save(entries, self._parse_ever_recorded(raw))
        return True

    def add_owners(self, sessions: list[str], plan_numbers: list[str]) -> bool:
        """Batched :meth:`reassert_session` (RV5-m4): register EVERY session
        in ``sessions`` as an owner of EVERY still-live entry named in
        ``plan_numbers``, under ONE lock and ONE save.

        ``_maybe_refresh_on_retirement``'s fan-out writes each refreshed
        owner's own combined text naming every OTHER live plan too (RV3-m3's
        own invariant for the flip path, :meth:`_write_combined_signal`'s
        ``_extend_ownership``); without this, a session refreshed there for
        plan A, whose text also names live plan B, was never made an owner
        of B, so B's own later completion left it stale, still naming a
        plan long since retired. Doing this as ``len(sessions) *
        len(plan_numbers)`` individual :meth:`reassert_session` calls would
        each take and release the lock separately -- RV3-m5's cost concern,
        the reason this is one batched mutation instead.

        A session already in an entry's ``sessions`` is left untouched (no
        redundant write); an entry with no live match for ``plan_numbers``,
        or a caller passing either list empty, is a no-op.

        Returns ``True`` when the batched write happened, ``False`` for
        every no-op path -- including an unreadable ledger, which is
        deliberately fail-open (logged, not raised) like its siblings
        :meth:`reassert_session` and :meth:`session_has_entries`. ``False``
        is an explicit sentinel so this reads as "nothing changed", never
        as "the exception was swallowed" -- a bare ``return`` here would be
        indistinguishable from every other no-op path.
        """
        if not sessions or not plan_numbers:
            return False
        wanted = set(plan_numbers)
        with self._locked():
            try:
                raw = self._load_raw()
            except LedgerUnreadable as e:
                log_and_continue(
                    logger,
                    e,
                    reason="an unreadable ledger leaves nothing to add owners onto (False); the owners are not recorded and the next declaration records them",
                )
                return False
            entries = self._parse_entries(raw)
            changed = False
            now = time.time()
            for entry in entries:
                if entry.retired_at is not None or entry.plan_number not in wanted:
                    continue
                if entry.primary_owner is None:
                    entry.primary_owner = entry.session_id
                added_here = False
                for session_id in sessions:
                    if session_id in entry.sessions:
                        continue
                    _add_owner(entry.sessions, session_id, primary_owner=entry.primary_owner)
                    added_here = True
                if added_here:
                    entry.emitted_at = now
                    changed = True
            if changed:
                self._save(entries, self._parse_ever_recorded(raw))
            return changed

    def live_plan_numbers(self, plan_dir: Path) -> list[str]:
        """Return ledgered plans still ``In Progress``; persists retirements.

        Displaced-but-unfinished plans ARE included — they are exactly the
        goals the single ``/goal`` slot has forgotten and the Stop handler
        must still defend.
        """
        with self._locked():
            try:
                raw = self._load_raw()
            except LedgerUnreadable as e:
                log_and_continue(
                    logger,
                    e,
                    reason="an unreadable ledger reads as no live plans ([]), the documented fail-open contract",
                )
                return []
            entries = self._parse_entries(raw)
            changed, states = self._reconcile(entries, plan_dir)
            if changed:
                self._save(entries, self._parse_ever_recorded(raw))
        live = {
            e.plan_number
            for e in entries
            if e.retired_at is None and states.get(e.plan_number) == _STATE_IN_PROGRESS
        }
        return sorted(live)

    def live_plan_refs(self, plan_dir: Path) -> list[LivePlanRef]:
        """Like :meth:`live_plan_numbers`, resolved with folder + PLAN.md text.

        A live plan number whose folder/PLAN.md cannot be re-read (deleted
        between reconciliation and this call, permission error) is skipped
        rather than raising — the caller renders a combined signal from
        whatever it CAN resolve; a single unreadable plan must not blank
        out every other still-live plan's goal.
        """
        refs: list[LivePlanRef] = []
        for plan_number in self.live_plan_numbers(plan_dir):
            found = _find_plan_md_text(plan_dir, plan_number)
            if found is None:
                continue
            folder, text = found
            refs.append(LivePlanRef(plan_number=plan_number, plan_folder=folder, plan_text=text))
        return refs
