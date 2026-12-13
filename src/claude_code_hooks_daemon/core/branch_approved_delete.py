"""A verified human approval deletes one unmerged published remote branch (Plan 00665 A6, O4).

Today ``delete-branch --remote-only`` accepts a merged proof or a no-value verdict. This is
the third route, for a branch published by accident whose content survives on another
remote branch. The owner's ruling, every clause enforced here:

- The approver is a human the team configuration declares, verified on the bus by the
  same ``verify`` check ``human_approval_check`` uses (:func:`bus_verifier` wraps its
  verifier; trust is never re-implemented). A peer's or an agent's line never counts.
- One approval covers one remote, one branch and one FULL 40-hex tip. The human's line
  says :func:`approval_statement`; the bus reports the line's body hash, which must be
  the hash of exactly that statement, so no line text is ever kept.
- It is used once: the event id is recorded in a ledger under the daemon's untracked
  state before the delete runs, and a second use is refused.
- It lapses if the tip moves: the delete is leased on that tip
  (:func:`push_leased_deletes`).
- It creates no ref: no backup branch, tag, archive or restore line.
- It is refused unless another remote branch, confirmed on the live remote, holds the tip.
  A tag never counts.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core.branch_cleanup import push_leased_deletes
from claude_code_hooks_daemon.core.remote_branch_proof import (
    REMOTES_PREFIX,
    live_remote_listing,
    named_ref_problem,
    surviving_holder_of,
)
from claude_code_hooks_daemon.utils.git_repo import run_git
from claude_code_hooks_daemon.utils.human_approval import (
    DEFAULT_VERIFIER,
    QUESTIONS_ROOM,
    ActClass,
    ApprovalCite,
    CiteLedger,
    LedgerOutcome,
    VerifiedLine,
    Verifier,
    VerifyFailure,
)
from claude_code_hooks_daemon.utils.teamchat_seat import SessionSignals, normalise_name

#: The one-use record, under the daemon's untracked state directory.
LEDGER_FILE_NAME: Final[str] = "approved-remote-deletes.json"

FULL_SHA: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}")

#: ``(cite, statement digest) -> None`` when a declared human posted that statement, else why not.
Verify = Callable[[ApprovalCite, str], str | None]


class ApprovalRefusedError(Exception):
    """The approval does not authorise this delete; nothing was deleted."""


@dataclass(frozen=True)
class ApprovedRemoval:
    """A remote branch the approval deleted: where, which, at what tip, held by whom."""

    remote: str
    name: str
    tip: str
    holder: str


def approval_statement(remote: str, name: str, tip: str) -> str:
    """The exact text the human posts: one remote, one branch, one full tip."""
    return f"approve-delete {remote} {name} {tip}"


def statement_digest(statement: str) -> str:
    """The ``body_sha256`` the bus reports for a line whose body is ``statement``."""
    return hashlib.sha256(statement.encode("utf-8")).hexdigest()


def approval_ledger(directory: Path) -> CiteLedger:
    """The use-once ledger kept in ``directory`` (the daemon's untracked state)."""
    return CiteLedger(lambda: directory / LEDGER_FILE_NAME)


def bus_verifier(signals: SessionSignals, verifier: Verifier = DEFAULT_VERIFIER) -> Verify:
    """The :data:`Verify` that asks the bus, through ``human_approval_check``'s own verifier."""

    def verify(cite: ApprovalCite, digest: str) -> str | None:
        answer = verifier(signals, cite)
        if isinstance(answer, VerifyFailure):
            return answer.reason
        if not isinstance(answer, VerifiedLine):
            return "the bus answer could not be read"
        if normalise_name(answer.team) != normalise_name(cite.team) or (
            answer.event_id != cite.event_id
        ):
            return "the bus answer names another team or line"
        if answer.room != QUESTIONS_ROOM:
            return "the cited line is not in the team's questions room"
        if answer.declared_human is not True:
            return "the cited line was not sent by a declared human of the team"
        if answer.body_sha256 != digest:
            return (
                "the cited line does not say this remote, branch and full tip "
                "(`approve-delete <remote> <branch> <40-hex tip>`)"
            )
        return None

    return verify


def _refuse(text: str) -> ApprovalRefusedError:
    return ApprovalRefusedError(text)


def _tracking_tip(repo: Path, remote: str, name: str) -> str | None:
    result = run_git(
        repo,
        "rev-parse",
        "--verify",
        "--quiet",
        f"{REMOTES_PREFIX}{remote}/{name}^{{commit}}",
        timeout=Timeout.GIT_CONTEXT,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def delete_approved_unmerged(
    repo: Path,
    config: BranchesConfig,
    default: str,
    name: str,
    *,
    tip: str,
    cite: ApprovalCite,
    verify: Verify,
    ledger: CiteLedger,
) -> ApprovedRemoval:
    """Delete remote branch ``name`` at ``tip`` on a verified human approval, or refuse.

    Raises:
        ApprovalRefusedError: with the reason; nothing was deleted.
    """
    remote = config.remote
    if not FULL_SHA.fullmatch(tip):
        raise _refuse("the approval names a tip that is not a full 40-hex SHA")
    problem = named_ref_problem(remote, name, default, config)
    if problem is not None:
        raise _refuse(problem)
    if ledger.used(cite, frozenset({ActClass.DELETE})) is not LedgerOutcome.UNUSED:
        raise _refuse("this approval was already used (or the use record cannot be read)")
    reason = verify(cite, statement_digest(approval_statement(remote, name, tip)))
    if reason is not None:
        raise _refuse(f"the approval is not verified: {reason}")
    if _tracking_tip(repo, remote, name) != tip:
        raise _refuse(
            f"`{remote}/{name}` is not at the approved tip here; run `git fetch {remote}` "
            "and ask again for the tip it holds"
        )
    held = surviving_holder_of(repo, remote, name, tip)
    if held is None:
        raise _refuse(f"no other remote branch holds its tip, so deleting `{name}` would lose it")
    holder, holder_sha = held
    live, failures = live_remote_listing(repo, remote, [name, holder])
    if live.get(name) != tip:
        raise _refuse(
            f"`{name}` is not at the approved tip on {remote} now"
            f"{(' (' + '; '.join(failures) + ')') if failures else ''}"
        )
    if live.get(holder) != holder_sha:
        raise _refuse(
            f"`{holder}` no longer holds the tip on {remote}; run `git fetch {remote}` and retry"
        )
    consumed = ledger.consume(cite, frozenset({ActClass.DELETE}))
    if consumed is not LedgerOutcome.CONSUMED:
        raise _refuse("this approval was already used (or the use record cannot be written)")
    gone, refusals = push_leased_deletes(repo, remote, {name: tip})
    if name not in gone:
        raise _refuse("; ".join(refusals) or f"git refused the delete of `{name}`")
    return ApprovedRemoval(remote, name, tip, holder)
