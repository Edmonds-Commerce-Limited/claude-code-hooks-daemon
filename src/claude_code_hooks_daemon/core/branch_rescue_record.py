"""The record a rescue creation leaves, and the read of the rescues still standing (#821).

A rescue is a branch created only to put existing work under a ref. The record is bound
to the branch's tip at creation: it stands while the branch is still at that tip and
younger than ``branches.rescue.max_age_hours``. A new commit moves the tip and ends it;
the branch then counts as open work like any other. The record lives in git config
(local to the clone, like a park record) and the proof that admitted it is also appended
to the removal ledger, so a rescue is auditable beside the removals.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_config_write import (
    GitConfigLockError,
    run_git_config_write,
)
from claude_code_hooks_daemon.utils.git_repo import run_git

logger = logging.getLogger(__name__)

_SHA_KEY: Final[str] = "hooksDaemonRescued"
_AT_KEY: Final[str] = "hooksDaemonRescuedAt"
_KIND_KEY: Final[str] = "hooksDaemonRescuedKind"
_PROOF_KEY: Final[str] = "hooksDaemonRescuedProof"
_KEYS: Final[tuple[str, ...]] = (_SHA_KEY, _AT_KEY, _KIND_KEY, _PROOF_KEY)
_PROOF_SEPARATOR: Final[str] = " | "
_CONFIG_KEY_ABSENT: Final[int] = 1
_SECONDS_PER_HOUR: Final[float] = 3600.0


class RescueKind(StrEnum):
    """Which proof admitted the rescue."""

    #: A commit no ref holds, kept only by a reflog or a detached HEAD, with unlanded work.
    COMMIT = "commit"
    #: Tracked or staged changes in a detached linked worktree, created at its HEAD.
    STAGED = "staged"


@dataclass(frozen=True)
class RescueProof:
    """A creation the daemon proved to be a rescue: the commit it holds and the checks passed."""

    kind: RescueKind
    commit: str
    checks: tuple[str, ...]

    @property
    def summary(self) -> str:
        """The proof as one line, as the record and the ledger carry it."""
        return _PROOF_SEPARATOR.join(self.checks)


@dataclass(frozen=True)
class RescueRecord:
    """A recorded rescue: the branch tip it is bound to, when, which case and its proof."""

    sha: str
    at: float
    kind: RescueKind
    proof: str


class RescueRecordError(Exception):
    """The rescue record could not be written; the creation is not admitted as a rescue."""


def read_rescue_records(repo: Path) -> dict[str, RescueRecord]:
    """Every complete rescue record in ``repo``, by branch name; an unreadable one is left out.

    An unreadable record is not a rescue: the branch is then counted like any other, never
    laxer than the record it could not read.
    """
    records = read_rescue_records_or_none(repo)
    return {} if records is None else records


def read_rescue_records_or_none(repo: Path) -> dict[str, RescueRecord] | None:
    """The rescue records, or None when git could not read them.

    A count that must not come out low (the staged cap) reads this: no records read is
    not the same answer as no records.
    """
    leaves = "|".join(key.lower() for key in _KEYS)
    result = run_git(repo, "config", "-z", "--get-regexp", rf"^branch\..+\.({leaves})$")
    if result.returncode == _CONFIG_KEY_ABSENT:
        return {}
    if result.returncode != 0:
        logger.warning("rescue records could not be read: %s", result.stderr.strip())
        return None
    fields: dict[str, dict[str, str]] = {}
    # `-z` ends every entry in a NUL, so the split leaves an empty tail that is no entry.
    for entry in filter(None, result.stdout.split("\0")):
        key, _sep, value = entry.partition("\n")
        name, _dot, leaf = key[len("branch.") :].rpartition(".")
        fields.setdefault(name, {})[leaf] = value
    records: dict[str, RescueRecord] = {}
    for name, found in fields.items():
        try:
            records[name] = RescueRecord(
                sha=found[_SHA_KEY.lower()],
                at=float(int(found[_AT_KEY.lower()])),
                kind=RescueKind(found[_KIND_KEY.lower()]),
                proof=found[_PROOF_KEY.lower()],
            )
        except (KeyError, ValueError) as exc:
            log_and_continue(
                logger,
                exc,
                reason=f"rescue record of {name} is incomplete, so the branch is counted normally",
            )
    return records


def record_rescue(
    repo: Path,
    name: str,
    proof: RescueProof,
    config: BranchesConfig,
    *,
    now: float | None = None,
) -> None:
    """Record ``name`` as a rescue at ``proof.commit`` and append the proof to the ledger.

    Raises:
        RescueRecordError: the git config record could not be written.
    """
    moment = time.time() if now is None else now
    values = {
        _SHA_KEY: proof.commit,
        _AT_KEY: str(int(moment)),
        _KIND_KEY: proof.kind.value,
        _PROOF_KEY: proof.summary,
    }
    for key, value in values.items():
        try:
            result = run_git_config_write(repo, f"branch.{name}.{key}", value)
        except GitConfigLockError as exc:
            raise RescueRecordError(str(exc)) from exc
        if result.returncode != 0:
            raise RescueRecordError(f"git config failed: {result.stderr.strip()}")
    # Imported here, not at module level: the ledger module is large and handler discovery
    # (which imports this one through the creation guard) must not load it.
    from claude_code_hooks_daemon.core.branch_reject import (
        LedgerRescue,
        RejectError,
        append_rescue,
        main_checkout,
    )

    try:
        ledger = main_checkout(repo) / config.reject.ledger_path
        append_rescue(
            ledger,
            LedgerRescue(
                branch=name,
                tip=proof.commit,
                kind=proof.kind.value,
                proof=proof.summary,
                rescued_at=moment,
            ),
        )
    except RejectError as exc:
        # The git config record already stands and is the authority on the rescue; a
        # ledger that cannot be written leaves the audit line missing, which is logged.
        log_and_continue(
            logger,
            exc,
            reason=f"the rescue of {name} could not be appended to the ledger",
            level=logging.WARNING,
        )


def expired(record: RescueRecord, config: BranchesConfig, now: float) -> bool:
    """True when the rescue has stood longer than ``branches.rescue.max_age_hours``."""
    return now - record.at >= config.rescue.max_age_hours * _SECONDS_PER_HOUR


def is_standing(
    record: RescueRecord | None, tip: str | None, config: BranchesConfig, now: float
) -> bool:
    """The one rule for a standing rescue: the branch is still at the recorded tip, in window.

    The creation guard's pools and the inventory behind the stop guard, the sweep and the
    preflight all ask this, so they cannot disagree about what is in no pool.
    """
    return (
        record is not None
        and tip is not None
        and tip == record.sha
        and not expired(record, config, now)
    )
