"""A verified human approval deletes one unmerged published remote branch (Plan 00665 A6, O4).

Today ``delete-branch --remote-only`` accepts a merged proof or a no-value verdict. This is
the third route, for a branch published by accident whose content survives on another
remote branch. The owner's ruling, every clause enforced here:

- The approver is a human the team configuration declares, verified on the bus by the
  same ``verify`` check ``human_approval_check`` uses (the line comes from its
  verifier; trust is never re-implemented). A peer's or an agent's line never counts.
- One approval covers one remote, one branch and one FULL 40-hex tip. Two shapes name them:
  a reply ``delete <branch>`` or one of :data:`AGREEMENT_REPLIES` (``yes``...) in a
  questions-room thread whose headline names the remote, the branch and the tip
  (:func:`parse_headline`, read from the headline ``teamchat verify`` returns), or a top-level post
  ``approve-delete <remote> <branch> <tip>`` (:func:`approval_statement`). Neither text
  is kept: the bus reports a hash of the line, and that is what is compared.
- It is used once: the event id is recorded in a ledger shared by every worktree of the
  repository before the delete runs, and a second use is refused.
- It lapses if the tip moves: the delete is leased on that tip (:func:`push_leased_deletes`).
- It creates no ref: no backup branch, tag, archive or restore line.
- It needs no holder: the approval naming the exact branch and tip, plus the conditional
  delete on that exact tip, is the proof. An approval that names no full tip is refused.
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
from claude_code_hooks_daemon.core.branch_delete_decision import (
    live_heads,
    live_read_run,
    standard_refusals,
)
from claude_code_hooks_daemon.core.branch_delete_exec import push_leased_deletes
from claude_code_hooks_daemon.core.remote_branch_proof import (
    REMOTES_PREFIX,
    named_ref_problem,
    proof_listing_timeout,
    unmerged_line_problem,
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
    reply_digest_of,
)
from claude_code_hooks_daemon.utils.teamchat_seat import SessionSignals, normalise_name

#: The one-use record, under the daemon's untracked state directory.
LEDGER_FILE_NAME: Final[str] = "approved-remote-deletes.json"

FULL_SHA: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{40}")
_HEX_TOKEN: Final[re.Pattern[str]] = re.compile(r"[0-9a-fA-F]{40}")
_REF_TOKEN: Final[re.Pattern[str]] = re.compile(r"[A-Za-z0-9._+@-]+/[A-Za-z0-9._/+@-]+")
_TOKEN_EDGE: Final[str] = ".,;:!?()[]'\"`"
#: Marks around a whole reply that say nothing about it (#860). Never ``?``: that one doubts.
_REPLY_EDGE: Final[str] = " \t\r\n.,!'\"`"
#: Replies that agree to the act a thread headline names (#937). A closed list, compared
#: whole after trimming and case-folding: any other wording, qualified or not, is refused.
AGREEMENT_REPLIES: Final[tuple[str, ...]] = ("yes", "approve", "approved", "go ahead")
#: The only headline an agreement reply approves: the delete question, nothing around it.
_CANONICAL_HEADLINE: Final[re.Pattern[str]] = re.compile(
    r"(?i:delete) [A-Za-z0-9._+@-]+/[A-Za-z0-9._/+@-]+ at [0-9a-fA-F]{40}[?.]?"
)

#: ``cite -> the bus's answer about that line``. Must never raise.
ReadLine = Callable[[ApprovalCite], "VerifiedLine | VerifyFailure"]


class ApprovalRefusedError(Exception):
    """The approval does not authorise this delete; nothing was deleted."""


@dataclass(frozen=True)
class ApprovedRemoval:
    """A remote branch the approval deleted: where, which, at what tip."""

    remote: str
    name: str
    tip: str


def approval_statement(remote: str, name: str, tip: str) -> str:
    """The text of a top-level approval post: one remote, one branch, one full tip."""
    return f"approve-delete {remote} {name} {tip}"


def statement_digest(statement: str) -> str:
    """The ``body_sha256`` the bus reports for a line whose body is ``statement``."""
    return hashlib.sha256(statement.encode("utf-8")).hexdigest()


def parse_headline(headline: str) -> tuple[str, str, str] | None:
    """``(remote, branch, tip)`` a thread headline names, or None unless it names exactly one.

    Whitespace-separated words, with surrounding punctuation trimmed: exactly one
    ``<remote>/<branch>`` word and exactly one 40-hex word. Zero or several of either
    is None, so a headline never leaves a choice between candidates.
    """
    words = [word.strip(_TOKEN_EDGE) for word in headline.split()]
    tips = {word.lower() for word in words if _HEX_TOKEN.fullmatch(word)}
    refs = {word for word in words if _REF_TOKEN.fullmatch(word) and not _HEX_TOKEN.fullmatch(word)}
    if len(tips) != 1 or len(refs) != 1:
        return None
    remote, _, name = next(iter(refs)).partition("/")
    return remote, name, next(iter(tips))


def approval_ledger(directory: Path) -> CiteLedger:
    """The use-once ledger kept in ``directory``."""
    return CiteLedger(lambda: directory / LEDGER_FILE_NAME)


def shared_ledger_directory(repo: Path) -> Path:
    """The one directory every worktree of ``repo`` keeps the ledger in: the main checkout's.

    Resolved from git's common directory, so a linked worktree and the main checkout
    agree, and an approval consumed from one is refused from the other.
    """
    from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir

    result = run_git(
        repo, "rev-parse", "--path-format=absolute", "--git-common-dir", timeout=Timeout.GIT_CONTEXT
    )
    common = result.stdout.strip()
    if result.returncode != 0 or not common:
        raise ApprovalRefusedError("the repository's shared git directory cannot be read")
    common_dir = Path(common)
    return get_untracked_dir(common_dir.parent if common_dir.name == ".git" else common_dir)


def bus_reader(signals: SessionSignals, verifier: Verifier = DEFAULT_VERIFIER) -> ReadLine:
    """The :data:`ReadLine` that asks the bus through ``human_approval_check``'s own verifier."""

    def read(cite: ApprovalCite) -> VerifiedLine | VerifyFailure:
        return verifier(signals, cite)

    return read


def approved_tip(
    answer: object, cite: ApprovalCite, remote: str, name: str, claimed_tip: str | None
) -> tuple[str, ApprovalCite]:
    """The full tip a verified line approves for ``remote``/``name``, and its use-once key.

    The key is the line's own cite for a top-level post, and the question thread
    (:func:`thread_cite`) for a reply, so two replies in one thread are one approval.

    Raises:
        ApprovalRefusedError: unless a declared human's line, in the cited team's
            questions room, names exactly this remote, branch and tip in one of the
            two accepted shapes. ``claimed_tip`` (``--tip``), when given, must match.
    """
    if isinstance(answer, VerifyFailure):
        raise ApprovalRefusedError(f"the approval is not verified: {answer.reason}")
    if not isinstance(answer, VerifiedLine):
        raise ApprovalRefusedError("the approval is not verified: the bus answer cannot be read")
    if normalise_name(answer.team) != normalise_name(cite.team) or answer.event_id != cite.event_id:
        raise ApprovalRefusedError("the bus answer names another team or line")
    if answer.room != QUESTIONS_ROOM:
        raise ApprovalRefusedError("the cited line is not in the team's questions room")
    if answer.declared_human is not True:
        raise ApprovalRefusedError("the cited line was not sent by a declared human of the team")
    tip = _thread_tip(answer, remote, name) if answer.question else _post_tip(answer, remote, name)
    if claimed_tip is not None and claimed_tip != tip:
        raise ApprovalRefusedError("--tip is not the tip the approval names")
    return tip, thread_cite(cite, answer.question) if answer.question else cite


def thread_cite(cite: ApprovalCite, question: str) -> ApprovalCite:
    """The use-once key of question ``question`` in ``cite``'s team."""
    return ApprovalCite(cite.team, f"thread:{question}")


def _post_tip(answer: VerifiedLine, remote: str, name: str) -> str:
    """The tip a top-level ``approve-delete <remote> <branch> <tip>`` post names.

    The text must hash to the bus's ``body_sha256``, say exactly this remote and branch,
    and carry a full 40-hex tip.
    """
    if statement_digest(answer.text) != answer.body_sha256:
        raise ApprovalRefusedError("the cited line's text does not match its recorded hash")
    words = answer.text.split(" ")
    if len(words) != 4 or words[:3] != ["approve-delete", remote, name]:
        raise ApprovalRefusedError(
            f"the cited line does not say `approve-delete {remote} {name} <40-hex tip>`"
        )
    if not FULL_SHA.fullmatch(words[3]):
        raise ApprovalRefusedError("the approval names a tip that is not a full 40-hex SHA")
    return words[3]


def _thread_tip(answer: VerifiedLine, remote: str, name: str) -> str:
    """The tip named by the headline of the thread a ``delete <branch>`` reply answers."""
    if statement_digest(answer.text) != answer.body_sha256:
        raise ApprovalRefusedError("the cited line's text does not match its recorded hash")
    named = parse_headline(answer.headline)
    if named is None:
        # teamchat verify returns the headline the question was asked with, so a later
        # retitle is not seen: say what was read and the form to re-ask in (#937).
        raise ApprovalRefusedError(
            "the thread headline must name exactly one remote/branch and one full 40-hex tip; "
            f"teamchat verify returns {answer.headline!r} (the headline as first asked, not a "
            f"retitle). Ask a new question headed `Delete {remote}/{name} at <40-hex tip>`"
        )
    headline_remote, headline_name, tip = named
    if (headline_remote, headline_name) != (remote, name):
        raise ApprovalRefusedError(
            f"the thread headline names `{headline_remote}/{headline_name}`, "
            f"not `{remote}/{name}`"
        )
    if answer.reply_digest != reply_digest_of(answer.text):
        raise ApprovalRefusedError("the cited line's text does not match its recorded hash")
    reply = answer.text.strip(_REPLY_EDGE).casefold()
    if reply == f"delete {name}".casefold():
        return tip
    accepted = (*AGREEMENT_REPLIES, f"delete {name}")
    if reply not in AGREEMENT_REPLIES:
        allowed = ", ".join(f"`{reply}`" for reply in accepted)
        raise ApprovalRefusedError(f"the reply must be exactly one of {allowed}")
    # A bare agreement carries no verb of its own, so the headline must be the delete
    # question itself: "Keep origin/x at <tip>?" answered "yes" deletes nothing.
    if not _CANONICAL_HEADLINE.fullmatch(answer.headline.strip()):
        raise ApprovalRefusedError(
            f"a `yes`-style reply approves only a thread headed exactly "
            f"`Delete {remote}/{name} at <40-hex tip>`; teamchat verify returns "
            f"{answer.headline!r}. Reply `delete {name}`, or ask a new question in that form"
        )
    return tip


def approval_question(repo: Path, config: BranchesConfig, default: str, name: str) -> str | None:
    """How to ask a human for this delete so that the first answer counts.

    None for a branch no approval deletes, and for one with no tip here.
    """
    remote = config.remote
    tip = _tracking_tip(repo, remote, name)
    if tip is None or named_ref_problem(remote, name, default, config) is not None:
        return None
    return (
        f"To ask a human instead, head a question `Delete {remote}/{name} at {tip}?` and end it "
        f"with the line `Answer with exactly: yes, or delete {name}`"
    )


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
    tip: str | None,
    cite: ApprovalCite,
    read_line: ReadLine,
    ledger: CiteLedger,
) -> ApprovedRemoval:
    """Delete remote branch ``name`` on a verified human approval, or refuse.

    ``tip`` is the ``--tip`` the caller claims; it is required for a top-level
    ``approve-delete`` post and optional for a thread reply (the headline names it).

    Raises:
        ApprovalRefusedError: with the reason; nothing was deleted.
    """
    remote = config.remote
    problem = named_ref_problem(remote, name, default, config)
    if problem is not None:
        raise ApprovalRefusedError(problem)
    for keep_rule in standard_refusals(repo, remote=remote):
        kept = keep_rule(name)
        if kept is not None:
            raise ApprovalRefusedError(kept)
    tip, key = approved_tip(read_line(cite), cite, remote, name, tip)
    if ledger.used(key, frozenset({ActClass.DELETE})) is not LedgerOutcome.UNUSED:
        raise ApprovalRefusedError(
            "this approval was already used (or the use record cannot be read)"
        )
    if not FULL_SHA.fullmatch(tip):
        raise ApprovalRefusedError("the approval names a tip that is not a full 40-hex SHA")
    if _tracking_tip(repo, remote, name) != tip:
        raise ApprovalRefusedError(
            f"`{remote}/{name}` is not at the approved tip here; run `git fetch {remote}` "
            "and ask again for the tip it holds"
        )
    # One live read of the remote serves both the tip check and the line's merged proof
    # (a release or integration line is kept until the LIVE default holds it).
    with live_read_run():
        live = live_heads(repo, remote, timeout=proof_listing_timeout())
        if live is None or live.get(name) != tip:
            raise ApprovalRefusedError(
                f"`{name}` is not at the approved tip on {remote} now"
                f"{' (the remote could not be read live)' if live is None else ''}"
            )
        unmerged = unmerged_line_problem(repo, remote, name, tip, default, config)
    if unmerged is not None:
        raise ApprovalRefusedError(unmerged)
    consumed = ledger.consume(key, frozenset({ActClass.DELETE}))
    if consumed is not LedgerOutcome.CONSUMED:
        raise ApprovalRefusedError(
            "this approval was already used (or the use record cannot be written)"
        )
    gone, refusals = push_leased_deletes(repo, remote, {name: tip})
    if name not in gone:
        raise ApprovalRefusedError("; ".join(refusals) or f"git refused the delete of `{name}`")
    return ApprovedRemoval(remote, name, tip)
