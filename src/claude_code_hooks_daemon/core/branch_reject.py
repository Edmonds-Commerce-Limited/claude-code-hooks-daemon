"""The removal route's pure core, the defender vote (vote 2) (Plan 00620, DESIGN.md).

An ``unproven`` branch is never deleted on an agent's word. This route lets one go
only on a verdict written by a separate, at-least-Opus reviewer agent (judging every
unique commit and content-unique path), bound to the tip it judged. The guard keeps
no recovery copy: the votes, the tip-bound lease and the ledger line (branch, tip,
verdicts, the requester's reasons) are the record (Plan 00637 Phase 4, D8).

This module answers questions and writes the records; it grants nothing. It holds:

- the inventory a reviewer judges and the guard recomputes (:func:`compute_inventory`);
- the state store of requests, dispatch bindings, verdicts and keeps (:class:`RejectStore`);
- verdict validation (:func:`verdict_problems`, :func:`verdict_set_problems`), where an
  empty list is the only pass and every failure to read is a problem, never a pass;
- which vote a request dispatches, vote 2 (the defender) or vote 3 (the decider), from
  the verdicts on the tip and the unresolved review attempts (:func:`plan_vote`,
  :func:`unresolved_attempts`);
- the append-only removal ledger (:func:`append_ledger`, :func:`read_ledger`).

Slice 2 wires it into ``delete-branch`` (via :class:`RejectRoute`), the
``branch-reject`` CLI, the dispatch gate and the SubagentStop recorder.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
import secrets
import unicodedata
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchRejectConfig
from claude_code_hooks_daemon.constants.branch_guard import REASONS_ARGUMENT
from claude_code_hooks_daemon.constants.timeout import Timeout
from claude_code_hooks_daemon.core import worktree_vote
from claude_code_hooks_daemon.core.branch_block import BranchBlockError, Lookups
from claude_code_hooks_daemon.core.branch_keep import (
    CITED_PLAN,
    BranchKeepError,
    CompletionKeep,
    citation_target,
    cite_completion,
    completion_due,
    completion_ended,
    completion_lapsed,
    extend_completion,
)
from claude_code_hooks_daemon.core.branch_keep import (
    completion_days as completion_days,  # re-export: callers name it here
)
from claude_code_hooks_daemon.core.branch_park import empty_top_run
from claude_code_hooks_daemon.core.branch_records import branch_identities, identity
from claude_code_hooks_daemon.core.branch_reject_markers import (
    DECIDER_AGENT_TYPE,
    REVIEW_AGENT_TYPES,
    prompt_nonce,
)
from claude_code_hooks_daemon.core.branch_reject_markers import (
    PROMPT_MARKER as PROMPT_MARKER,  # re-export: callers name it here
)
from claude_code_hooks_daemon.core.branch_reject_markers import (
    REVIEWER_AGENT_TYPE as REVIEWER_AGENT_TYPE,  # re-export: callers name it here
)
from claude_code_hooks_daemon.core.branch_reject_markers import (
    STORE_MARKER as STORE_MARKER,  # re-export: callers name it here
)
from claude_code_hooks_daemon.core.branch_reject_markers import (
    is_reviewer_dispatch as is_reviewer_dispatch,  # re-export: callers name it here
)
from claude_code_hooks_daemon.core.upstream_held import UpstreamHold, lost_hold, upstream_holds
from claude_code_hooks_daemon.core.vote_listing import (
    Listing,
    listing_for,
    listing_problem,
    numbers,
)
from claude_code_hooks_daemon.core.worktree_snapshot import SnapshotError
from claude_code_hooks_daemon.utils.git_repo import branch_ref, run_git
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from claude_code_hooks_daemon.utils.load_scaling import scaled_timeout
from claude_code_hooks_daemon.utils.model_fallback_records import parse_fallback_payload
from claude_code_hooks_daemon.utils.model_tiers import OPUS, family_rank, resolve_model_family
from claude_code_hooks_daemon.utils.transcript_tail import SYNTHETIC_MODEL

#: The tier ``delete-branch`` reports for a removal this route made: the votes, not a
#: recovery copy, are what justify it (Plan 00637 Phase 4, D8).
TIER_REJECTED_VOTED = "rejected-voted"

#: The longest requester's reasons text a request stores (Plan 00637 Phase 4, D1).
MAX_REASONS_CHARS = 1000

#: Vote 2's two answers (Plan 00637 Phase 4, D2): the defender CONCEDES it can make no
#: case for keeping the work, or argues KEEP.
DECISION_CONCEDE = "concede"
DECISION_KEEP = "keep"
DECISIONS = frozenset({DECISION_CONCEDE, DECISION_KEEP})

#: Vote 3's two answers (Plan 00637 Phase 4, D4): the decider REMOVES the branch, or
#: sends it to COMPLETION. Either is final for that tip.
DECISION_REMOVE = "remove"
DECISION_COMPLETE = "complete"
DECIDER_DECISIONS = frozenset({DECISION_REMOVE, DECISION_COMPLETE})

#: Which vote a request and its verdict are: vote 2 (the defender) or vote 3 (the
#: decider). Vote 1 is the requester's reasons, carried on every request.
VOTE_DEFEND = 2
VOTE_DECIDE = 3
VOTES = frozenset({VOTE_DEFEND, VOTE_DECIDE})
_VOTE_KEY = "vote"
#: The inventory field for what another remote holds; absent when nothing was left out.
_HELD_KEY = "held"
#: The request field for the sha256 of its inventory file; absent when it has none.
_LISTING_KEY = "listing_sha256"

KIND_COMMIT = "commit"
KIND_PATH = "path"
KINDS = frozenset({KIND_COMMIT, KIND_PATH})

CITE_COMMIT = "commit:"
CITE_PATH = "path:"

SCHEMA_VERSION = 1

#: The ``outcome`` of a ledger line recording that git refused an appended removal.
OUTCOME_GIT_REFUSED = "git-refused"
#: The ``outcome`` of a ledger line recording a rescue creation (#821): no removal, no verdict.
OUTCOME_RESCUED = "rescued"

_ID = re.compile(r"[0-9a-f]{32}")
_SHA256 = re.compile(r"[0-9a-f]{64}")
_OBJECT = re.compile(r"[0-9a-f]{7,64}")
_ID_BYTES = 16
_SECONDS_PER_HOUR = 3600.0
_SECONDS_PER_DAY = 86_400.0
_LEDGER_MODE = 0o644
#: The gitignored directory, under the checkout, holding a tracked ledger's side-file.
LEDGER_SIDE_DIR = "untracked"
#: Inserted before the ledger's suffix to name its side-file.
LEDGER_SIDE_INFIX = ".pending"
#: ``git ls-files --error-unmatch`` exit for a path git does not track.
_LS_FILES_UNMATCHED = 1
_LOG = logging.getLogger(__name__)
_GIT_DIR_NAME = ".git"
_HEADS = "refs/"
_REMOTES = "refs/remotes/"
#: A review's remote scope: one path component, never ``.``-led, no ``/`` (N763).
_REMOTE_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9._-]*")
_REMOTE_KEY = "remote"
_BACKLOG_KEY = "backlog"

_REQUESTS = "requests"
_LISTINGS = "listings"
_DISPATCHES = "dispatches"
_VERDICTS = "verdicts"
_KEEPS = "keeps"
_STOPS = "stops"
#: Completion records a vote-3 ``complete`` writes (Plan 00637 D7).
_COMPLETIONS = "completions"
#: Shared single-use and rate state (RULINGS Q8): one marker per used verdict id, one
#: per used reviewer agent, and one per removal git refused. Under the MAIN checkout's
#: state directory, so every worktree and every commit a checkout is switched to reads
#: the same markers; the tracked ledger stays the human-readable record.
_CONSUMED = "consumed"
_CONSUMED_AGENTS = "consumed-agents"
_CANCELLED = "cancelled"
_FAILURES = "failures"
#: Agreed votes the removal-rate window deferred, by verdict id (D5).
_DEFERRALS = "deferrals"
#: Where a reviewer's request lives when it is not in the session's own store (#895),
#: by agent key; written into the SESSION's store when the dispatch is bound.
_POINTERS = "pointers"
_DIGEST_FILE = "digest.json"
_ENTRY_KEY = re.compile(r"[0-9a-f]{64}")

#: Path parts, name markers and suffixes a reviewer may judge worthless only with a
#: citation of what supersedes them (PLAN.md goal "doubt means keep").
_TEST_DIRS = frozenset({"tests", "test", "__tests__", "spec"})
_DOC_DIRS = frozenset({"docs", "doc"})
_DOC_SUFFIXES = frozenset({".md", ".rst", ".adoc"})
_CONFIG_SUFFIXES = frozenset({".yaml", ".yml", ".toml", ".json", ".ini", ".cfg", ".conf"})
_PLAN_PREFIX = ("CLAUDE", "Plan")
_JOURNAL_DIR = "JOURNAL"


class RejectError(RuntimeError):
    """A record, a git fact or a file this route rests on could not be read or written."""


class RejectRefusedError(RuntimeError):
    """The route refuses this request (a final decision, a missing vote, a bad verdict)."""


class RejectDeferredError(RejectRefusedError):
    """The votes agreed, but the removal-rate window is full: the deletion waits (D5)."""


def new_id() -> str:
    """A fresh nonce or verdict id: 32 lowercase hex characters."""
    return secrets.token_hex(_ID_BYTES)


def _git_budget() -> float:
    return scaled_timeout(Timeout.GIT_BRANCH_SAFETY, Timeout.GIT_BRANCH_SAFETY_MAX)


def _git_out(repo: Path, *args: str) -> str:
    """Stdout of a git call; raises RejectError on any failure."""
    result = run_git(repo, *args, timeout=_git_budget())
    if result.returncode != 0:
        raise RejectError(f"git {' '.join(args)} failed: {result.stderr.strip() or 'no detail'}")
    return result.stdout


def _git_ok(repo: Path, *args: str) -> bool:
    return run_git(repo, *args, timeout=_git_budget()).returncode == 0


def _full_ref(ref: str) -> str:
    return ref if ref.startswith(_HEADS) else branch_ref(ref)


def _resolve(repo: Path, ref: str) -> str:
    return _git_out(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").strip()


def subject_ref(branch: str, remote: str = "") -> str:
    """The ref a review judges: ``refs/heads/<b>``, or ``refs/remotes/<remote>/<b>``.

    ``remote`` is the review's SCOPE (ledger N763): empty for the local route. A remote
    name that is not one plain path component raises RejectError, since it becomes part
    of a ref and of the review records' paths.
    """
    if worktree_vote.is_subject(branch):
        raise RejectError(f"{branch} is a worktree's uncommitted state, which no ref holds")
    if not remote:
        return branch_ref(branch)
    if not _REMOTE_NAME.fullmatch(remote) or ".." in remote:
        raise RejectError(f"{remote!r} is not a plain remote name")
    return f"{_REMOTES}{remote}/{branch}"


def branch_tip(repo: Path, branch: str, *, remote: str = "") -> str:
    """The branch's current commit in that scope; raises RejectError when it does not resolve.

    For a worktree (:mod:`worktree_vote`) it is the commit of its state as it is now, so a
    verdict on an earlier state is a verdict on another tip.
    """
    if worktree_vote.is_subject(branch) and not remote:
        try:
            return worktree_vote.state_of(repo, branch).commit
        except SnapshotError as exc:
            raise RejectError(str(exc)) from exc
    return _resolve(repo, subject_ref(branch, remote))


# --- strict field readers: a wrong type is a RejectError, never a default ----------


def _str(data: Mapping[str, Any], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str):
        raise RejectError(f"record field {key!r} is not a string")
    return value


def _optional_str(data: Mapping[str, Any], key: str) -> str:
    """A string field a record written before the field existed may lack: absent is ""."""
    return _str(data, key) if key in data else ""


def _vote(data: Mapping[str, Any]) -> int:
    """The record's vote: absent is vote 2 (every record before vote 3 existed)."""
    if _VOTE_KEY not in data:
        return VOTE_DEFEND
    value = _int(data, _VOTE_KEY)
    if value not in VOTES:
        raise RejectError(f"record field {_VOTE_KEY!r} is not a vote ({sorted(VOTES)})")
    return value


def agent_type_for(vote: int) -> str:
    """The shipped agent type a request of this vote is dispatched to."""
    return DECIDER_AGENT_TYPE if vote == VOTE_DECIDE else REVIEWER_AGENT_TYPE


def _remote(data: Mapping[str, Any]) -> str:
    """The record's remote scope: absent is the local route; present must be a remote name."""
    if _REMOTE_KEY not in data:
        return ""
    value = data[_REMOTE_KEY]
    if not isinstance(value, str) or not value:
        raise RejectError(f"record field {_REMOTE_KEY!r} is not a remote name")
    subject_ref("x", value)
    return value


def _backlog(data: Mapping[str, Any]) -> bool:
    """The record's backlog flag: absent is False, so a record from before it counts."""
    value = data.get(_BACKLOG_KEY, False)
    if not isinstance(value, bool):
        raise RejectError(f"record field {_BACKLOG_KEY!r} is not a boolean")
    return value


def _with_backlog(payload: dict[str, Any], backlog: bool) -> dict[str, Any]:
    """``payload`` plus the backlog flag, written only when set (other bytes are unchanged)."""
    if backlog:
        payload[_BACKLOG_KEY] = True
    return payload


def _with_remote(payload: dict[str, Any], remote: str) -> dict[str, Any]:
    """``payload`` plus the scope, written only when it is a remote one.

    A local record keeps exactly the bytes it had before the scope existed, so its
    ledger identity (:func:`entry_key`) and every stored record stay valid.
    """
    if remote:
        payload[_REMOTE_KEY] = remote
    return payload


def _float(data: Mapping[str, Any], key: str) -> float:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise RejectError(f"record field {key!r} is not a number")
    return float(value)


def _int(data: Mapping[str, Any], key: str) -> int:
    value = data.get(key)
    if isinstance(value, bool) or not isinstance(value, int):
        raise RejectError(f"record field {key!r} is not an integer")
    return value


def _bool(data: Mapping[str, Any], key: str) -> bool:
    value = data.get(key)
    if not isinstance(value, bool):
        raise RejectError(f"record field {key!r} is not a boolean")
    return value


def _strs(data: Mapping[str, Any], key: str) -> tuple[str, ...]:
    value = data.get(key)
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise RejectError(f"record field {key!r} is not a list of strings")
    return tuple(value)


def _mapping(data: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = data.get(key)
    if not isinstance(value, dict):
        raise RejectError(f"record field {key!r} is not an object")
    return value


def _schema(data: Mapping[str, Any]) -> None:
    found = _int(data, "schema")
    if found != SCHEMA_VERSION:
        raise RejectError(
            f"the record has format {found} and this daemon reads format {SCHEMA_VERSION}; "
            "the repository holding it runs another daemon version"
        )


# --- records -------------------------------------------------------------------------


@dataclass(frozen=True)
class Inventory:
    """What the branch holds that the default lacks: unique commits and content-unique paths."""

    commits: tuple[str, ...]
    paths: tuple[str, ...]
    #: The refs of other remotes whose commits were left out of the two lists (#1127).
    held: tuple[UpstreamHold, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"commits": list(self.commits), "paths": list(self.paths)}
        if self.held:
            data[_HELD_KEY] = [hold.to_dict() for hold in self.held]
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Inventory:
        held = data.get(_HELD_KEY, [])
        if not isinstance(held, list) or not all(isinstance(hold, dict) for hold in held):
            raise RejectError(f"record field {_HELD_KEY!r} is not a list of objects")
        try:
            holds = tuple(UpstreamHold.from_dict(hold) for hold in held)
        except ValueError as exc:
            raise RejectError(f"record field {_HELD_KEY!r}: {exc}") from exc
        return cls(commits=_strs(data, "commits"), paths=_strs(data, "paths"), held=holds)


@dataclass(frozen=True)
class Item:
    """The reviewer's judgement of one commit or one path."""

    kind: str
    ref: str
    decision: str
    reason: str
    superseded_by: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "ref": self.ref,
            "decision": self.decision,
            "reason": self.reason,
            "superseded_by": list(self.superseded_by),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Item:
        return cls(
            kind=_str(data, "kind"),
            ref=_str(data, "ref"),
            decision=_str(data, "decision"),
            reason=_str(data, "reason"),
            superseded_by=_strs(data, "superseded_by"),
        )


@dataclass(frozen=True)
class Reviewer:
    """The reviewer agent, as the SubagentStop recorder read it from the agent transcript."""

    session_id: str
    agent_id: str
    models: tuple[str, ...]
    downgraded: bool
    fork: bool
    user_turns: int
    reply_sha256: str

    @property
    def identity(self) -> str:
        """``<session>:<agent>``, the form the creator and touch records use."""
        return identity(self.session_id, self.agent_id)

    def to_dict(self) -> dict[str, Any]:
        return {
            "session_id": self.session_id,
            "agent_id": self.agent_id,
            "models": list(self.models),
            "downgraded": self.downgraded,
            "fork": self.fork,
            "user_turns": self.user_turns,
            "reply_sha256": self.reply_sha256,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Reviewer:
        return cls(
            session_id=_str(data, "session_id"),
            agent_id=_str(data, "agent_id"),
            models=_strs(data, "models"),
            downgraded=_bool(data, "downgraded"),
            fork=_bool(data, "fork"),
            user_turns=_int(data, "user_turns"),
            reply_sha256=_str(data, "reply_sha256"),
        )


@dataclass(frozen=True)
class Verdict:
    """One reviewer's verdict on one branch tip (DESIGN.md section 4)."""

    verdict_id: str
    nonce: str
    branch: str
    tip: str
    default_sha: str
    inventory: Inventory
    items: tuple[Item, ...]
    overall: str
    issued_at: float
    reviewer: Reviewer
    #: The review's scope: empty for a local branch, else the remote (N763).
    remote: str = ""
    #: Which vote this is; a vote-3 verdict has no items and one stated reason.
    vote: int = VOTE_DEFEND
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "verdict_id": self.verdict_id,
            "nonce": self.nonce,
            "branch": self.branch,
            "tip": self.tip,
            "default_sha": self.default_sha,
            "inventory": self.inventory.to_dict(),
            "items": [item.to_dict() for item in self.items],
            "overall": self.overall,
            "issued_at": self.issued_at,
            "reviewer": self.reviewer.to_dict(),
        }
        if self.vote == VOTE_DECIDE:
            # Written only for vote 3, so a vote-2 record keeps its earlier bytes.
            payload[_VOTE_KEY] = self.vote
            payload["reason"] = self.reason
        return _with_remote(payload, self.remote)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Verdict:
        _schema(data)
        raw_items = data.get("items")
        if not isinstance(raw_items, list) or not all(isinstance(i, dict) for i in raw_items):
            raise RejectError("record field 'items' is not a list of objects")
        return cls(
            verdict_id=_str(data, "verdict_id"),
            nonce=_str(data, "nonce"),
            branch=_str(data, "branch"),
            tip=_str(data, "tip"),
            default_sha=_str(data, "default_sha"),
            inventory=Inventory.from_dict(_mapping(data, "inventory")),
            items=tuple(Item.from_dict(item) for item in raw_items),
            overall=_str(data, "overall"),
            issued_at=_float(data, "issued_at"),
            reviewer=Reviewer.from_dict(_mapping(data, "reviewer")),
            remote=_remote(data),
            vote=_vote(data),
            reason=_optional_str(data, "reason"),
        )


@dataclass(frozen=True)
class RejectRequest:
    """An outstanding review request, recorded by ``branch-reject request``."""

    nonce: str
    branch: str
    tip: str
    default_sha: str
    inventory: Inventory
    reviewers_required: int
    prompt_sha256: str
    created_at: float
    #: The review's scope: empty for a local branch, else the remote (N763).
    remote: str = ""
    #: Vote 1: the requester's sanitised reasons for removing the branch (D1).
    reasons: str = ""
    #: Which vote the request dispatches; a vote-3 request names the vote-2 verdict it
    #: answers (empty when vote 2 ended with no verdict, D6).
    vote: int = VOTE_DEFEND
    answers: str = ""
    #: The sha256 of the file that lists the items (#1127); empty when the prompt does.
    listing_sha256: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": SCHEMA_VERSION,
            "nonce": self.nonce,
            "branch": self.branch,
            "tip": self.tip,
            "default_sha": self.default_sha,
            "inventory": self.inventory.to_dict(),
            "reviewers_required": self.reviewers_required,
            "prompt_sha256": self.prompt_sha256,
            "created_at": self.created_at,
            "reasons": self.reasons,
        }
        if self.vote == VOTE_DECIDE:
            payload[_VOTE_KEY] = self.vote
            payload["answers"] = self.answers
        if self.listing_sha256:
            payload[_LISTING_KEY] = self.listing_sha256
        return _with_remote(payload, self.remote)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> RejectRequest:
        _schema(data)
        return cls(
            nonce=_str(data, "nonce"),
            branch=_str(data, "branch"),
            tip=_str(data, "tip"),
            default_sha=_str(data, "default_sha"),
            inventory=Inventory.from_dict(_mapping(data, "inventory")),
            reviewers_required=_int(data, "reviewers_required"),
            prompt_sha256=_str(data, "prompt_sha256"),
            created_at=_float(data, "created_at"),
            remote=_remote(data),
            reasons=_optional_str(data, "reasons"),
            vote=_vote(data),
            answers=_optional_str(data, "answers"),
            listing_sha256=_optional_str(data, _LISTING_KEY),
        )


@dataclass(frozen=True)
class AgentPointer:
    """Where the request a reviewer agent was dispatched for is stored (#895).

    Filed in the SESSION's own store when the dispatch is bound, so the recorder finds
    the requesting repository's store from the stopping agent's id, never from the
    reviewer's own transcript.
    """

    agent_id: str
    nonce: str
    #: The absolute path of the store holding the request, dispatch and verdict.
    store: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "agent_id": self.agent_id,
            "nonce": self.nonce,
            "store": self.store,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> AgentPointer:
        _schema(data)
        return cls(
            agent_id=_str(data, "agent_id"), nonce=_str(data, "nonce"), store=_str(data, "store")
        )


@dataclass(frozen=True)
class DispatchRecord:
    """The daemon-observed binding of a request nonce to the reviewer agent it dispatched."""

    nonce: str
    session_id: str
    tool_use_id: str
    agent_id: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "nonce": self.nonce,
            "session_id": self.session_id,
            "tool_use_id": self.tool_use_id,
            "agent_id": self.agent_id,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DispatchRecord:
        _schema(data)
        return cls(
            nonce=_str(data, "nonce"),
            session_id=_str(data, "session_id"),
            tool_use_id=_str(data, "tool_use_id"),
            agent_id=_str(data, "agent_id"),
        )


@dataclass(frozen=True)
class KeepRecord:
    """A ``keep`` verdict, kept so a later request on the same WORK is a re-review."""

    verdict_id: str
    branch: str
    tip: str
    commits: tuple[str, ...]
    reasons: tuple[str, ...]
    recorded_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "verdict_id": self.verdict_id,
            "branch": self.branch,
            "tip": self.tip,
            "commits": list(self.commits),
            "reasons": list(self.reasons),
            "recorded_at": self.recorded_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> KeepRecord:
        _schema(data)
        return cls(
            verdict_id=_str(data, "verdict_id"),
            branch=_str(data, "branch"),
            tip=_str(data, "tip"),
            commits=_strs(data, "commits"),
            reasons=_strs(data, "reasons"),
            recorded_at=_float(data, "recorded_at"),
        )


@dataclass(frozen=True)
class ConsumedRecord:
    """A shared marker that one verdict was used for one removal (RULINGS Q8).

    ``removal`` is the removal's key, its first verdict id, so a removal on two
    verdicts counts once toward the rate.
    """

    verdict_id: str
    removal: str
    branch: str
    tip: str
    reviewer_agent_ids: tuple[str, ...]
    removed_at: float
    #: The removal's scope: empty for a local branch, else the remote.
    remote: str = ""
    #: The removal was a backlog removal (see :attr:`LedgerLine.backlog`).
    backlog: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": SCHEMA_VERSION,
            "verdict_id": self.verdict_id,
            "removal": self.removal,
            "branch": self.branch,
            "tip": self.tip,
            "reviewer_agent_ids": list(self.reviewer_agent_ids),
            "removed_at": self.removed_at,
        }
        return _with_backlog(_with_remote(payload, self.remote), self.backlog)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ConsumedRecord:
        _schema(data)
        return cls(
            verdict_id=_str(data, "verdict_id"),
            removal=_str(data, "removal"),
            branch=_str(data, "branch"),
            tip=_str(data, "tip"),
            reviewer_agent_ids=_strs(data, "reviewer_agent_ids"),
            removed_at=_float(data, "removed_at"),
            remote=_remote(data),
            backlog=_backlog(data),
        )


#: Why a dispatched reviewer's stop produced no verdict (``failures/<nonce>.json``).
FAILURE_DAMAGED_TRANSCRIPT = "damaged-transcript"
FAILURE_REPLY_MISMATCH = "reply-mismatch"
#: The stop came before the reviewer's last message was in its transcript.
FAILURE_UNFINISHED_TRANSCRIPT = "unfinished-transcript"
FAILURE_UNPARSEABLE_REPLY = "unparseable-reply"
#: A vote-3 ``complete`` whose cited completion work is no existing plan or issue (or
#: could not be checked): a KEEP is only ever recorded with cited work (Plan 00637 D7).
FAILURE_UNCITED_COMPLETE = "uncited-complete"
#: A dispatched decider that never stopped, whose request a newer one replaced.
FAILURE_LAPSED_REQUEST = "lapsed-request"
#: A verdict given and then withdrawn by a later stop of the same reviewer (it was
#: resumed). Unlike the others it is final evidence: see withdrawn_requests().
FAILURE_WITHDRAWN_VERDICT = "withdrawn-verdict"


@dataclass(frozen=True)
class FailureRecord:
    """A trace that a dispatched review ended with no verdict (F-BYPS F2).

    It only restricts: each one is an unresolved attempt on its request's work.
    """

    nonce: str
    reason: str
    branch: str
    tip: str
    recorded_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "nonce": self.nonce,
            "reason": self.reason,
            "branch": self.branch,
            "tip": self.tip,
            "recorded_at": self.recorded_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FailureRecord:
        _schema(data)
        return cls(
            nonce=_str(data, "nonce"),
            reason=_str(data, "reason"),
            branch=_str(data, "branch"),
            tip=_str(data, "tip"),
            recorded_at=_float(data, "recorded_at"),
        )


@dataclass(frozen=True)
class Deferral:
    """An agreed vote the removal-rate window deferred: it stays usable until it reopens.

    Bound to the verdict's tip, so it never carries a vote over to moved work, and
    honoured only within one window of when it was written (:meth:`RejectStore.held_until`).
    """

    verdict_id: str
    tip: str
    reopens_at: float
    deferred_at: float

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "verdict_id": self.verdict_id,
            "tip": self.tip,
            "reopens_at": self.reopens_at,
            "deferred_at": self.deferred_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Deferral:
        _schema(data)
        return cls(
            verdict_id=_str(data, "verdict_id"),
            tip=_str(data, "tip"),
            reopens_at=_float(data, "reopens_at"),
            deferred_at=_float(data, "deferred_at"),
        )


def agent_key(agent_id: str) -> str:
    """The record id a reviewer agent's consumed marker is filed under."""
    return hashlib.sha256(agent_id.encode("utf-8")).hexdigest()[: _ID_BYTES * 2]


# --- the state store -----------------------------------------------------------------


class RejectStore:
    """One JSON file per record under ``root`` (DESIGN.md section 3).

    Reads fail closed: a file that exists but cannot be parsed raises RejectError, so
    a damaged record never reads as "absent" or as a pass. A file whose name is not a
    record id is never opened.
    """

    def __init__(self, root: Path) -> None:
        self.root = root

    @staticmethod
    def _check_id(record_id: str) -> None:
        if not _ID.fullmatch(record_id):
            raise RejectError(f"not a record id: {record_id!r}")

    def _path(self, kind: str, record_id: str) -> Path:
        self._check_id(record_id)
        return self.root / kind / f"{record_id}.json"

    def _write(self, kind: str, record_id: str, data: Mapping[str, Any]) -> None:
        path = self._path(kind, record_id)
        tmp = path.with_name(f".{path.name}.{new_id()}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:
            raise RejectError(f"could not write {path}: {exc}") from exc
        finally:
            with suppress(FileNotFoundError, NotADirectoryError):
                tmp.unlink()

    @staticmethod
    def _load(path: Path) -> Mapping[str, Any]:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise RejectError(f"could not read {path}: {exc}") from exc
        if not isinstance(data, dict):
            raise RejectError(f"{path} does not hold a JSON object")
        return data

    def _read(self, kind: str, record_id: str) -> Mapping[str, Any] | None:
        path = self._path(kind, record_id)
        if not path.exists():
            return None
        return self._load(path)

    def _all(self, kind: str) -> list[Mapping[str, Any]]:
        return [data for _, data in self._all_with_paths(kind)]

    def _all_with_paths(self, kind: str) -> list[tuple[Path, Mapping[str, Any]]]:
        directory = self.root / kind
        if not directory.is_dir():
            if directory.exists() or directory.is_symlink():
                # A file or dangling link where a record directory belongs is damage,
                # never "no records": no records would read as nothing used or kept.
                raise RejectError(f"{directory} is not a directory")
            return []
        return [
            (path, self._load(path))
            for path in sorted(directory.glob("*.json"))
            if _ID.fullmatch(path.stem)
        ]

    def listing_path(self, nonce: str) -> Path:
        """Where the inventory file of the request ``nonce`` is, if it has one (#1127)."""
        self._check_id(nonce)
        return self.root / _LISTINGS / f"{nonce}.txt"

    def write_listing(self, listing: Listing) -> None:
        """Write a request's inventory file; raises RejectError when it cannot."""
        try:
            listing.path.parent.mkdir(parents=True, exist_ok=True)
            listing.path.write_bytes(listing.text.encode("utf-8"))
        except OSError as exc:
            raise RejectError(f"could not write {listing.path}: {exc}") from exc

    def listing_problem(self, request: RejectRequest) -> str:
        """Why the request's inventory file is not the one it was made with, or empty."""
        if not request.listing_sha256:
            return ""
        return listing_problem(self.listing_path(request.nonce), request.listing_sha256)

    def write_request(self, request: RejectRequest) -> None:
        self._write(_REQUESTS, request.nonce, request.to_dict())

    def read_request(self, nonce: str) -> RejectRequest | None:
        data = self._read(_REQUESTS, nonce)
        return None if data is None else RejectRequest.from_dict(data)

    def requests(self) -> list[RejectRequest]:
        """Every request; raises RejectError on damage or a misnamed file."""
        records: list[RejectRequest] = []
        for path, data in self._all_with_paths(_REQUESTS):
            request = RejectRequest.from_dict(data)
            if request.nonce != path.stem:
                raise RejectError(f"the request file {path} is not named by its nonce")
            records.append(request)
        return records

    def write_dispatch(self, record: DispatchRecord) -> None:
        self._write(_DISPATCHES, record.nonce, record.to_dict())

    def _create(self, kind: str, record_id: str, data: Mapping[str, Any]) -> bool:
        """Write a record only if none exists; False when one already does.

        ``os.link`` of a complete temp file is atomic and fails on an existing name, so
        of two racing writers exactly one creates the record and neither overwrites.
        """
        path = self._path(kind, record_id)
        tmp = path.with_name(f".{path.name}.{new_id()}.tmp")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps(data, sort_keys=True), encoding="utf-8")
            os.link(tmp, path)
        except FileExistsError:
            return False
        except OSError as exc:
            raise RejectError(f"could not write {path}: {exc}") from exc
        finally:
            with suppress(FileNotFoundError, NotADirectoryError):
                tmp.unlink()
        return True

    def create_dispatch(self, record: DispatchRecord) -> None:
        """Write the dispatch record only if none exists for its nonce.

        Two parallel dispatches of one prompt cannot both be admitted, and the second
        never overwrites the first. Raises RejectRefusedError when the record exists.
        """
        if not self._create(_DISPATCHES, record.nonce, record.to_dict()):
            raise RejectRefusedError(
                f"nonce {record.nonce} is already dispatched; one request binds one agent"
            )

    def read_dispatch(self, nonce: str) -> DispatchRecord | None:
        data = self._read(_DISPATCHES, nonce)
        return None if data is None else DispatchRecord.from_dict(data)

    def remove_dispatch(self, nonce: str) -> bool:
        """Remove the nonce's dispatch record, if any; True when one was removed.

        Raises RejectError when it cannot be removed.
        """
        path = self._path(_DISPATCHES, nonce)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise RejectError(f"could not remove {path}: {exc}") from exc
        return True

    def dispatches(self) -> list[DispatchRecord]:
        """Every dispatch record; raises RejectError on damage or a misnamed file."""
        records: list[DispatchRecord] = []
        for path, data in self._all_with_paths(_DISPATCHES):
            record = DispatchRecord.from_dict(data)
            if record.nonce != path.stem:
                raise RejectError(f"the dispatch record {path} is not named by its nonce")
            records.append(record)
        return records

    def create_pointer(self, pointer: AgentPointer) -> bool:
        """Record where a reviewer's request lives; False when the agent already has one.

        Created exclusively, so a pointer is never replaced once the binder wrote it.
        """
        return self._create(_POINTERS, agent_key(pointer.agent_id), pointer.to_dict())

    def read_pointer(self, agent_id: str) -> AgentPointer | None:
        """The pointer filed for ``agent_id``, or None; RejectError when it is damaged."""
        data = self._read(_POINTERS, agent_key(agent_id))
        if data is None:
            return None
        pointer = AgentPointer.from_dict(data)
        if pointer.agent_id != agent_id:
            raise RejectError(f"the pointer for agent {agent_id!r} names another agent")
        return pointer

    def write_failure(self, record: FailureRecord) -> None:
        """Record a review that ended with no verdict; an existing record is kept."""
        self._create(_FAILURES, record.nonce, record.to_dict())

    def failures(self) -> list[FailureRecord]:
        """Every failure record; raises RejectError on damage or a misnamed file."""
        records: list[FailureRecord] = []
        for path, data in self._all_with_paths(_FAILURES):
            record = FailureRecord.from_dict(data)
            if record.nonce != path.stem:
                raise RejectError(f"the failure record {path} is not named by its nonce")
            records.append(record)
        return records

    def write_verdict(self, verdict: Verdict) -> None:
        self._write(_VERDICTS, verdict.verdict_id, verdict.to_dict())

    def create_verdict(self, verdict: Verdict) -> bool:
        """Write the verdict only if none exists under its id; False when one does."""
        return self._create(_VERDICTS, verdict.verdict_id, verdict.to_dict())

    def withdraw_verdict(self, verdict_id: str) -> bool:
        """Remove the verdict, if any; True when one was removed.

        Raises RejectError when it cannot be removed.
        """
        path = self._path(_VERDICTS, verdict_id)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise RejectError(f"could not withdraw {path}: {exc}") from exc
        return True

    def mark_stop(self, nonce: str) -> bool:
        """Record that the nonce's reviewer stopped; True only for its FIRST stop."""
        return self._create(_STOPS, nonce, {"schema": SCHEMA_VERSION, "nonce": nonce})

    def stopped(self, nonce: str) -> bool:
        """Whether the nonce's reviewer has stopped (:meth:`mark_stop` ran for it)."""
        return self._path(_STOPS, nonce).exists()

    def read_verdict(self, verdict_id: str) -> Verdict | None:
        data = self._read(_VERDICTS, verdict_id)
        return None if data is None else Verdict.from_dict(data)

    def verdicts_named(self, branch: str, *, remote: str = "") -> list[Verdict]:
        """Every stored verdict naming this branch in this scope, whatever its tip.

        The scope is exact: a local verdict (``remote`` empty) is never returned for a
        remote scope, nor a remote one for the local scope or another remote (N763).
        Raises RejectError when any verdict file's name is not its own id: the recorder
        files a verdict under its id, so a mismatch is a copy, and the store is not trusted.
        """
        verdicts: list[Verdict] = []
        for path, data in self._all_with_paths(_VERDICTS):
            verdict = Verdict.from_dict(data)
            if verdict.verdict_id != path.stem:
                raise RejectError(f"the verdict file {path} is not named by its own id")
            verdicts.append(verdict)
        return [v for v in verdicts if v.branch == branch and v.remote == remote]

    def verdicts_for(self, branch: str, tip: str, *, remote: str = "") -> list[Verdict]:
        """Every stored verdict naming this branch, tip and scope, oldest file name first."""
        return [v for v in self.verdicts_named(branch, remote=remote) if v.tip == tip]

    def write_keep(self, keep: KeepRecord) -> None:
        self._write(_KEEPS, keep.verdict_id, keep.to_dict())

    def keeps(self) -> list[KeepRecord]:
        return [KeepRecord.from_dict(data) for data in self._all(_KEEPS)]

    def write_completion(self, keep: CompletionKeep) -> None:
        """Write (or rewrite, on a citation or an extension) one completion record."""
        self._write(_COMPLETIONS, keep.verdict_id, {"schema": SCHEMA_VERSION, **keep.to_dict()})

    def withdraw_completion(self, verdict_id: str) -> bool:
        """Remove the completion record a withdrawn verdict wrote; True when one was removed.

        Raises RejectError when it cannot be removed.
        """
        path = self._path(_COMPLETIONS, verdict_id)
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        except OSError as exc:
            raise RejectError(f"could not withdraw {path}: {exc}") from exc
        return True

    def completions(self) -> list[CompletionKeep]:
        """Every standing completion record; raises RejectError on damage or a misnamed file.

        A record whose verdict has a failure record on file is void: a failure is only
        recorded for a nonce whose verdict does not stand (withdrawn, or never counted),
        so a crash between recording a withdrawal and removing the record never leaves
        a withdrawn complete holding the work.
        """
        records: list[CompletionKeep] = []
        for path, data in self._all_with_paths(_COMPLETIONS):
            _schema(data)
            try:
                record = CompletionKeep.from_dict({k: v for k, v in data.items() if k != "schema"})
            except BranchKeepError as exc:
                raise RejectError(f"{path}: {exc}") from exc
            if record.verdict_id != path.stem:
                raise RejectError(f"the completion record {path} is not named by its verdict id")
            if self._path(_FAILURES, record.verdict_id).exists():
                continue
            records.append(record)
        return records

    def claim_consumed(self, records: Sequence[ConsumedRecord]) -> None:
        """Create every verdict's and every reviewer agent's marker EXCLUSIVELY.

        Raises RejectRefusedError when any marker already exists: another checkout or
        a concurrent delete used it. Markers made before that point stay, so a lost
        race burns the verdicts (fail closed) and never frees a used one.
        """
        taken: list[str] = []
        agents: dict[str, str] = {}
        for record in records:
            if not self._create(_CONSUMED, record.verdict_id, record.to_dict()):
                taken.append(record.verdict_id)
            agents.update((agent_id, record.removal) for agent_id in record.reviewer_agent_ids)
        for agent_id, removal in agents.items():
            marker = {"schema": SCHEMA_VERSION, "agent_id": agent_id, "removal": removal}
            if not self._create(_CONSUMED_AGENTS, agent_key(agent_id), marker):
                taken.append(agent_id)
        if taken:
            raise RejectRefusedError(f"already used by another removal: {sorted(set(taken))}")

    def consumed(self) -> list[ConsumedRecord]:
        """Every shared consumed marker; raises RejectError on any damage."""
        records: list[ConsumedRecord] = []
        for path, data in self._all_with_paths(_CONSUMED):
            record = ConsumedRecord.from_dict(data)
            if record.verdict_id != path.stem:
                raise RejectError(f"the consumed marker {path} is not named by its verdict id")
            records.append(record)
        return records

    def consumed_agents(self) -> frozenset[str]:
        """Every reviewer agent a shared marker names; raises RejectError on any damage."""
        agents: set[str] = set()
        for path, data in self._all_with_paths(_CONSUMED_AGENTS):
            agent_id = _str(data, "agent_id")
            if agent_key(agent_id) != path.stem:
                raise RejectError(f"the agent marker {path} is not named by its agent key")
            agents.add(agent_id)
        for record in self.consumed():
            agents.update(record.reviewer_agent_ids)
        return frozenset(agents)

    def record_deferral(self, deferral: Deferral) -> None:
        """Record that the rate window deferred a verdict; the FIRST deferral stands.

        A retry while the window stays full never moves it, so a vote's validity runs
        from the first reopening after it was first deferred and cannot be renewed.
        """
        held = self.deferral(deferral.verdict_id)
        if held is not None and held.tip == deferral.tip:
            return
        self._write(_DEFERRALS, deferral.verdict_id, deferral.to_dict())

    def discard_deferrals(self, verdict_ids: Iterable[str]) -> None:
        """Remove the deferral records of executed verdicts; raises RejectError on failure."""
        for verdict_id in verdict_ids:
            path = self._path(_DEFERRALS, verdict_id)
            try:
                path.unlink(missing_ok=True)
            except OSError as exc:
                raise RejectError(f"could not remove {path}: {exc}") from exc

    def prune_deferrals(self, *, now: float, lifetime_hours: int, window_days: int) -> None:
        """Remove every deferral that can no longer hold a vote, keeping the store bounded.

        One is spent when its vote's lifetime has run from its reopening, and void when
        it reopens later than one window after it was written (:meth:`held_until`).
        Raises RejectError on damage.
        """
        spent: list[str] = []
        for path, data in self._all_with_paths(_DEFERRALS):
            record = Deferral.from_dict(data)
            if record.verdict_id != path.stem:
                raise RejectError(f"the deferral record {path} is not named by its verdict id")
            void = record.reopens_at > record.deferred_at + window_days * _SECONDS_PER_DAY
            if void or now >= record.reopens_at + lifetime_hours * _SECONDS_PER_HOUR:
                spent.append(record.verdict_id)
        self.discard_deferrals(spent)

    def deferral(self, verdict_id: str) -> Deferral | None:
        """The verdict's deferral record, or None; raises RejectError on damage."""
        data = self._read(_DEFERRALS, verdict_id)
        if data is None:
            return None
        record = Deferral.from_dict(data)
        if record.verdict_id != verdict_id:
            raise RejectError(f"the deferral record of {verdict_id} names {record.verdict_id}")
        return record

    def held_until(self, verdict: Verdict, *, window_days: int) -> float | None:
        """When the rate window that deferred ``verdict`` reopens, or None when none holds it.

        A record for another tip, or one reopening later than one window after it was
        written (no real deferral can), holds nothing.
        """
        record = self.deferral(verdict.verdict_id)
        if record is None or record.tip != verdict.tip:
            return None
        if record.reopens_at > record.deferred_at + window_days * _SECONDS_PER_DAY:
            return None
        return record.reopens_at

    def cancel_removal(self, removal: str) -> None:
        """Record that git refused the removal keyed ``removal``: it then counts as none."""
        self._create(_CANCELLED, removal, {"schema": SCHEMA_VERSION, "removal": removal})

    def cancelled(self) -> frozenset[str]:
        return frozenset(_str(data, "removal") for data in self._all(_CANCELLED))

    @property
    def digest_path(self) -> Path:
        """The digest watermark: one file, since its keys are 64 hex, not record ids."""
        return self.root / _DIGEST_FILE


@dataclass(frozen=True)
class RejectRoute:
    """What ``delete_branches`` needs to consult the route (slice 2, DESIGN.md section 10)."""

    store: RejectStore
    ledger_path: Path
    config: BranchRejectConfig
    now: float
    #: The DEFAULT branch the route judges against; None means the delete's own
    #: ``protected_ref``. A caller whose ``protected_ref`` may be an integration line
    #: must set it, since rejected work is never judged against a line.
    default_ref: str | None = None
    #: Further bases the inventory is measured against (GitHub #908, #809, #872): the
    #: fetched remote-tracking default and every declared integration line, as refs.
    #: Work on any of them is not the branch's own. See :func:`measurement_refs`.
    also_refs: tuple[str, ...] = ()
    #: Other configured remotes whose live branches may hold commits of the branch (#1127):
    #: a request leaves those commits out of what it lists. Empty for a route that deletes.
    upstream_remotes: tuple[str, ...] = ()
    #: Whether the fetch before reading ``also_refs`` succeeded; the prompt says the
    #: refs are as last fetched when it did not.
    bases_fetched: bool = True
    #: Empty, or why ``also_refs`` could not be read (#963): the inventory is then
    #: measured against the local default alone, and the prompt names the failure.
    bases_unread: str = ""
    #: Days a vote-3 ``complete`` stays final before its completion work is overdue: the
    #: keep date rule (``branches.merged.max_age_days``, Plan 00641; D7).
    completion_days: int = field(default_factory=lambda: completion_days(BranchesConfig()))
    #: Reads the open branch pool for the removal of ``(branch, remote)`` as
    #: ``(count, cap)``, or None when it cannot be read or the removal would not shrink
    #: the pool. A removal made while ``count`` is over ``cap`` is a backlog removal.
    #: None (no reader) and a None reading both leave the removal counted.
    open_pool: Callable[[str, str], tuple[int, int] | None] | None = None
    #: What makes a text unfit for the tracked ledger ("matches ..."), or None when nothing
    #: does; it never quotes the text. None (no reader) checks nothing.
    scan_text: Callable[[str], str | None] | None = None

    def text_finding(self, text: str) -> str | None:
        """What :attr:`scan_text` finds in ``text``; None without a reader."""
        return None if self.scan_text is None else self.scan_text(text)


# --- the inventory -------------------------------------------------------------------


def _also_resolved(repo: Path, also: Sequence[str], base: str) -> list[str]:
    """The SHAs of the extra bases in ``also`` that resolve, without ``base`` or repeats.

    A ref that does not resolve (a line not yet fetched, a remote with no copy of the
    default) is skipped: it holds nothing the branch could be measured against.
    """
    shas: list[str] = []
    for _, sha in resolved_bases(repo, also):
        if sha != base and sha not in shas:
            shas.append(sha)
    return shas


def without_subject(refs: Sequence[str], branch: str) -> tuple[str, ...]:
    """``refs`` less every copy of ``branch`` itself: its bare name, local ref and remote copies.

    A branch that is itself an integration line is among the lines the vote measures
    against; measured against its own refs it would hold nothing of its own (review of
    #928). Another ref at the same commit still counts: that line does hold the work.
    """
    own = {branch, branch_ref(branch)}
    return tuple(
        ref
        for ref in refs
        if ref not in own
        and not (
            ref.startswith(_REMOTES) and ref.removeprefix(_REMOTES).partition("/")[2] == branch
        )
    )


def resolved_bases(repo: Path, refs: Sequence[str]) -> tuple[tuple[str, str], ...]:
    """``(ref, sha)`` of each ref in ``refs`` that resolves to a commit, in order."""
    found: list[tuple[str, str]] = []
    for ref in refs:
        answer = run_git(
            repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}", timeout=_git_budget()
        )
        if answer.returncode == 0 and answer.stdout.strip():
            found.append((ref, answer.stdout.strip()))
    return tuple(found)


def compute_inventory(
    repo: Path,
    branch: str,
    default_ref: str,
    *,
    remote: str = "",
    also: Sequence[str] = (),
    held: Sequence[UpstreamHold] = (),
) -> Inventory:
    """The unique commits (merges included) and content-unique paths of ``branch``.

    Measured against ``default_ref`` and every extra base in ``also`` (GitHub #908,
    #809, #872): the fetched remote default and the declared integration lines. A
    commit is listed only when it is on none of them and patch-equivalent to nothing
    on any of them; a path only when its content is reachable from none of them.
    ``remote`` names the scope (:func:`subject_ref`). ``held`` (#1127) are commits of other
    remotes' refs, each a base like ``also``, by commit so that a later count is the same.
    Every git failure raises RejectError: a failed walk must never read as an empty
    inventory.
    """
    from claude_code_hooks_daemon.daemon import branch_safety

    tip = branch_tip(repo, branch, remote=remote)
    tip_ref = tip if worktree_vote.is_subject(branch) else subject_ref(branch, remote)
    default = _full_ref(default_ref)
    base = _resolve(repo, default)
    if not base:
        raise RejectError(f"{default} does not resolve to a commit")
    bases = [base, *_also_resolved(repo, without_subject(also, branch), base)]
    bases += [hold.sha for hold in held if hold.sha not in bases]
    unique_sets: list[set[str]] = []
    for each in bases:
        found = branch_safety.cherry_unique_shas(repo, each, tip, timeout=_git_budget())
        if found is None:
            raise RejectError(f"git cherry {each} {tip_ref} failed")
        unique_sets.append(set(found))
    unique = set.intersection(*unique_sets)
    merges = _git_out(repo, "rev-list", "--merges", tip, "--not", *bases).split()
    top = empty_top_run(repo, tip, base, timeout=_git_budget())
    if top is None:
        raise RejectError(f"the empty-commit walk of {tip_ref} against {default} failed")
    # The delete decision drops empty-tree commits at the top before it judges anything,
    # so they are not among what remains.
    unique = {sha for sha in unique if sha not in top.dropped}
    try:
        reachable: set[str] = set()
        for each in bases:
            reachable |= branch_safety.reachable_object_shas(repo, each)
        paths = branch_safety.content_unique_paths_of(repo, tip, reachable)
    except Exception as exc:
        raise RejectError(f"the content walk of {tip_ref} failed: {exc}") from exc
    if not reachable:
        raise RejectError(f"no objects are reachable from {default}; the walk failed")
    return Inventory(
        commits=tuple(sorted({*unique, *merges})), paths=tuple(sorted(paths)), held=tuple(held)
    )


def is_keep_by_default(path: str) -> bool:
    """Whether ``path`` is a test, plan or journal file, a doc, or config."""
    pure = PurePosixPath(path)
    parts = pure.parts
    name = pure.name
    suffix = pure.suffix.lower()
    is_test = (
        any(part in _TEST_DIRS for part in parts[:-1])
        or name.startswith("test_")
        or pure.stem.endswith("_test")
        or ".test." in name
        or ".spec." in name
    )
    is_plan = parts[: len(_PLAN_PREFIX)] == _PLAN_PREFIX or _JOURNAL_DIR in parts[:-1]
    is_doc = any(part in _DOC_DIRS for part in parts[:-1]) or suffix in _DOC_SUFFIXES
    return is_test or is_plan or is_doc or suffix in _CONFIG_SUFFIXES


# --- verdict validation --------------------------------------------------------------


def _decider_shape_problems(verdict: Verdict) -> list[str]:
    """A vote-3 verdict: no items, one stated reason, and ``remove`` (Plan 00637 D4)."""
    problems: list[str] = []
    if verdict.overall not in DECIDER_DECISIONS:
        problems.append(f"decision {verdict.overall!r} is neither remove nor complete")
    elif verdict.overall == DECISION_COMPLETE:
        problems.append(
            "vote 3 answered complete; that decision is final for this tip and never "
            "removes the branch"
        )
    if verdict.items:
        problems.append("a vote-3 verdict judges the branch whole and carries no items")
    if not verdict.reason.strip():
        problems.append("the vote-3 verdict gives no reason")
    return problems


def _shape_problems(verdict: Verdict) -> list[str]:
    problems: list[str] = []
    if not _ID.fullmatch(verdict.verdict_id) or not _ID.fullmatch(verdict.nonce):
        problems.append("the verdict id or nonce is not a record id")
    if verdict.verdict_id != verdict.nonce:
        # Single use is keyed on the id; only an id bound to the nonce (one stop per
        # nonce) stops a used verdict being re-filed under a fresh id and used again.
        problems.append("the verdict id is not its nonce; the recorder never wrote it")
    if verdict.vote == VOTE_DECIDE:
        return problems + _decider_shape_problems(verdict)
    if verdict.overall not in DECISIONS:
        problems.append(f"overall decision {verdict.overall!r} is neither concede nor keep")
    for item in verdict.items:
        if item.kind not in KINDS:
            problems.append(f"item {item.ref!r} has an unknown kind {item.kind!r}")
        if item.decision not in DECISIONS:
            problems.append(f"item {item.ref!r} has an unknown decision {item.decision!r}")
        if not item.reason.strip():
            problems.append(f"item {item.ref!r} gives no reason")
    if verdict.overall == DECISION_KEEP:
        problems.append("the overall verdict is keep; a keep verdict never removes a branch")
    elif any(item.decision == DECISION_KEEP for item in verdict.items):
        problems.append("the overall verdict is concede but an item is judged keep")
    return problems


def _chain_problems(verdict: Verdict, store: RejectStore) -> list[str]:
    try:
        request = store.read_request(verdict.nonce)
        dispatch = store.read_dispatch(verdict.nonce)
    except RejectError as exc:
        return [f"the request or dispatch record is unreadable: {exc}"]
    problems: list[str] = []
    if request is None:
        problems.append("no outstanding request carries this verdict's nonce")
    else:
        for field_name in ("branch", "remote", "tip", "default_sha", "inventory", "vote"):
            if getattr(request, field_name) != getattr(verdict, field_name):
                problems.append(f"the verdict disagrees with its request on {field_name}")
    if dispatch is None:
        problems.append("no dispatch record binds this nonce to a reviewer agent")
    elif not dispatch.session_id or not dispatch.agent_id:
        # PreToolUse writes the record with an empty agent id; only PostToolUse binds
        # one. An unbound record is no binding, whatever the verdict claims.
        problems.append("the dispatch record for this nonce is not bound to a reviewer agent")
    elif (dispatch.session_id, dispatch.agent_id) != (
        verdict.reviewer.session_id,
        verdict.reviewer.agent_id,
    ):
        problems.append("the dispatch record binds this nonce to another agent")
    return problems


def _coverage_problems(verdict: Verdict) -> list[str]:
    keys = [(item.kind, item.ref) for item in verdict.items]
    problems = [
        f"duplicate item {kind} {ref}" for (kind, ref), count in Counter(keys).items() if count > 1
    ]
    expected = {(KIND_COMMIT, sha) for sha in verdict.inventory.commits} | {
        (KIND_PATH, path) for path in verdict.inventory.paths
    }
    missing = sorted(expected - set(keys))
    extra = sorted(set(keys) - expected)
    if missing or extra:
        problems.append(
            f"the items do not cover the inventory exactly: missing {missing}, extra {extra}"
        )
    return problems


def _git_problems(
    verdict: Verdict, repo: Path, default_ref: str, also: Sequence[str] = ()
) -> list[str]:
    try:
        tip = branch_tip(repo, verdict.branch, remote=verdict.remote)
    except RejectError as exc:
        return [f"{verdict.branch} no longer resolves to a branch tip: {exc}"]
    if tip != verdict.tip:
        return [
            f"the tip moved: the verdict is for {verdict.tip[:12]}, the branch is at {tip[:12]}"
        ]
    held = verdict.inventory.held
    lost = lost_hold(repo, held)
    if lost is not None:
        return [lost]
    try:
        current = compute_inventory(
            repo, verdict.branch, default_ref, remote=verdict.remote, also=also, held=held
        )
    except RejectError as exc:
        return [f"the inventory could not be recomputed: {exc}"]
    if current != verdict.inventory:
        return ["the inventory recomputed from git does not equal the verdict's inventory"]
    return []


def citation_resolves(
    repo: Path, citation: str, default_ref: str, also: Sequence[str] = ()
) -> bool:
    """Whether a ``commit:<sha>`` or ``path:<path>`` citation resolves on a base.

    The bases are the default and each extra base in ``also`` (the fetched remote
    default, the integration lines): work superseded on any of them is held there.
    """
    refs = [_full_ref(default_ref), *also]
    if citation.startswith(CITE_COMMIT):
        sha = citation[len(CITE_COMMIT) :]
        return bool(_OBJECT.fullmatch(sha)) and any(
            _git_ok(repo, "merge-base", "--is-ancestor", sha, ref) for ref in refs
        )
    if citation.startswith(CITE_PATH):
        path = citation[len(CITE_PATH) :]
        if not path or path.startswith("-"):
            return False
        return any(_git_ok(repo, "cat-file", "-e", f"{ref}:{path}") for ref in refs)
    return False


def _citation_problems(
    verdict: Verdict, repo: Path, default_ref: str, also: Sequence[str] = ()
) -> list[str]:
    problems: list[str] = []
    # A citation is held elsewhere only when a base other than the branch itself holds it.
    bases = without_subject(also, verdict.branch)
    where = "the default branch or any measured line" if bases else "the default branch"
    for item in verdict.items:
        if (
            item.kind == KIND_PATH
            and item.decision == DECISION_CONCEDE
            and is_keep_by_default(item.ref)
            and not item.superseded_by
        ):
            problems.append(
                f"{item.ref} is kept by default (test, plan, doc or config) and no "
                "superseding citation is given"
            )
        problems.extend(
            f"citation {citation!r} on {item.ref} does not resolve on {where}"
            for citation in item.superseded_by
            if not citation_resolves(repo, citation, default_ref, bases)
        )
    return problems


def _time_problems(
    verdict: Verdict, now: float, config: BranchRejectConfig, *, held_until: float | None = None
) -> list[str]:
    """The verdict's lifetime runs from its issue, or from when a rate deferral reopens."""
    if verdict.issued_at > now:
        return ["the verdict is issued in the future"]
    start = verdict.issued_at if held_until is None else max(verdict.issued_at, held_until)
    if now >= start + config.verdict_lifetime_hours * _SECONDS_PER_HOUR:
        if held_until is None:
            return ["the verdict has expired"]
        return [f"the verdict has expired (its rate deferral reopened at {_utc(held_until)})"]
    return []


def _reviewer_problems(reviewer: Reviewer) -> list[str]:
    problems: list[str] = []
    floor = family_rank(OPUS)
    # #661: a record stored before the reader skipped '<synthetic>' may still list it.
    models = [model for model in reviewer.models if model != SYNTHETIC_MODEL]
    if not models:
        problems.append("the reviewer record names no model")
    for model in models:
        resolved = resolve_model_family(model)
        if resolved is None or floor is None or resolved[1] < floor:
            problems.append(f"reviewer model {model!r} is below Opus or unknown")
    if reviewer.downgraded:
        problems.append("the reviewer ran under a model downgrade")
    if reviewer.fork:
        problems.append("the reviewer is a fork, not a fresh context")
    if reviewer.user_turns != 1:
        problems.append(
            f"the reviewer was resumed or re-prompted ({reviewer.user_turns} human turns, "
            "exactly 1 is required)"
        )
    if not _SHA256.fullmatch(reviewer.reply_sha256):
        problems.append("the reviewer reply digest is not a sha256")
    return problems


def _independence_problems(verdict: Verdict, repo: Path) -> list[str]:
    try:
        branch: str | None = verdict.branch
        if worktree_vote.is_subject(verdict.branch):
            branch = worktree_vote.branch_of(repo, verdict.branch)
        identities = branch_identities(repo, branch) if branch else frozenset()
    except RuntimeError as exc:
        return [f"the branch's creator and touch records are unreadable: {exc}"]
    if verdict.reviewer.identity in identities:
        return [f"reviewer {verdict.reviewer.identity} is the branch's creator or touched it"]
    return []


def _decider_independence_problems(verdict: Verdict, store: RejectStore) -> list[str]:
    """Vote 3 is never vote 2's agent (Plan 00637 D4); unreadable records refuse."""
    try:
        request = store.read_request(verdict.nonce)
        answered = (
            store.read_verdict(request.answers) if request is not None and request.answers else None
        )
    except RejectError as exc:
        return [f"the vote-2 verdict vote 3 answers is unreadable: {exc}"]
    if request is None:
        return []  # _chain_problems already names the missing request
    if request.answers and answered is None:
        return ["the vote-2 verdict this decision answers is no longer on file"]
    if answered is not None and answered.reviewer.agent_id == verdict.reviewer.agent_id:
        return ["the decider is vote 2's agent; vote 3 must be a different agent"]
    return []


def verdict_problems(
    verdict: Verdict,
    *,
    repo: Path,
    store: RejectStore,
    default_ref: str,
    now: float,
    consumed: frozenset[str],
    consumed_agents: frozenset[str],
    config: BranchRejectConfig,
    also: Sequence[str] = (),
) -> list[str]:
    """Every reason ``verdict`` cannot unlock a delete; an empty list is the only pass.

    Runs every check (DESIGN.md section 5) rather than stopping at the first, so a
    refusal names everything wrong at once. ``consumed`` holds used verdict ids and
    ``consumed_agents`` the reviewer agents a ledger entry already names: one agent
    reviews one nonce, so a used chain copied whole under a fresh nonce is still used.
    """
    problems = _shape_problems(verdict)
    problems += _chain_problems(verdict, store)
    if verdict.vote == VOTE_DECIDE:
        problems += _decider_independence_problems(verdict, store)
    else:
        problems += _coverage_problems(verdict)
        problems += _citation_problems(verdict, repo, default_ref, also)
    problems += _git_problems(verdict, repo, default_ref, also)
    held = store.held_until(verdict, window_days=config.window_days)
    problems += _time_problems(verdict, now, config, held_until=held)
    if verdict.verdict_id in consumed or verdict.nonce in consumed:
        problems.append("the verdict was already used for a removal")
    if verdict.reviewer.agent_id in consumed_agents:
        problems.append("the reviewer agent's verdict was already used for a removal")
    problems += _reviewer_problems(verdict.reviewer)
    problems += _independence_problems(verdict, repo)
    return problems


def verdict_set_problems(verdicts: Sequence[Verdict], *, required: int) -> list[str]:
    """Problems with the SET of individually valid verdicts offered for one removal.

    Disagreement is keep, and two verdicts from one agent count once.
    """
    if not verdicts:
        return ["no verdict is offered"]
    problems: list[str] = []
    if any(v.overall not in (DECISION_CONCEDE, DECISION_REMOVE) for v in verdicts):
        problems.append("a defender argued keep; disagreement between reviewers is keep")
    agents = {v.reviewer.identity for v in verdicts}
    if len(agents) < required:
        problems.append(
            f"{required} verdict(s) from distinct reviewer agents are required, "
            f"{len(agents)} distinct reviewer(s) found"
        )
    return problems


# --- admission: keep history and rate -------------------------------------------------


#: Defenders vote 2 asks, whatever the removal rate (Plan 00637 D5): agreement deletes
#: with no further step, and a window the project asks for only DEFERS a deletion
#: past ``refuse_after``
#: (:func:`approve_removal`); it never adds a reviewer.
DEFENDERS_PER_VOTE = 1


#: Times one vote of one piece of work may end with no verdict (failed, killed,
#: withdrawn). The requesting thread re-dispatches below it; past it vote 2 counts
#: as keep and vote 3 runs, and vote 3 leaves the branch as open work (Plan 00637 D6) until
#: these attempts lapse (:func:`_standing_attempts`).
MAX_UNRESOLVED_REVIEWS = 2


def same_work(
    branch: str,
    tip: str,
    commits: Iterable[str],
    other_branch: str,
    other_tip: str,
    other_commits: Iterable[str],
) -> bool:
    """Whether two reviews concern the same WORK: same name, same tip, or a shared commit.

    The one relation the keep history and the unresolved-attempt count both use, so a
    rename or an empty commit on top earns no fresh start (RULINGS.md Q5).
    """
    return branch == other_branch or same_commits(tip, commits, other_tip, other_commits)


def same_commits(
    tip: str, commits: Iterable[str], other_tip: str, other_commits: Iterable[str]
) -> bool:
    """Whether two pieces of work share a tip or a unique commit, whatever their names.

    The relation a completion record uses (D7): the record binds the WORK it was written
    for, so a renamed or extended copy of that work is found and a name reused for
    other work is not.
    """
    return tip == other_tip or bool(set(commits) & set(other_commits))


def related_keeps(
    branch: str, tip: str, inventory: Inventory, keeps: Iterable[KeepRecord]
) -> list[KeepRecord]:
    """Keep records on the same WORK (:func:`same_work`)."""
    return [
        keep
        for keep in keeps
        if same_work(branch, tip, inventory.commits, keep.branch, keep.tip, keep.commits)
    ]


# --- completion records: a vote-3 ``complete`` is work that must end (Plan 00637 D7) ---


def _date(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%d")


def cite_command(branch: str) -> str:
    """The command that files a kept branch's completion work under a plan task or issue."""
    return f"hooks-daemon branch-reject cite {branch} --work 'Plan NNNNN Task X.Y' (or '#N')"


def completed_command(keep: CompletionKeep) -> str:
    """The command that names the commit which finished a kept branch's work elsewhere."""
    scope = " --remote-only" if keep.remote else ""
    return (
        f"hooks-daemon branch-reject completed {keep.branch}{scope} "
        "--commit <owner>/<repo>@<full commit id> --reason '<what it covers>'"
    )


def related_completions(
    store: RejectStore, tip: str, commits: Iterable[str], *, remote: str
) -> list[CompletionKeep]:
    """Completion records on the same WORK (:func:`same_commits`) in this scope.

    Never matched by name: a name reused for other work is not the kept work.
    """
    wanted = tuple(commits)
    return [
        keep
        for keep in store.completions()
        if keep.remote == remote and same_commits(tip, wanted, keep.tip, keep.commits)
    ]


@dataclass(frozen=True)
class VoteEpoch:
    """Where the vote on one piece of work starts.

    Votes, keeps and requests from before ``since`` belong to a decision whose
    completion record lapsed: they are history, not votes on this round.
    """

    since: float = 0.0
    #: The overdue record, quoted to the next votes; empty when there is none.
    evidence: str = ""
    #: Why no vote runs: a live completion record holds the work; empty when none does.
    #: Raised after the tip's own refusals, so a withdrawn decision still names itself.
    refusal: str = ""
    #: What ends a live completion record, for a refusal that names the decision itself.
    ways_on: str = "finish the work and merge it"


def vote_epoch(
    store: RejectStore,
    tip: str,
    commits: Iterable[str],
    *,
    remote: str,
    now: float,
    days: int,
) -> VoteEpoch:
    """The start of this work's current vote, and the refusal while a keep is live.

    While a related completion record is live, vote 3's ``complete`` is final for the
    same WORK, whatever commit was added since (an empty commit earns no new vote).
    Once every related record is past its date, merged or not and moved or not,
    finality lapses and the work returns to the vote with the overdue record as
    evidence. Raises RejectError on a damaged record.
    """
    related = related_completions(store, tip, commits, remote=remote)
    live = [keep for keep in related if not completion_lapsed(keep, now=now, max_age_days=days)]
    if live:
        keep = max(live, key=lambda candidate: candidate.recorded_at)
        due = completion_due(keep, max_age_days=days)
        cite = "" if keep.citation else f"; file that work first: {cite_command(keep.branch)}"
        ways_on = (
            f"finish the work and merge it{cite}. If it was finished without merging this "
            f"branch, name the commit, which opens a new vote: {completed_command(keep)}"
        )
        return VoteEpoch(
            refusal=f"vote 3 answered complete for this work ({keep.branch} at {keep.tip[:12]}, kept "
            f"on {_date(keep.recorded_at)}); until its completion date {_date(due)} that "
            "decision is final for the same work, so a new or empty commit earns no new vote: "
            f"{ways_on}",
            ways_on=f"{ways_on}. After its completion date {_date(due)} a request opens a new "
            "vote as well",
        )
    if not related:
        return VoteEpoch()
    keep = max(related, key=lambda candidate: completion_due(candidate, max_age_days=days))
    due = completion_due(keep, max_age_days=days)
    cited = keep.citation or "no completion work cited"
    if keep.completed_at is not None:
        earlier = [each.completed_by for each in related if each is not keep and each.completed_by]
        before = (
            f". Commits cited before for the same work, and answered complete again: "
            f"{', '.join(earlier)}"
            if earlier
            else ""
        )
        return VoteEpoch(
            since=due,
            evidence=(
                f"kept on {_date(keep.recorded_at)} for completion ({cited}), reported finished "
                f"on {_date(due)} by {keep.completed_by}. The daemon checked only that the commit is "
                "on that repository's default branch; whether it covers this work is for the vote "
                f"to judge{before}; the requester says of it: {keep.completed_reason}"
            ),
        )
    return VoteEpoch(
        since=due,
        evidence=(
            f"kept on {_date(keep.recorded_at)} for completion ({cited}), not completed by "
            f"{_date(due)}: the keep is overdue, so this work is voted on again"
        ),
    )


def named_completion(
    store: RejectStore, repo: Path, branch: str, *, remote: str, default_refs: Sequence[str]
) -> CompletionKeep:
    """The newest record of ``branch`` in this scope whose work has not ended.

    A record of an earlier piece of work under the same name (merged, deleted, or the
    name reused) is not this branch's completion work.
    """
    try:
        named = [
            keep
            for keep in store.completions()
            if keep.branch == branch
            and keep.remote == remote
            and not completion_ended(repo, keep, default_refs=default_refs)
        ]
    except BranchKeepError as exc:
        raise RejectError(f"cannot tell whether {branch}'s kept work has ended: {exc}") from exc
    if not named:
        raise RejectRefusedError(
            f"{branch} has no standing completion record: only a vote-3 `complete` keeps a "
            "branch for completion, and that keep ends when its work merges or the branch "
            "no longer holds it"
        )
    return max(named, key=lambda keep: keep.recorded_at)


#: A ``gh`` failure that means the issue does not exist, not that gh could not answer.
GH_NOT_FOUND = ("HTTP 404", "Not Found")


def resolve_citation(citation: str, lookups: Lookups) -> None:
    """Refuse a citation whose plan folder (live or Completed/) or issue does not exist.

    Fails closed: a plan tree or a ``gh`` that cannot answer refuses with the reason,
    never crashes and never reads as "exists". Raises RejectRefusedError.
    """
    try:
        kind, number = citation_target(citation)
    except BranchKeepError as exc:
        raise RejectRefusedError(str(exc)) from exc
    if kind == CITED_PLAN:
        try:
            status = lookups.plan_status(number)
        except BranchBlockError as exc:
            raise RejectRefusedError(
                f"plan {number:05d} could not be checked, so it cannot be cited: {exc}"
            ) from exc
        if status is None:
            raise RejectRefusedError(
                f"no plan {number:05d} exists (live or Completed/): file the completion work "
                "under a plan that exists, or under an issue"
            )
        return
    try:
        answer = lookups.gh(["api", f"repos/{{owner}}/{{repo}}/issues/{number}", "--jq", ".number"])
    except GhError as exc:
        if any(marker in str(exc) for marker in GH_NOT_FOUND):
            raise RejectRefusedError(
                f"no issue #{number} exists: file the completion work under an issue that "
                "exists, or under a plan task"
            ) from exc
        raise RejectRefusedError(
            f"issue #{number} could not be checked, so it cannot be cited ({exc}); cite it "
            "again once gh answers, or cite the plan task that holds the work"
        ) from exc
    if answer.strip() != str(number):
        raise RejectRefusedError(
            f"issue #{number} could not be checked, so it cannot be cited: gh answered "
            f"{answer.strip()[:80]!r}"
        )


def cite_kept_branch(
    store: RejectStore,
    repo: Path,
    branch: str,
    citation: str,
    *,
    remote: str = "",
    default_refs: Sequence[str],
    lookups: Lookups,
) -> CompletionKeep:
    """Cite the plan task or issue that holds the newest completion work of ``branch``.

    The citation must resolve (:func:`resolve_citation`). Raises RejectRefusedError when
    there is no standing record or the citation is not an existing plan or issue, and
    RejectError on a damaged store or an unanswered git read.
    """
    keep = named_completion(store, repo, branch, remote=remote, default_refs=default_refs)
    try:
        cited = cite_completion(keep, citation)
    except BranchKeepError as exc:
        raise RejectRefusedError(str(exc)) from exc
    resolve_citation(cited.citation, lookups)
    store.write_completion(cited)
    return cited


def extend_kept_branch(
    store: RejectStore,
    repo: Path,
    branch: str,
    reason: str,
    *,
    remote: str = "",
    default_refs: Sequence[str],
    now: float,
    days: int,
) -> CompletionKeep:
    """Grant the one extension of the newest completion record of ``branch``.

    Raises RejectRefusedError when there is no standing record, it was extended already,
    it is overdue or the reason is unusable; RejectError on a damaged store or an
    unanswered git read.
    """
    keep = named_completion(store, repo, branch, remote=remote, default_refs=default_refs)
    try:
        extended = extend_completion(keep, reason=reason, now=now, max_age_days=days)
    except BranchKeepError as exc:
        raise RejectRefusedError(str(exc)) from exc
    store.write_completion(extended)
    return extended


def overdue_keep(
    store: RejectStore,
    repo: Path,
    branch: str,
    *,
    default_refs: Sequence[str],
    now: float,
    days: int,
) -> CompletionKeep | None:
    """The overdue completion record holding the local branch ``branch``, or None.

    Every record naming ``branch`` counts, local or remote-only (``--remote-only``): the
    local branch is held by any of them whose kept work it still carries
    (:func:`completion_ended` judged on ``refs/heads/<branch>``). A record of earlier work
    under the same name, merged or deleted, holds nothing.

    None when the newest such record is still live, or once a ``branch-reject request``
    on the same work (either scope) was lodged after its date: the work is then in the
    vote, which is one of the two ways an overdue keep is addressed (merging is the
    other). Raises RejectError on a damaged store or an unanswered git read.
    """
    local = f"refs/heads/{branch}"
    try:
        held = [
            keep
            for keep in store.completions()
            if keep.branch == branch
            and not completion_ended(repo, keep, default_refs=default_refs, ref=local)
        ]
    except BranchKeepError as exc:
        raise RejectError(f"cannot tell whether {branch}'s kept work has ended: {exc}") from exc
    if not held:
        return None
    keep = max(held, key=lambda candidate: completion_due(candidate, max_age_days=days))
    if not completion_lapsed(keep, now=now, max_age_days=days):
        return None
    due = completion_due(keep, max_age_days=days)
    lodged = any(
        request.created_at >= due
        and same_commits(keep.tip, keep.commits, request.tip, request.inventory.commits)
        for request in store.requests()
    )
    return None if lodged else keep


def _resolved_by_own_verdict(store: RejectStore, request: RejectRequest) -> bool:
    """Whether the request's nonce holds a verdict that is that request's own.

    Raises RejectError when the verdict file is damaged. A verdict for another branch
    or tip, or under another id, does not resolve the attempt.
    """
    verdict = store.read_verdict(request.nonce)
    return (
        verdict is not None
        and verdict.verdict_id == request.nonce
        and verdict.nonce == request.nonce
        and (verdict.branch, verdict.tip) == (request.branch, request.tip)
    )


def unresolved_attempts(
    store: RejectStore,
    branch: str,
    tip: str,
    inventory: Inventory,
    *,
    remote: str = "",
    vote: int | None = None,
    since: float = 0.0,
) -> int:
    """How many reviews of this work ended with no verdict (:func:`_unresolved_since`)."""
    return len(
        _unresolved_since(store, branch, tip, inventory, remote=remote, vote=vote, since=since)
    )


def _standing_attempts(asked: Sequence[float], *, now: float, lapse: float) -> list[float]:
    """The attempts, by when each was asked for, that still count at ``now``.

    All of them lapse together, ``lapse`` seconds after the latest one: an attempt made after
    that starts a new count, so no period ever has more than its own.
    """
    standing: list[float] = []
    for at in (*sorted(asked), now):
        if standing and at >= standing[-1] + lapse:
            standing = []
        standing.append(at)
    return standing[:-1]


def _unresolved_since(
    store: RejectStore,
    branch: str,
    tip: str,
    inventory: Inventory,
    *,
    remote: str,
    vote: int | None,
    since: float,
) -> list[float]:
    """When each review of this WORK, in this scope, that ended with no verdict was asked for.

    The date is the request's own: a failure record may be written long after the review died.
    ``remote`` is the scope (N763): a local review and a remote one are separate
    attempts. ``vote`` counts only that vote's requests; None counts every vote.
    Requests made before ``since`` (a lapsed decision's round, :func:`vote_epoch`) do
    not count.

    Derived, not only recorded: every dispatch with no verdict counts, which covers a
    failed reply, a killed reviewer that never stopped, a withdrawn verdict and a
    review still in flight. Unioned by nonce with the ``failures/`` records, which count
    even beside a verdict file. Fails closed: a dispatch or failure whose request is
    missing, or any damaged record, raises RejectError.
    """
    candidates = {record.nonce: False for record in store.dispatches()}
    candidates.update((record.nonce, True) for record in store.failures())
    unresolved: list[float] = []
    for nonce, failed in candidates.items():
        request = store.read_request(nonce)
        if request is None:
            raise RejectError(f"review {nonce[:12]} was dispatched or failed with no request")
        if request.nonce != nonce:
            raise RejectError(f"the request file for {nonce[:12]} is not named by its nonce")
        if request.remote != remote or (vote is not None and request.vote != vote):
            continue
        if request.created_at < since:
            continue
        related = same_work(
            branch, tip, inventory.commits, request.branch, request.tip, request.inventory.commits
        )
        if related and (failed or not _resolved_by_own_verdict(store, request)):
            unresolved.append(request.created_at)
    return unresolved


def live_decider_requests(
    store: RejectStore, tip: str, *, remote: str = "", since: float = 0.0
) -> list[RejectRequest]:
    """Vote-3 requests on this tip and scope that can still yield, or already hold, a verdict.

    One decider decides a tip, so a second live one is a re-roll of the first. A request
    is dead only once its decider has stopped and no verdict is on file under its nonce
    (a failed reply, or a verdict withdrawn by a later stop): a stopped nonce can never
    gain a verdict. An undispatched request and a decider still running are live, and so
    is one that never stopped. The branch name is not compared, so a rename of the same
    tip shares the one decider. A request made before ``since`` belongs to a lapsed
    round (:func:`vote_epoch`) and is no rival. Raises RejectError on any damaged record.
    """
    return [
        request
        for request in store.requests()
        if request.vote == VOTE_DECIDE
        and request.tip == tip
        and request.remote == remote
        and request.created_at >= since
        and not (store.stopped(request.nonce) and store.read_verdict(request.nonce) is None)
    ]


def withdrawn_requests(
    store: RejectStore, tip: str, *, remote: str, vote: int, since: float = 0.0
) -> list[RejectRequest]:
    """Requests of this vote on this tip and scope whose given verdict was withdrawn.

    A withdrawal means the reviewer answered and was then resumed, so its last word is
    unknown. It never reopens the vote: a withdrawn vote 3 closes vote 3 on the tip
    (the decision is final, D4) and a withdrawn vote 2 counts as keep. The branch name
    is not compared, as in :func:`live_decider_requests`. Raises RejectError when a
    withdrawal names no request, or on any damaged record.
    """
    found: list[RejectRequest] = []
    for record in store.failures():
        if record.reason != FAILURE_WITHDRAWN_VERDICT or record.tip != tip:
            continue
        request = store.read_request(record.nonce)
        if request is None:
            raise RejectError(f"the withdrawn verdict {record.nonce[:12]} has no request")
        if (
            request.tip == tip
            and request.remote == remote
            and request.vote == vote
            and request.created_at >= since
        ):
            found.append(request)
    return found


def _withdrawn_decision_refusal(
    store: RejectStore, tip: str, *, remote: str, since: float = 0.0
) -> str:
    """Why vote 3 is closed on this tip by a withdrawn decision; empty when it is not."""
    withdrawn = withdrawn_requests(store, tip, remote=remote, vote=VOTE_DECIDE, since=since)
    if not withdrawn:
        return ""
    return (
        f"vote 3 decided tip {tip[:12]} and its decision was withdrawn (request "
        f"{withdrawn[0].nonce[:12]}: its decider was resumed and stopped again); a vote-3 "
        "decision is final for its tip, so no decider runs again and no remove is accepted: "
        "the branch stays open work: finish and merge it"
    )


def _pending_decider_requests(
    store: RejectStore, tip: str, *, remote: str, since: float = 0.0
) -> list[RejectRequest]:
    """The live vote-3 requests on this tip and scope that have no verdict yet."""
    return [
        request
        for request in live_decider_requests(store, tip, remote=remote, since=since)
        if store.read_verdict(request.nonce) is None
    ]


def _pending_decider_refusal(
    store: RejectStore, tip: str, *, remote: str, since: float, now: float, lifetime: float
) -> str:
    """Why a new vote-3 request on this tip is refused; empty when no decider may still answer.

    A request that was never dispatched has no decider, and one as old as ``lifetime``
    seconds has lost its own (GitHub #1048): :func:`_close_unanswered` ends both.
    """
    for request in _pending_decider_requests(store, tip, remote=remote, since=since):
        lapses = request.created_at + lifetime
        if store.read_dispatch(request.nonce) is not None and now < lapses:
            return (
                f"vote-3 request {request.nonce[:12]} on tip {tip[:12]} is still pending; it is "
                "dispatched and its decider has not stopped: wait for its decision, then run "
                f"{worktree_vote.removal_command(request.branch)}. One decider decides a tip, so no second vote-3 request is issued "
                f"while one runs; if its decider is gone, the request lapses on {_utc(lapses)}, "
                "and `branch-reject request` then opens a new one"
            )
    return ""


def _close_unanswered(store: RejectStore, tip: str, *, remote: str, now: float) -> None:
    """End the vote-3 requests on this tip that a new one replaces.

    Taking the stop marker is what closes one: the dispatch gate then refuses its prompt,
    and an answer that still comes is a later stop, which records no verdict. One that was
    dispatched is recorded as a review that ended with none.
    """
    for request in _pending_decider_requests(store, tip, remote=remote):
        if store.mark_stop(request.nonce) and store.read_dispatch(request.nonce) is not None:
            _record_failure(store, request, FAILURE_LAPSED_REQUEST, now=now)


@dataclass(frozen=True)
class SpentDecision:
    """A vote-3 ``remove`` no delete can use: used, expired, or on another inventory.

    It belongs to a round that is over, so the vote on its tip opens again (GitHub #1123).
    """

    verdict: Verdict
    #: Why no delete can use it.
    problems: tuple[str, ...]

    @property
    def since(self) -> float:
        """Where the next round starts: just after this decision."""
        return math.nextafter(self.verdict.issued_at, math.inf)

    @property
    def evidence(self) -> str:
        """The old decision, quoted to the voters of the next round."""
        return (
            f"vote 3 answered remove on {_date(self.verdict.issued_at)} "
            f"({self.verdict.reason}), and that decision cannot be used: "
            f"{'; '.join(self.problems)}; so this work is voted on again"
        )


def spent_decision(
    store: RejectStore,
    verdicts: Iterable[Verdict],
    *,
    remote: str,
    problems_of: Callable[[Verdict], Sequence[str]],
) -> SpentDecision | None:
    """The last vote-3 ``remove`` among ``verdicts`` (one tip's) whose round is over.

    The latest one is spent when ``problems_of`` finds a reason no delete can use it. Any one
    is spent once a request for its tip was made after it: that request opened the next round,
    whatever has changed since. A rival decider's request is older than the decision, so
    :func:`_check_sole_decider` still sees both.
    """
    removes = sorted(
        (v for v in verdicts if v.vote == VOTE_DECIDE and v.overall == DECISION_REMOVE),
        key=lambda v: v.issued_at,
        reverse=True,
    )
    for verdict in removes:
        problems = tuple(problems_of(verdict)) if verdict is removes[0] else ()
        if not problems and any(
            request.tip == verdict.tip
            and request.remote == remote
            and request.created_at > verdict.issued_at
            for request in store.requests()
        ):
            problems = ("a later vote was opened on this tip",)
        if problems:
            return SpentDecision(verdict, problems)
    return None


@dataclass(frozen=True)
class VotePlan:
    """The vote a new request on one tip dispatches next (Plan 00637 D4-D6)."""

    vote: int
    #: The vote-2 verdict vote 3 answers; None for vote 2, or when none is on file.
    answers: Verdict | None = None
    #: Why vote 3 is required, or the evidence both votes are shown (open review threads).
    evidence: str = ""


def plan_vote(
    store: RejectStore,
    branch: str,
    tip: str,
    inventory: Inventory,
    *,
    remote: str = "",
    decider_required: str = "",
    now: float | None = None,
    keep_days: int | None = None,
    lifetime_hours: int = BranchRejectConfig().verdict_lifetime_hours,
    problems_of: Callable[[Verdict], Sequence[str]] | None = None,
) -> VotePlan:
    """Which vote a request for this tip dispatches; raises RejectRefusedError when none.

    First the work's completion records (:func:`vote_epoch`, D7): a live one refuses
    for the same WORK; an overdue one starts a new round, in which only votes from
    after its date count and its record is quoted as evidence. ``now`` defaults to the
    clock and ``keep_days`` to the default keep date rule. ``lifetime_hours`` is how long a
    dispatched decider is waited for. ``problems_of`` names what stops a
    delete from using a verdict; a vote-3 ``remove`` it finds unusable is history in the same
    way (:func:`spent_decision`). Without it every ``remove`` counts as usable.
    """
    now = datetime.now(tz=UTC).timestamp() if now is None else now
    days = completion_days(BranchesConfig()) if keep_days is None else keep_days
    epoch = vote_epoch(store, tip, inventory.commits, remote=remote, now=now, days=days)
    in_round = [
        v for v in store.verdicts_for(branch, tip, remote=remote) if v.issued_at >= epoch.since
    ]
    spent = (
        None
        if problems_of is None
        else spent_decision(store, in_round, remote=remote, problems_of=problems_of)
    )
    plan = _next_vote(
        store,
        branch,
        tip,
        inventory,
        remote=remote,
        decider_required=decider_required,
        now=now,
        lifetime=lifetime_hours * _SECONDS_PER_HOUR,
        failed_lapse=days * _SECONDS_PER_DAY,
        epoch=epoch,
        spent=spent,
    )
    history = (epoch.evidence, spent.evidence if spent is not None else "")
    return replace(plan, evidence="; ".join(each for each in (plan.evidence, *history) if each))


def _recorded_keep_evidence(kept: Sequence[KeepRecord]) -> str:
    """The newest keep on record for a tip whose verdict is not on file, with its reasons.

    The record is found by TIP, so it can carry another branch name than the request (#823).
    """
    keep = max(kept, key=lambda record: (record.recorded_at, record.verdict_id))
    named = (
        f"vote 2 argued keep in review {keep.verdict_id} "
        f"({_clip(keep.branch, _EARLIER_BRANCH_MAX_CHARS)} at {keep.tip[:12]}, "
        f"{_date(keep.recorded_at)}); its verdict is no longer on file"
    )
    reasons = "; ".join(
        _clip(reason, _EARLIER_REASON_MAX_CHARS) for reason in dict.fromkeys(keep.reasons)
    )
    if not reasons:
        return named
    return f"{named}, its reasons were: {_clip(reasons, EARLIER_REVIEWS_MAX_CHARS)}"


def _next_vote(
    store: RejectStore,
    branch: str,
    tip: str,
    inventory: Inventory,
    *,
    remote: str,
    decider_required: str,
    now: float,
    lifetime: float,
    failed_lapse: float,
    epoch: VoteEpoch,
    spent: SpentDecision | None,
) -> VotePlan:
    """The vote of :func:`plan_vote` within one round (votes from ``epoch.since`` on).

    A vote-3 decision on the tip is final, either way, but for a ``spent`` one: then only
    votes after it count, while reviews that ended with no verdict count from the epoch, so
    a vote that opens again gets no new attempts. Vote 3 is required after a vote-2
    keep, after a concession while ``decider_required`` names unresolved review threads
    (D5), after a withdrawn vote-2 verdict, which counts as keep, and once vote 2 has
    ended with no verdict ``MAX_UNRESOLVED_REVIEWS`` times, which also counts as keep (D6).
    A withdrawn vote-3 decision closes vote 3 on the tip: it is final, never re-rolled. Below that bound a failed vote is simply dispatched again. A
    vote 3 that keeps failing leaves the branch as open work until its failed attempts lapse,
    ``failed_lapse`` seconds after the latest one (:func:`_standing_attempts`); no vote is routed
    to a human. A given decision never lapses that way. Earlier keeps on other tips of the same work never close the route: they
    prime the defender (D7 replaces the old two-keep lock).
    """
    since = epoch.since
    on_tip = [v for v in store.verdicts_for(branch, tip, remote=remote) if v.issued_at >= since]
    decided = [v for v in on_tip if v.vote == VOTE_DECIDE]
    if any(v.overall == DECISION_COMPLETE for v in decided):
        raise RejectRefusedError(
            f"vote 3 answered complete on tip {tip[:12]}; that decision is final for this "
            f"tip: {epoch.ways_on}"
        )
    if spent is None and any(v.overall == DECISION_REMOVE for v in decided):
        raise RejectRefusedError(
            f"vote 3 already answered remove on tip {tip[:12]}; run "
            f"{worktree_vote.removal_command(branch)} for it"
        )
    closed = _withdrawn_decision_refusal(store, tip, remote=remote, since=since)
    if closed:
        raise RejectRefusedError(closed)
    pending = _pending_decider_refusal(
        store, tip, remote=remote, since=since, now=now, lifetime=lifetime
    )
    if pending:
        raise RejectRefusedError(pending)
    if epoch.refusal:
        raise RejectRefusedError(epoch.refusal)
    opened = since if spent is None else spent.since
    defences = sorted(
        (v for v in on_tip if v.vote == VOTE_DEFEND and v.issued_at >= opened),
        key=lambda v: v.issued_at,
    )
    keeps = [v for v in defences if v.overall == DECISION_KEEP]
    kept_on_tip = [k for k in store.keeps() if k.tip == tip and k.recorded_at >= opened]
    if keeps:
        plan = VotePlan(VOTE_DECIDE, keeps[-1], decider_required)
    elif kept_on_tip:
        plan = VotePlan(VOTE_DECIDE, None, _recorded_keep_evidence(kept_on_tip))
    elif withdrawn_requests(store, tip, remote=remote, vote=VOTE_DEFEND, since=opened):
        why = "a vote-2 verdict was withdrawn (its defender was resumed), which counts as keep"
        plan = VotePlan(
            VOTE_DECIDE, None, f"{why}; {decider_required}" if decider_required else why
        )
    elif decider_required and defences:
        plan = VotePlan(VOTE_DECIDE, defences[-1], decider_required)
    else:
        failed = unresolved_attempts(
            store, branch, tip, inventory, remote=remote, vote=VOTE_DEFEND, since=since
        )
        if failed < MAX_UNRESOLVED_REVIEWS:
            return VotePlan(VOTE_DEFEND, None, decider_required)
        why = f"vote 2 ended with no verdict {failed} times"
        plan = VotePlan(
            VOTE_DECIDE, None, f"{why}; {decider_required}" if decider_required else why
        )
    asked = _unresolved_since(
        store, branch, tip, inventory, remote=remote, vote=VOTE_DECIDE, since=since
    )
    failed_decisions = _standing_attempts(asked, now=now, lapse=failed_lapse)
    if len(failed_decisions) >= MAX_UNRESOLVED_REVIEWS:
        raise RejectRefusedError(
            f"vote 3 ended with no verdict {len(failed_decisions)} times for this work; the branch "
            "stays open work in the pool: finish and merge it, or ask again from "
            f"{_utc(failed_decisions[-1] + failed_lapse)} on, when the failed attempts lapse"
        )
    return plan


# --- the review request and its prompt (DESIGN.md section 9) ---------------------------

#: ``REVIEWER_AGENT_TYPE`` (the shipped reviewer agent a review prompt must be dispatched
#: to) and ``PROMPT_MARKER`` (the first line of every review prompt, followed by the
#: nonce) are defined in ``branch_reject_markers`` and imported above.

VERDICT_BLOCK_START = "BRANCH-REJECT-VERDICT"
VERDICT_BLOCK_END = "END-BRANCH-REJECT-VERDICT"
#: With an inventory file: the block line naming its sha256, and a line for a range.
_INVENTORY_PREFIX = "inventory "
_ITEMS_PREFIX = "items "
DECISION_BLOCK_START = "BRANCH-REJECT-DECISION"
DECISION_BLOCK_END = "END-BRANCH-REJECT-DECISION"

#: Unicode categories refused in any text the prompt quotes: every control, format,
#: surrogate, private-use and unassigned character, and the line and paragraph
#: separators. A newline in a file name would otherwise put caller-chosen lines
#: into a prompt the daemon claims to have composed alone.
_REFUSED_CATEGORIES = frozenset({"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"})


def prompt_digest(prompt: str) -> str:
    """The sha256 the dispatch gate compares a dispatched prompt against."""
    return hashlib.sha256(prompt.encode("utf-8")).hexdigest()


# --- the dispatch gate (PreToolUse / PostToolUse ``Agent``) ---------------------------


@dataclass(frozen=True)
class DispatchCall:
    """What the dispatch gate reads from one PreToolUse ``Agent`` call."""

    session_id: str
    tool_use_id: str
    subagent_type: str
    prompt: str
    #: The family ``dispatch_tier`` predicts the call runs on; None when unknown.
    predicted_family: str | None
    #: True when the call asks to resume an earlier agent rather than start fresh.
    resume: bool
    #: True when the deployed reviewer definition is the shipped, CURRENT one.
    definition_current: bool
    #: A vote-3 request made at or before this time has lapsed (GitHub #1048).
    lapsed_until: float = 0.0


def call_problems(call: DispatchCall, expected_type: str) -> list[str]:
    """The call-shape problems shared by every daemon-gated review dispatch.

    Exact agent type, a session and tool_use_id to bind, Opus or above, a fresh agent,
    and the shipped definition.
    """
    problems: list[str] = []
    if call.subagent_type != expected_type:
        problems.append(
            f"this review prompt is dispatched only to the {expected_type} type, "
            f"not {call.subagent_type or '(none)'}"
        )
    if not call.session_id or not call.tool_use_id:
        problems.append("the call carries no session id or tool_use_id to bind")
    floor = family_rank(OPUS)
    rank = family_rank(call.predicted_family) if call.predicted_family else None
    if rank is None or floor is None or rank < floor:
        problems.append(
            f"the dispatch is predicted to run on {call.predicted_family or 'an unknown model'}, "
            "below Opus; drop the per-call model parameter"
        )
    if call.resume:
        problems.append("a review is a fresh agent, never a resumed one")
    if not call.definition_current:
        problems.append(
            f"the deployed {call.subagent_type or expected_type} definition is not the "
            "shipped one; redeploy it (hooks-daemon upgrade) before a review"
        )
    return problems


_REPLACED_REQUEST = (
    "a newer request for this tip replaced nonce {nonce}; dispatch the prompt the newer request "
    "printed, or run `branch-reject request` again"
)


def dispatch_problems(call: DispatchCall, store: RejectStore) -> list[str]:
    """Every reason to deny a reviewer dispatch; an empty list is the only pass.

    The prompt must be byte-equal to an outstanding request's prompt (its sha256), and
    the nonce must not already be dispatched. A store that cannot be read is a problem.
    """
    nonce = prompt_nonce(call.prompt)
    if nonce is None:
        known = call.subagent_type in REVIEW_AGENT_TYPES
        problems = call_problems(call, call.subagent_type if known else REVIEWER_AGENT_TYPE)
        problems.append(
            "the prompt is not a daemon-composed review prompt; dispatch the reviewer only "
            f"with the exact prompt `hooks-daemon branch-reject request <branch> "
            f"{REASONS_ARGUMENT}` prints"
        )
        return problems
    try:
        request = store.read_request(nonce)
        dispatched = store.read_dispatch(nonce)
    except RejectError as exc:
        return [
            *call_problems(call, REVIEWER_AGENT_TYPE),
            f"the review state is unreadable: {exc}",
        ]
    # The request's vote names the one agent type its prompt runs on (Plan 00637 D4).
    expected = REVIEWER_AGENT_TYPE if request is None else agent_type_for(request.vote)
    problems = call_problems(call, expected)
    if request is None:
        problems.append(f"no outstanding request carries nonce {nonce}")
    elif prompt_digest(call.prompt) != request.prompt_sha256:
        problems.append(
            "the prompt differs from the one the request printed; pass it byte for byte, "
            "with nothing added or removed"
        )
    elif listing := store.listing_problem(request):
        problems.append(listing)
    if dispatched is None and request is not None and store.stopped(nonce):
        problems.append(_REPLACED_REQUEST.format(nonce=nonce))
    elif (
        dispatched is None
        and request is not None
        and request.vote == VOTE_DECIDE
        and request.created_at <= call.lapsed_until
    ):
        # The next request would close it at once and count the decider as an attempt.
        problems.append(
            f"nonce {nonce} was requested on {_utc(request.created_at)} and has lapsed; run "
            "`branch-reject request` again for a fresh prompt"
        )
    if dispatched is not None and request is not None and request.vote == VOTE_DECIDE:
        problems.append(
            f"nonce {nonce} is already dispatched; one decider per tip: wait for that "
            f"decider's decision, then run {worktree_vote.removal_command(request.branch)}"
        )
    elif dispatched is not None:
        problems.append(
            f"nonce {nonce} is already dispatched; run `branch-reject request` again for a "
            "fresh prompt"
        )
    return problems


def admit_dispatch(call: DispatchCall, store: RejectStore) -> DispatchRecord:
    """Admit a reviewer dispatch and record it, unbound, or raise RejectRefusedError.

    The record is created exclusively, so of two parallel dispatches of one prompt only
    one is admitted. Never touches the ledger.
    """
    problems = dispatch_problems(call, store)
    nonce = prompt_nonce(call.prompt)
    if problems or nonce is None:
        raise RejectRefusedError("; ".join(problems))
    record = DispatchRecord(
        nonce=nonce, session_id=call.session_id, tool_use_id=call.tool_use_id, agent_id=""
    )
    store.create_dispatch(record)
    if store.stopped(nonce):
        # Replaced since it was judged: its answer could not count.
        store.remove_dispatch(nonce)
        raise RejectRefusedError(_REPLACED_REQUEST.format(nonce=nonce))
    return record


def bind_agent(
    store: RejectStore, nonce: str, *, session_id: str, tool_use_id: str, agent_id: str
) -> bool:
    """Fill the dispatch record's ``agent_id`` from PostToolUse; True when it bound.

    Binds only an unbound record whose session and ``tool_use_id`` match the call, and
    only to a non-empty agent id. Anything else is a no-op. Raises RejectError for a
    malformed nonce or an unreadable record.
    """
    record = store.read_dispatch(nonce)
    if record is None or record.agent_id or not agent_id:
        return False
    if (record.session_id, record.tool_use_id) != (session_id, tool_use_id):
        return False
    store.write_dispatch(DispatchRecord(nonce, session_id, tool_use_id, agent_id))
    return True


def release_dispatch(store: RejectStore, nonce: str, *, session_id: str, tool_use_id: str) -> bool:
    """Release a dispatch whose Agent call started no agent; True when it was released.

    The gate records a dispatch when it admits the call, before the harness runs it. A
    call the harness then rejects (an agent type that is not found) starts no agent, so
    its nonce would stay dispatched forever and the prompt could never run. Releases
    only an unbound record whose session and ``tool_use_id`` match the failed call, and
    only while the nonce's reviewer has not stopped: a bound or stopped dispatch ran an
    agent, and keeps the one-agent-per-nonce guarantee. Anything else is a no-op.
    Raises RejectError for a malformed nonce or an unreadable record.
    """
    record = store.read_dispatch(nonce)
    if record is None or record.agent_id or store.stopped(nonce):
        return False
    if (record.session_id, record.tool_use_id) != (session_id, tool_use_id):
        return False
    return store.remove_dispatch(nonce)


# --- the SubagentStop recorder ------------------------------------------------------

#: The outcomes of :func:`record_review_stop`.
STOP_RECORDED = "recorded"
STOP_WITHDRAWN = "withdrawn"
STOP_IGNORED = "ignored"

#: A reviewer transcript larger than this is not read; the stop records nothing.
_TRANSCRIPT_LIMIT = 64 << 20
_SAFE_AGENT_ID = re.compile(r"[A-Za-z0-9._-]+")
_SUPERSEDED = re.compile(
    r"(?P<reason>.*?)\s*(?:\[superseded-by:(?P<b>[^\]]*)\]|superseded-by:(?P<u>.*))"
)
_USER = "user"
_ASSISTANT = "assistant"
_TOOL_RESULT = "tool_result"
_TOOL_USE = "tool_use"
_TEXT = "text"


@dataclass(frozen=True)
class TranscriptFacts:
    """What the recorder reads from a reviewer agent's own transcript."""

    #: The first human turn's text; None when there is none or it is not plain text.
    first_user_text: str | None
    #: Every user record that is not machine traffic (``isMeta``) or a tool result.
    user_turns: int
    #: Each distinct ``message.model`` of an ``assistant`` record; "" for a missing one.
    models: tuple[str, ...]
    downgraded: bool
    #: The text blocks of the last ``assistant`` message that has any, joined by newlines.
    #: A message is written as one record for each block, all with the same message id.
    last_assistant_text: str | None
    #: True when any line is not a JSON object (for one, a half-written tail).
    damaged: bool
    #: The tool the transcript's last ``assistant`` record calls; empty when it calls none.
    last_call: str = ""
    #: True when a tool result is the last thing in it: the message after it is missing.
    unfinished: bool = False


@dataclass(frozen=True)
class ReviewStop:
    """What the recorder reads from one SubagentStop payload and the agent's meta.json."""

    session_id: str
    agent_id: str
    agent_type: str
    meta_agent_type: str
    #: ``meta.json``'s camelCase ``toolUseId``: the binding to the dispatching call.
    meta_tool_use_id: str
    stop_hook_active: bool
    #: The payload's ``last_assistant_message``.
    reply: str


def _is_human_turn(record: Mapping[str, Any]) -> bool:
    # Every agent-transcript record is ``isSidechain``, so that flag says nothing here.
    if record.get("type") != _USER or record.get("isMeta"):
        return False
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, list):
        # Counted unless every block is a tool result: over-counting refuses the verdict.
        return not content or any(
            not isinstance(block, dict) or block.get("type") != _TOOL_RESULT for block in content
        )
    return True


def _assistant_text(record: Mapping[str, Any]) -> str | None:
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list):
        return None
    texts = [
        block["text"]
        for block in content
        if isinstance(block, dict)
        and block.get("type") == _TEXT
        and isinstance(block.get("text"), str)
    ]
    return "\n".join(texts) if texts else None


def _called_tool(record: Mapping[str, Any]) -> str:
    """The name of the last tool an ``assistant`` record calls; empty when it calls none."""
    message = record.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    names = [
        str(block.get("name"))
        for block in (content if isinstance(content, list) else ())
        if isinstance(block, dict) and block.get("type") == _TOOL_USE
    ]
    return names[-1] if names else ""


def read_review_transcript(path: Path) -> TranscriptFacts:
    """Read the WHOLE agent transcript (a downgrade anywhere counts, not just the tail).

    Raises RejectError when the file cannot be read or exceeds the size limit.
    """
    try:
        if path.stat().st_size > _TRANSCRIPT_LIMIT:
            raise RejectError(f"{path} exceeds {_TRANSCRIPT_LIMIT} bytes")
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        raise RejectError(f"could not read {path}: {exc}") from exc
    first: str | None = None
    turns = 0
    models: list[str] = []
    downgraded = damaged = False
    texts: list[str] = []
    text_id: object = None
    last_call = ""
    unfinished = False
    for line in lines:
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except ValueError:
            damaged = True
            continue
        if not isinstance(record, dict):
            damaged = True
            continue
        if parse_fallback_payload(record) is not None:
            downgraded = True
        if record.get("type") == _USER and not record.get("isMeta"):
            unfinished = True
        if _is_human_turn(record):
            turns += 1
            if turns == 1:
                # A human turn need not carry an object ``message``; only a str counts.
                message = record.get("message")
                content = message.get("content") if isinstance(message, dict) else None
                first = content if isinstance(content, str) else None
        elif record.get("type") == _ASSISTANT:
            message = record.get("message")
            model = message.get("model") if isinstance(message, dict) else None
            model = model if isinstance(model, str) else ""
            # #661: Claude Code writes this on records that are no API response.
            if model != SYNTHETIC_MODEL and model not in models:
                models.append(model)
            unfinished = False
            last_call = _called_tool(record)
            text = _assistant_text(record)
            if text:
                message_id = message.get("id") if isinstance(message, dict) else None
                if message_id is None or message_id != text_id:
                    texts = []
                text_id = message_id
                texts.append(text)
    return TranscriptFacts(
        first_user_text=first,
        user_turns=turns,
        models=tuple(models),
        downgraded=downgraded,
        last_assistant_text="\n".join(texts) if texts else None,
        damaged=damaged,
        last_call=last_call,
        unfinished=unfinished,
    )


def _parse_tail(tail: str) -> tuple[str, str, tuple[str, ...]]:
    """``<decision>: <reason> [superseded-by: ...]`` -> (decision, reason, citations)."""
    decision, colon, rest = tail.partition(":")
    if not colon or decision not in DECISIONS:
        raise RejectRefusedError(f"no concede|keep decision in {tail!r}")
    rest = rest.strip()
    match = _SUPERSEDED.fullmatch(rest)
    if match is None:
        return decision, rest, ()
    citations = tuple((match.group("b") or match.group("u") or "").split())
    if not citations or not all(c.startswith((CITE_COMMIT, CITE_PATH)) for c in citations):
        raise RejectRefusedError(f"a superseded-by list cites only commit: or path: in {tail!r}")
    return decision, match.group("reason"), citations


def _parse_item(line: str, inventory: Inventory) -> Item:
    for kind, refs in ((KIND_COMMIT, inventory.commits), (KIND_PATH, inventory.paths)):
        if not line.startswith(f"{kind} "):
            continue
        body = line[len(kind) + 1 :]
        for ref in sorted(refs, key=len, reverse=True):
            if body.startswith(f"{ref} "):
                with suppress(RejectRefusedError):
                    decision, reason, cites = _parse_tail(body[len(ref) + 1 :])
                    return Item(kind, ref, decision, reason, cites)
    # The message reaches the log, so it counts the line and never quotes it.
    raise RejectRefusedError(
        f"a line of {len(line)} characters in the verdict block judges nothing in the inventory"
    )


def _parse_items(line: str, request: RejectRequest) -> list[Item]:
    """The items one verdict line judges: one, or a range of the inventory file's numbers.

    A range never concedes a file that is kept by default: its citation has to be its own.
    """
    inventory = request.inventory
    if not request.listing_sha256 or not line.startswith(_ITEMS_PREFIX):
        return [_parse_item(line, inventory)]
    spec, _, tail = line[len(_ITEMS_PREFIX) :].partition(" ")
    listed = [(KIND_COMMIT, sha) for sha in inventory.commits]
    listed += [(KIND_PATH, path) for path in inventory.paths]
    named = numbers(spec, len(listed))
    if named is None:
        raise RejectRefusedError(f"an items line names no numbers from 1 to {len(listed)}")
    decision, reason, cites = _parse_tail(tail)
    for number in named if len(named) > 1 and decision == DECISION_CONCEDE else ():
        kind, ref = listed[number - 1]
        if kind == KIND_PATH and is_keep_by_default(ref):
            raise RejectRefusedError(
                f"item {number} is a test, plan, doc or config file; conceding it needs a "
                "line of its own with its own citation"
            )
    return [Item(*listed[number - 1], decision, reason, cites) for number in named]


def parse_verdict_reply(reply: str, request: RejectRequest) -> tuple[tuple[Item, ...], str]:
    """The items and overall decision of a reviewer reply; raises RejectRefusedError.

    The reply must end with exactly one verdict block (whitespace only after it), whose
    header names the request's nonce and tip and whose lines each judge a commit or path
    of the request's inventory. When the request has an inventory file, the first line
    names its sha256 and a line may judge a range (:func:`_parse_items`). Any keep, on an
    item or overall, makes the verdict keep.
    """
    lines = [line.rstrip() for line in reply.rstrip().split("\n")]
    header = f"{VERDICT_BLOCK_START} nonce={request.nonce} tip={request.tip}"
    starts = [i for i, line in enumerate(lines) if line.startswith(f"{VERDICT_BLOCK_START} ")]
    if len(starts) != 1 or lines[starts[0]] != header:
        raise RejectRefusedError("the reply holds no single verdict block for this request")
    if lines[-1] != VERDICT_BLOCK_END or lines.count(VERDICT_BLOCK_END) != 1:
        raise RejectRefusedError("the verdict block is not the end of the reply")
    body = lines[starts[0] + 1 : -1]
    if not body or not body[-1].startswith("overall "):
        raise RejectRefusedError("the verdict block has no closing overall line")
    stated = body[-1][len("overall ") :]
    if stated not in DECISIONS:
        raise RejectRefusedError("the overall line says neither concede nor keep")
    lines = body[:-1]
    if request.listing_sha256:
        if not lines or lines[0] != f"{_INVENTORY_PREFIX}{request.listing_sha256}":
            raise RejectRefusedError("the verdict does not name the sha256 of this inventory")
        lines = lines[1:]
    items = tuple(item for line in lines for item in _parse_items(line, request))
    keep = stated == DECISION_KEEP or any(i.decision == DECISION_KEEP for i in items)
    return items, DECISION_KEEP if keep else DECISION_CONCEDE


def parse_decision_reply(reply: str, request: RejectRequest) -> tuple[str, str, str]:
    """Vote 3's decision, its reason and its cited work; raises RejectRefusedError (D4, D7).

    The reply must end with exactly one decision block naming the request's nonce and
    tip, holding exactly a non-empty ``reason`` line and a ``decision remove|complete``
    line; a ``complete`` adds a non-empty ``work`` line naming the plan task or issue that
    holds the completion work (resolved by :func:`record_review_stop`), a ``remove`` none.
    """
    lines = [line.rstrip() for line in reply.rstrip().split("\n")]
    header = f"{DECISION_BLOCK_START} nonce={request.nonce} tip={request.tip}"
    starts = [i for i, line in enumerate(lines) if line.startswith(f"{DECISION_BLOCK_START} ")]
    if len(starts) != 1 or lines[starts[0]] != header:
        raise RejectRefusedError("the reply holds no single decision block for this request")
    if lines[-1] != DECISION_BLOCK_END or lines.count(DECISION_BLOCK_END) != 1:
        raise RejectRefusedError("the decision block is not the end of the reply")
    body = lines[starts[0] + 1 : -1]
    if len(body) < 2 or not body[0].startswith("reason ") or not body[1].startswith("decision "):
        raise RejectRefusedError("the decision block is not one reason line and one decision line")
    reason = body[0][len("reason ") :].strip()
    decision = body[1][len("decision ") :]
    if not reason:
        raise RejectRefusedError("the decision block gives no reason")
    if decision not in DECIDER_DECISIONS:
        raise RejectRefusedError("the decision line says neither remove nor complete")
    if decision == DECISION_REMOVE:
        if len(body) != 2:
            raise RejectRefusedError("a remove decision block holds only a reason and a decision")
        return decision, reason, ""
    if len(body) != 3 or not body[2].startswith("work "):
        raise RejectRefusedError("a complete decision block must end with a work line")
    work = body[2][len("work ") :].strip()
    if not work:
        raise RejectRefusedError("the complete decision cites no completion work")
    return decision, reason, work


def _identified(
    store: RejectStore, stop: ReviewStop, facts: TranscriptFacts
) -> RejectRequest | None:
    """The request this stop is the dispatched reviewer of, or None."""
    agent_types = {stop.agent_type, stop.meta_agent_type}
    if len(agent_types) != 1 or not agent_types <= REVIEW_AGENT_TYPES:
        return None
    if not _SAFE_AGENT_ID.fullmatch(stop.agent_id) or facts.first_user_text is None:
        return None
    nonce = prompt_nonce(facts.first_user_text)
    if nonce is None:
        return None
    request = store.read_request(nonce)
    dispatch = store.read_dispatch(nonce)
    if request is None or dispatch is None:
        return None
    if stop.agent_type != agent_type_for(request.vote):
        return None
    if prompt_digest(facts.first_user_text) != request.prompt_sha256:
        return None
    if not stop.session_id or not stop.meta_tool_use_id:
        return None
    if (dispatch.session_id, dispatch.tool_use_id) != (stop.session_id, stop.meta_tool_use_id):
        return None
    if dispatch.agent_id and dispatch.agent_id != stop.agent_id:
        return None
    return request


def _lines(text: str) -> list[str]:
    """The lines of ``text`` with neither blank ones nor the whitespace at their ends."""
    return [line.rstrip() for line in text.splitlines() if line.strip()]


def _mismatch(facts: TranscriptFacts, reply: str) -> tuple[str, str]:
    """``(failure, detail)`` when ``reply`` is not the transcript's final message; else empty.

    Blank lines and whitespace at the end of a line are no difference: the two sources join
    the blocks of one message in their own ways. The detail never quotes either text.
    """
    if facts.damaged:
        return FAILURE_DAMAGED_TRANSCRIPT, "a line of the reviewer's transcript is not JSON"
    written = facts.last_assistant_text or ""
    if facts.last_assistant_text is not None and _lines(written) == _lines(reply):
        return "", ""
    if facts.unfinished:
        return (
            FAILURE_UNFINISHED_TRANSCRIPT,
            "the reviewer's transcript ends in a tool result, so its last message was not "
            "written yet when it stopped",
        )
    same = next(
        (at for at, (a, b) in enumerate(zip(written, reply, strict=False)) if a != b),
        min(len(written), len(reply)),
    )
    ended = (
        f"; the reviewer ended in a call of the tool {facts.last_call}" if facts.last_call else ""
    )
    return (
        FAILURE_REPLY_MISMATCH,
        f"the reply has {len(reply)} characters, the last message in the transcript has "
        f"{len(written)} characters, and they differ from character {same + 1}{ended}",
    )


def _record_failure(store: RejectStore, request: RejectRequest, reason: str, *, now: float) -> None:
    store.write_failure(
        FailureRecord(
            nonce=request.nonce,
            reason=reason,
            branch=request.branch,
            tip=request.tip,
            recorded_at=now,
        )
    )


def _withdraw(store: RejectStore, request: RejectRequest, *, now: float) -> str:
    """Withdraw the nonce's verdict; a verdict on file is recorded as withdrawn first.

    The withdrawal is recorded BEFORE the verdict is removed: a crash between the two
    steps then leaves vote 3 closed on the tip, never a missing verdict with no record,
    which would let a new decider be requested.
    """
    if store.read_verdict(request.nonce) is not None:
        _record_failure(store, request, FAILURE_WITHDRAWN_VERDICT, now=now)
    # A withdrawn complete leaves no completion work; the failure above already voids
    # the record for every reader, so a crash here cannot leave it holding the work.
    store.withdraw_completion(request.nonce)
    store.withdraw_verdict(request.nonce)
    return STOP_WITHDRAWN


def record_review_stop(
    store: RejectStore, stop: ReviewStop, facts: TranscriptFacts, *, now: float, lookups: Lookups
) -> str:
    """Record a reviewer's verdict from its stop; returns a ``STOP_*`` outcome.

    A verdict counts only from a clean, FINAL stop. The first stop of an identified
    reviewer takes an exclusive ``stops/<nonce>`` marker before anything else; any later
    stop, or one with ``stop_hook_active`` (a stop hook blocked an earlier one), withdraws
    the nonce's verdict and, when one was on file, records a ``withdrawn-verdict`` failure:
    the withdrawal closes vote 3 on the tip and makes vote 2 count as keep. The verdict id is the nonce, so a nonce has
    at most one verdict. A keep record is never withdrawn: it only restricts. A first
    stop with a damaged transcript, a reply that differs from it, or an unparseable
    reply writes a ``failures/<nonce>`` record, which also only restricts. So does a
    vote-3 ``complete`` whose cited work does not resolve through ``lookups``
    (:func:`resolve_citation`): every KEEP that holds a branch has cited completion work.

    Never writes the dispatch record's agent id and never touches the ledger. Raises
    RejectError when a record cannot be read or written.
    """
    request = _identified(store, stop, facts)
    if request is None:
        _LOG.warning(
            "branch-reject reviewer stop ignored: no request in %s is the one this agent was "
            "dispatched with",
            store.root,
        )
        return STOP_IGNORED

    def ignored(failure: str, detail: str) -> str:
        """Record why there is no verdict, and name it in the log."""
        _record_failure(store, request, failure, now=now)
        _LOG.warning(
            "branch-reject reviewer stop ignored for request %s: %s (%s)",
            request.nonce[:12],
            failure,
            detail,
        )
        return STOP_IGNORED

    first = store.mark_stop(request.nonce)
    if not first or stop.stop_hook_active:
        return _withdraw(store, request, now=now)
    failure, detail = _mismatch(facts, stop.reply)
    if failure:
        return ignored(failure, detail)
    listing = store.listing_problem(request)
    if listing:
        return ignored(FAILURE_UNPARSEABLE_REPLY, listing)
    reason = ""
    work = ""
    try:
        if request.vote == VOTE_DECIDE:
            items: tuple[Item, ...] = ()
            overall, reason, work = parse_decision_reply(stop.reply, request)
        else:
            items, overall = parse_verdict_reply(stop.reply, request)
    except RejectRefusedError as exc:
        return ignored(FAILURE_UNPARSEABLE_REPLY, str(exc))
    if work:
        try:
            resolve_citation(work, lookups)
        except RejectRefusedError as exc:
            return ignored(FAILURE_UNCITED_COMPLETE, str(exc))
    verdict = Verdict(
        verdict_id=request.nonce,
        nonce=request.nonce,
        branch=request.branch,
        tip=request.tip,
        default_sha=request.default_sha,
        inventory=request.inventory,
        items=items,
        overall=overall,
        issued_at=now,
        reviewer=Reviewer(
            session_id=stop.session_id,
            agent_id=stop.agent_id,
            models=facts.models,
            downgraded=facts.downgraded,
            fork=False,
            user_turns=facts.user_turns,
            reply_sha256=hashlib.sha256(stop.reply.encode("utf-8")).hexdigest(),
        ),
        remote=request.remote,
        vote=request.vote,
        reason=reason,
    )
    if overall == DECISION_KEEP:
        kept = [i.reason for i in items if i.decision == DECISION_KEEP]
        store.write_keep(
            KeepRecord(
                verdict_id=request.nonce,
                branch=request.branch,
                tip=request.tip,
                commits=request.inventory.commits,
                reasons=tuple(dict.fromkeys(kept or (i.reason for i in items))),
                recorded_at=now,
            )
        )
    if not store.create_verdict(verdict):
        return _withdraw(store, request, now=now)
    if verdict.vote == VOTE_DECIDE and overall == DECISION_COMPLETE:
        # Only a vote-3 complete creates completion work; a vote-2 keep only calls vote 3.
        store.write_completion(
            CompletionKeep(
                verdict_id=request.nonce,
                branch=request.branch,
                tip=request.tip,
                commits=request.inventory.commits,
                remote=request.remote,
                recorded_at=now,
                citation=work,
            )
        )
    return STOP_RECORDED


def clean_reasons(text: str) -> str:
    """The requester's reasons for removing a branch, validated (vote 1, Plan 00637 D1).

    Surrounding whitespace is dropped. Raises RejectRefusedError, naming the fix, for
    empty text, text over ``MAX_REASONS_CHARS`` characters, or any control character
    (a newline included), so the stored reasons can be quoted on one line.
    """
    reasons = text.strip()
    if not reasons:
        raise RejectRefusedError(
            "no reasons given; say why this branch should be deleted "
            "(`branch-reject request <name> --reasons '<why>'`)"
        )
    if len(reasons) > MAX_REASONS_CHARS:
        raise RejectRefusedError(
            f"the reasons are {len(reasons)} characters; shorten them to at most "
            f"{MAX_REASONS_CHARS}"
        )
    _check_quotable("reasons", reasons)
    return reasons


def _check_quotable(label: str, text: str) -> None:
    if STORE_MARKER in text:
        # The store line is the daemon's alone: quoted text carrying it could name a
        # store of the caller's choosing (#895). A stored earlier keep reason that
        # contains the marker also lands here, so compose raises for that branch.
        raise RejectRefusedError(
            f"{label} {text!r} carries the review store marker; the review prompt names "
            "its own store, so quoted text may not"
        )
    for char in text:
        if unicodedata.category(char) in _REFUSED_CATEGORIES:
            raise RejectRefusedError(
                f"{label} {text!r} holds a control character (U+{ord(char):04X}); the "
                "review prompt cannot quote it, so this work cannot be reviewed"
            )


@dataclass(frozen=True)
class _Subject:
    """The checked, quotable description of the work a vote judges."""

    described: str
    #: What a removal deletes, as a sentence names it.
    noun: str
    route_lines: tuple[str, ...]
    inventory_lines: tuple[str, ...]


def _subject(
    *,
    branch: str,
    tip: str,
    default_sha: str,
    commits: Sequence[tuple[str, str]],
    paths: Sequence[str],
    remote: str,
    pr_number: int | None,
    retire: bool,
    bases: Sequence[tuple[str, str]] = (),
    held: Sequence[UpstreamHold] = (),
    listing: Listing | None = None,
) -> _Subject:
    """What every vote's prompt states about the work; raises on any unquotable text."""
    _check_quotable("branch", branch)
    if remote and pr_number is None and not retire:
        raise RejectError("a remote-scope review prompt needs the closed pull request's number")
    described = f"branch `{branch}`"
    noun = "branch"
    route_lines: list[str] = []
    worktree = worktree_vote.name_of(branch)
    if worktree is not None:
        noun = "worktree"
        described = f"worktree `{worktree}`, its uncommitted changes and untracked files included,"
        route_lines = [
            "",
            f"No ref holds {tip}: it was made from the files as they were when this vote was "
            "asked for, on top of the worktree's own commit. A file git ignores is not in it. "
            "The whole of it, read-only: "
            f"`git log --patch {default_sha}..{tip}`. Removing the worktree deletes these "
            "changes, and the daemon keeps no copy of them.",
        ]
    if remote:
        ref = subject_ref(branch, remote)
        carried = (
            f"whose pull request #{pr_number} was closed without being merged,"
            if pr_number is not None
            else "which no closed pull request carries at this tip,"
        )
        described = f"remote branch `{remote}/{branch}` (ref `{ref}`), {carried}"
        route_lines = [
            "",
            "The whole unmerged change, read-only: "
            f"`git log --patch {default_sha}..{tip}`. Removing this work deletes the "
            "remote branch, and the daemon keeps no copy of it.",
        ]
    for sha, _ in commits:
        _check_quotable("commit", sha)
    # A subject is git's text, not the requester's: refusing it would close the
    # no-value route for the branch (#1016), so it is shown escaped instead.
    commits = [(sha, _escaped(subject)) for sha, subject in commits]
    for path in paths:
        _check_quotable("path", path)
        if path.startswith('"'):
            # ls-tree C-quotes a name holding a control character or a quote, so the
            # inventory carries the quoted form; it is refused like the raw character.
            raise RejectRefusedError(
                f"path {path} is git-quoted (it holds a control character or a quote); "
                "the review prompt cannot quote it, so this work cannot be reviewed"
            )
    where = "any of those refs" if bases else "the default branch"
    if listing is None:
        items = [
            f"Commits not on {where}:",
            *([f"- {sha} {subject}" for sha, subject in commits] or ["- (none)"]),
            f"Files whose content exists nowhere on {where}:",
            *([f"- {path}" for path in paths] or ["- (none)"]),
        ]
    else:
        _check_quotable("inventory file", str(listing.path))
        items = [
            f"The {noun} has {len(commits)} commits not on {where} and {len(paths)} files whose "
            f"content exists nowhere on {where}. They are listed, one numbered item per line, "
            f"in the file {listing.path} (sha256 {listing.sha256}). Read the whole file, in "
            "parts if it is long, before you answer.",
        ]
    inventory_lines = ["", *items, *_held_lines(held)]
    return _Subject(described, noun, tuple(route_lines), tuple(inventory_lines))


def _held_lines(held: Sequence[UpstreamHold]) -> list[str]:
    """What was left out of the lists because another remote holds it (#1127)."""
    lines: list[str] = []
    for hold in held:
        _check_quotable("upstream ref", hold.ref)
        _check_quotable("upstream sha", hold.sha)
        noun = "commit" if hold.commits == 1 else "commits"
        lines.append(
            f"Not listed: {hold.commits} {noun} that `{hold.ref}` holds at {hold.sha}, read from "
            "that remote for this request. Removing the branch does not lose them, and they "
            "need no answer."
        )
    return lines


def _measured_against(
    default_sha: str, bases: Sequence[tuple[str, str]], *, fetched: bool = True, unread: str = ""
) -> str:
    """What the inventory was measured against, each ref named with its SHA (#908).

    ``unread`` is why the further bases could not be read (#963); the line then says
    the local default alone was used, so work held elsewhere may be listed as own work.
    """
    if unread:
        _check_quotable("bases failure", unread)
        return (
            f"the local default branch alone at {default_sha}: the further bases could not "
            f"be read ({unread}), so the remote default and the integration lines were not "
            "used and work already held on one of them may be listed as the branch's own"
        )
    if not bases:
        return f"the default branch at {default_sha}"
    for ref, sha in bases:
        _check_quotable("base ref", ref)
        _check_quotable("base sha", sha)
    named = "; ".join(f"`{ref}` at {sha}" for ref, sha in bases)
    state = "just fetched" if fetched else "as last fetched (the fetch failed)"
    return f"the default branch at {default_sha} and these refs, {state}: {named}"


def _read_only_line(default_sha: str, tip: str) -> str:
    return (
        "Read the work with read-only git commands only, for example `git show <sha>` and "
        f"`git diff {default_sha} {tip} -- <path>`. Change no file, branch or ref."
    )


def _store_lines(store: Path | None) -> list[str]:
    """The prompt's store line (#895): the second line, naming the store the request is in."""
    if store is None:
        return []
    _check_quotable("store", str(store))
    return [f"{STORE_MARKER}{store}"]


def compose_prompt(
    *,
    nonce: str,
    branch: str,
    tip: str,
    default_sha: str,
    commits: Sequence[tuple[str, str]],
    paths: Sequence[str],
    reasons: str,
    earlier: Sequence[KeepRecord] = (),
    remote: str = "",
    pr_number: int | None = None,
    retire: bool = False,
    evidence: str = "",
    bases: Sequence[tuple[str, str]] = (),
    bases_fetched: bool = True,
    bases_unread: str = "",
    store: Path | None = None,
    held: Sequence[UpstreamHold] = (),
    listing: Listing | None = None,
) -> str:
    """The exact vote-2 (defender) prompt; raises RejectRefusedError on unquotable text.

    ``store`` is the state store the request is written to; when given it is the prompt's
    second line (:func:`_store_lines`), and the prompt is byte-identical to one composed
    without it apart from that line.

    Composed from git facts and the stored keep history. The caller's own words in it are
    vote 1's reasons and the reason of a ``branch-reject completed``, each named as theirs.
    Deterministic and without a trailing newline, so its sha256 is a stable identity.
    A remote-scope prompt (``remote`` set) names the tracking ref and the closed pull
    request by NUMBER only (its title is caller text), and raises RejectError without
    one unless ``retire`` (no closed pull request carries the tip); a local prompt is
    unchanged by these parameters. ``evidence`` is a daemon-composed line (unresolved
    review threads) quoted to the defender (D5). ``earlier`` are the keep records on the
    same work (:func:`related_keeps`), rendered by :func:`_earlier_review_lines`.
    ``bases`` are the further refs the inventory was measured against, each named with
    its SHA (:func:`_measured_against`).
    """
    stated = clean_reasons(reasons)
    subject = _subject(
        branch=branch,
        tip=tip,
        default_sha=default_sha,
        commits=commits,
        paths=paths,
        remote=remote,
        pr_number=pr_number,
        retire=retire,
        bases=bases,
        held=held,
        listing=listing,
    )
    for keep in earlier:
        _check_quotable("earlier keep branch", keep.branch)
        for reason in keep.reasons:
            _check_quotable("earlier keep reason", reason)
    lines = [
        f"{PROMPT_MARKER}{nonce}",
        *_store_lines(store),
        "",
        f"You are the DEFENDER of the unmerged work on {subject.described} at tip {tip}, "
        "measured against "
        f"{_measured_against(default_sha, bases, fetched=bases_fetched, unread=bases_unread)}. "
        "The session that asked for "
        f"its removal gave these reasons: {stated}",
        "",
        "Make the strongest honest case for keeping this work against those reasons. "
        "Answer `keep` for an item you can defend with evidence from its content, and "
        f"`concede` only for an item you cannot. If you concede every item, the {subject.noun} is "
        "deleted. Doubt means keep.",
        "",
        "Concede a test, plan or journal file, documentation or configuration only if you "
        "cite what supersedes it on the default branch, and never work a plan or journal "
        "describes as wanted.",
        "",
        _read_only_line(default_sha, tip),
        *subject.route_lines,
    ]
    if evidence:
        lines += ["", f"Evidence the daemon found: {_quotable(evidence)}"]
    lines += subject.inventory_lines
    if earlier:
        lines += [
            "",
            *_earlier_review_lines(earlier),
            "A concede verdict must answer each of them.",
        ]
    if listing is None:
        lines += [
            "",
            "Reply with exactly this block and nothing after it: one line per commit and per "
            "file listed above, each with a reason. A superseded-by list cites commits or "
            "paths on the default branch.",
            f"{VERDICT_BLOCK_START} nonce={nonce} tip={tip}",
            "commit <sha> concede|keep: <reason> [superseded-by: commit:<sha> path:<path> ...]",
            "path <path> concede|keep: <reason> [superseded-by: ...]",
        ]
    else:
        lines += [
            "",
            "Reply with exactly this block and nothing after it. An items line judges the "
            "items with those numbers (for example `items 1-40,55`) for one shared reason; "
            f"every number from 1 to {listing.items} is on exactly one line. A test, plan or "
            "journal file, documentation or configuration is conceded only on a line of its "
            "own, with its own citation. A superseded-by list cites commits or paths on the "
            "default branch.",
            f"{VERDICT_BLOCK_START} nonce={nonce} tip={tip}",
            f"{_INVENTORY_PREFIX}{listing.sha256}",
            f"{_ITEMS_PREFIX}<numbers> concede|keep: <reason> "
            "[superseded-by: commit:<sha> path:<path> ...]",
        ]
    lines += ["overall concede|keep", VERDICT_BLOCK_END]
    return "\n".join(lines)


#: The most characters the earlier-review section of a defender prompt may take (#880).
EARLIER_REVIEWS_MAX_CHARS = 4000
#: Room kept inside the bound for the line that counts and names what is left unquoted.
_EARLIER_OMISSION_RESERVE = 600
#: The longest one quoted reason may be; a longer one is clipped, never dropped.
_EARLIER_REASON_MAX_CHARS = 500
#: The longest a branch name may be in a review's reference line.
_EARLIER_BRANCH_MAX_CHARS = 60
#: The most omitted review ids named on the omission line.
_EARLIER_OMITTED_IDS_SHOWN = 10
_CLIPPED = " ...(clipped; the rest stands)"
_ALL_QUOTED = ": its reasons are quoted in this list."
_NOT_QUOTED = ": its reasons are not all quoted (see the count below)."


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - len(_CLIPPED)] + _CLIPPED


def _earlier_review_lines(earlier: Sequence[KeepRecord]) -> list[str]:
    """The earlier keep reviews, oldest first: each named once, each distinct reason quoted once.

    A stack's later branch shares the earlier commits, so every earlier keep is the same
    work and repeats the earlier reasons; quoting them per record grew each prompt by the
    whole history. A reason belongs to the NEWEST review that gave it, the one the budget
    reaches first, so the reasons every keep repeats are the first quoted. A review is
    said to have its reasons quoted only when every one of them is printed in the list.

    The section stays within :data:`EARLIER_REVIEWS_MAX_CHARS`. The budget goes to the
    newest reviews first, one reason at a time, each reason clipped to
    :data:`_EARLIER_REASON_MAX_CHARS`. What does not fit is counted, its reviews named, and
    stated as standing: the defender reads only git, so it could never follow a pointer,
    and an unquoted reason must push towards keep, never towards a concede.
    """
    intro = "Earlier reviews judged this work worth keeping (each named once, each reason once):"
    ordered = sorted(earlier, key=lambda record: (record.recorded_at, record.verdict_id))
    seen: set[str] = set()
    owned: list[tuple[KeepRecord, str, list[str]]] = []
    for keep in reversed(ordered):
        fresh = [r for r in dict.fromkeys(keep.reasons) if r not in seen]
        seen.update(fresh)
        branch = _clip(keep.branch, _EARLIER_BRANCH_MAX_CHARS)
        named = f"- review {keep.verdict_id} ({branch} at {keep.tip[:12]}, "
        named += f"{_date(keep.recorded_at)})"
        owned.append((keep, named, fresh))
    owned.reverse()
    budget = EARLIER_REVIEWS_MAX_CHARS - _EARLIER_OMISSION_RESERVE - len(intro) - 1
    used = 0
    shown: dict[str, list[str]] = {}
    printed: set[str] = set()
    omitted_reasons = 0
    omitted_ids: list[str] = []
    for keep, named, fresh in reversed(owned):
        header_cost = len(named) + len(_NOT_QUOTED) + 1
        if used + header_cost > budget:
            omitted_reasons += len(fresh)
            omitted_ids.append(keep.verdict_id)
            continue
        used += header_cost
        quoted: list[str] = []
        for reason in fresh:
            line = f"  - {_clip(reason, _EARLIER_REASON_MAX_CHARS)}"
            if used + len(line) + 1 > budget:
                omitted_reasons += 1
                continue
            quoted.append(line)
            printed.add(reason)
            used += len(line) + 1
        shown[keep.verdict_id] = quoted
    lines = [intro]
    for keep, named, fresh in owned:
        if keep.verdict_id not in shown:
            continue
        quoted = shown[keep.verdict_id]
        if len(quoted) < len(fresh) or not printed.issuperset(keep.reasons):
            suffix = _NOT_QUOTED
        elif not fresh:
            suffix = _ALL_QUOTED
        else:
            suffix = ":"
        lines += [named + suffix, *quoted]
    if omitted_reasons or omitted_ids:
        lines.append(_omission_line(omitted_reasons, list(reversed(omitted_ids))))
    return lines


def _omission_line(reasons: int, review_ids: list[str]) -> str:
    """The line that counts the earlier keep reasons the bound left out and names their reviews."""
    text = (
        f"- {reasons} more earlier keep reason(s) are not quoted "
        f"(over the {EARLIER_REVIEWS_MAX_CHARS}-character bound)"
    )
    if review_ids:
        named = ", ".join(review_ids[:_EARLIER_OMITTED_IDS_SHOWN])
        more = len(review_ids) - _EARLIER_OMITTED_IDS_SHOWN
        text += f"; reviews not shown: {named}" + (f" and {more} more" if more > 0 else "")
    return text + ". Doubt means keep: do not concede an item one of them may cover."


_NAMED_ESCAPES = {"\t": "\\t", "\n": "\\n", "\r": "\\r"}


def _escaped(text: str) -> str:
    """``text`` with every character a prompt refuses written as a Python-style escape.

    For text the reviewer should still be able to read (a commit subject holding an
    ANSI colour escape shows as ``\\x1b[34m``), where ``_quotable``'s ``?`` would hide
    what the character was. The result holds no refused character.
    """
    shown: list[str] = []
    for char in text:
        if unicodedata.category(char) not in _REFUSED_CATEGORIES:
            shown.append(char)
        elif char in _NAMED_ESCAPES:
            shown.append(_NAMED_ESCAPES[char])
        elif ord(char) <= 0xFF:
            shown.append(f"\\x{ord(char):02x}")
        elif ord(char) <= 0xFFFF:
            shown.append(f"\\u{ord(char):04x}")
        else:
            shown.append(f"\\U{ord(char):08x}")
    return "".join(shown)


def _quotable(text: str) -> str:
    """``text`` with every character a prompt refuses replaced by ``?``.

    For an earlier AGENT's words (vote 2's reasons): refusing them would leave vote 3
    unable to run at all, so they are neutralised rather than refused.
    """
    return "".join(
        "?" if unicodedata.category(char) in _REFUSED_CATEGORIES else char for char in text
    )


def _defence_lines(defence: Verdict) -> list[str]:
    """Vote 2's answer to each item, as the decider reads it."""
    return [
        f"- {item.kind} {item.ref} {item.decision}: {_quotable(item.reason)}"
        for item in defence.items
    ]


def _removed_copy(remote: str, noun: str) -> str:
    """What a removal deletes in the scope ``remote``: a vote covers one copy (GitHub #866)."""
    if remote:
        return "deletes the branch on the remote only, not a local copy"
    if noun != "branch":
        return f"deletes the {noun} with these changes"
    return "deletes the local branch only, not a copy on a remote"


def compose_decider_prompt(
    *,
    nonce: str,
    branch: str,
    tip: str,
    default_sha: str,
    commits: Sequence[tuple[str, str]],
    paths: Sequence[str],
    reasons: str,
    defence: Verdict | None,
    evidence: str,
    remote: str = "",
    pr_number: int | None = None,
    retire: bool = False,
    bases: Sequence[tuple[str, str]] = (),
    bases_fetched: bool = True,
    bases_unread: str = "",
    store: Path | None = None,
    held: Sequence[UpstreamHold] = (),
    listing: Listing | None = None,
) -> str:
    """The exact vote-3 (decider) prompt: inventory, vote 1 and vote 2 (Plan 00637 D4).

    ``store`` as in :func:`compose_prompt`.

    ``defence`` is the vote-2 verdict being decided; None when none is on file,
    which counts as keep (D6). ``evidence`` says why vote 3 runs. ``bases`` as in
    :func:`compose_prompt`. Deterministic and without a trailing newline, like
    :func:`compose_prompt`.
    """
    stated = clean_reasons(reasons)
    subject = _subject(
        branch=branch,
        tip=tip,
        default_sha=default_sha,
        commits=commits,
        paths=paths,
        remote=remote,
        pr_number=pr_number,
        retire=retire,
        bases=bases,
        held=held,
        listing=listing,
    )
    if defence is None:
        vote_two = [f"Vote 2 has no verdict on file ({_quotable(evidence)}); that counts as keep."]
    else:
        vote_two = [
            "Vote 2, a defender asked to make the strongest case for keeping the work, "
            f"answered {defence.overall}"
            + (":" if listing is None else "; its answers are at the end of the inventory file."),
            *([] if listing is not None else _defence_lines(defence)),
        ]
        if evidence:
            vote_two += ["", f"Evidence the daemon found: {_quotable(evidence)}"]
    lines = [
        f"{PROMPT_MARKER}{nonce}",
        *_store_lines(store),
        "",
        f"You are vote 3, the final DECIDER on the unmerged work on {subject.described} at "
        f"tip {tip}, measured against "
        f"{_measured_against(default_sha, bases, fetched=bases_fetched, unread=bases_unread)}.",
        "",
        f"Vote 1, the session that asked for its removal, gave these reasons: {stated}",
        "",
        *vote_two,
        "",
        "Read the work itself and weigh both votes. Answer `complete` if the work holds "
        "value worth finishing and merging, and `remove` if it does not. Your decision is "
        f"final for this tip: `remove` {_removed_copy(remote, subject.noun)}, and the "
        "daemon keeps no copy; `complete` makes finishing it tracked work. Doubt means "
        "complete. A `complete` must cite where that work is tracked, on a `work` line: "
        "an existing plan (`Plan NNNNN Task X.Y`) or GitHub issue (`#N`); one that names "
        "neither, or names one that does not exist, is not recorded. Omit the `work` line "
        "on `remove`.",
        "",
        _read_only_line(default_sha, tip),
        *subject.route_lines,
        *subject.inventory_lines,
        "",
        "Reply with exactly this block and nothing after it, the reason on one line.",
        f"{DECISION_BLOCK_START} nonce={nonce} tip={tip}",
        "reason <why, on one line>",
        "decision remove|complete",
        "work <only on complete: the plan task or issue holding the completion work>",
        DECISION_BLOCK_END,
    ]
    return "\n".join(lines)


def commit_subjects(repo: Path, shas: Sequence[str]) -> dict[str, str]:
    """Each commit's subject line; raises RejectError when any is missing."""
    if not shas:
        return {}
    out = _git_out(repo, "log", "--no-walk=unsorted", "--format=%H%x00%s", *shas)
    subjects: dict[str, str] = {}
    for record in out.split("\n"):
        if record:
            sha, _, subject = record.partition("\x00")
            subjects[sha] = subject
    missing = sorted(set(shas) - set(subjects))
    if missing:
        raise RejectError(f"git log did not report the subject of {missing}")
    return subjects


@dataclass(frozen=True)
class IssuedRequest:
    """A stored request and the exact prompt its reviewer must be dispatched with."""

    request: RejectRequest
    prompt: str


def issue_requests(
    repo: Path,
    branch: str,
    route: RejectRoute,
    *,
    reasons: str,
    remote: str = "",
    pr_number: int | None = None,
    retire: bool = False,
    decider_required: str = "",
) -> list[IssuedRequest]:
    """Admit the next vote on ``branch`` and store one request per agent it needs.

    The vote is :func:`plan_vote`'s: vote 2 (one defender, whatever the removal rate,
    D5) or vote 3 (one decider, answering vote 2).
    ``decider_required`` is daemon-composed evidence (unresolved review threads) that
    makes vote 3 required even on a concession and is quoted to both votes (D5).
    Re-running it after a vote ended with no verdict dispatches that vote again (D6).

    ``reasons`` is vote 1, the requester's own statement of why the branch should be
    deleted (:func:`clean_reasons`); empty, over-long or control-character text
    refuses before anything is read or stored.

    One nonce binds one reviewer agent, so a review needing two reviewers mints two
    requests. The caller must already have classified the branch as ``unproven`` with
    no refusal (for a remote scope, :mod:`branch_reject_remote` does). Raises
    RejectRefusedError when admission refuses and RejectError when a fact cannot be
    read; nothing is stored in either case. Never touches the ledger.
    """
    stated = clean_reasons(reasons)
    finding = route.text_finding(stated)
    if finding:
        raise RejectRefusedError(
            f"the reasons {finding}; reword them, since a removal copies them into the "
            "tracked ledger"
        )
    if route.default_ref is None:
        raise RejectError("a review request needs the resolved default branch")
    default_ref = route.default_ref
    # Read first: a damaged ledger refuses before anything is stored.
    entries = read_ledger_entries(route.ledger_path)
    tip = branch_tip(repo, branch, remote=remote)
    default_sha = _resolve(repo, _full_ref(default_ref))
    also = without_subject(route.also_refs, branch)
    bases = resolved_bases(repo, also)
    held = upstream_holds(
        repo, branch, tip, [default_sha, *(sha for _, sha in bases)], route.upstream_remotes
    )
    inventory = compute_inventory(
        repo, branch, default_ref, remote=remote, also=tuple(ref for ref, _ in bases), held=held
    )
    current = branch_tip(repo, branch, remote=remote)
    moved = (current, _resolve(repo, _full_ref(default_ref))) != (tip, default_sha)
    if moved or resolved_bases(repo, also) != bases:
        raise RejectError("the branch or a base moved while the inventory was computed")
    plan = plan_vote(
        route.store,
        branch,
        tip,
        inventory,
        remote=remote,
        decider_required=decider_required,
        now=route.now,
        keep_days=route.completion_days,
        lifetime_hours=route.config.verdict_lifetime_hours,
        problems_of=_usability(
            repo,
            route,
            used_state(entries, route.store, now=route.now, config=route.config, remote=remote),
            default_ref,
        ),
    )
    subjects = commit_subjects(repo, inventory.commits)
    listed = [(sha, subjects[sha]) for sha in inventory.commits]
    required = DEFENDERS_PER_VOTE
    earlier = related_keeps(branch, tip, inventory, route.store.keeps())
    issued: list[IssuedRequest] = []
    listings: list[Listing] = []
    for _ in range(required):
        nonce = new_id()
        defence = plan.answers if plan.vote == VOTE_DECIDE else None
        listing = listing_for(
            route.store.listing_path(nonce),
            [
                *(f"{KIND_COMMIT} {sha} {_escaped(subject)}" for sha, subject in listed),
                *(f"{KIND_PATH} {path}" for path in inventory.paths),
            ],
            [] if defence is None else ["Vote 2 answered:", *_defence_lines(defence)],
        )
        if plan.vote == VOTE_DECIDE:
            prompt = compose_decider_prompt(
                nonce=nonce,
                branch=branch,
                tip=tip,
                default_sha=default_sha,
                commits=listed,
                paths=inventory.paths,
                reasons=stated,
                defence=plan.answers,
                evidence=plan.evidence,
                remote=remote,
                pr_number=pr_number,
                retire=retire,
                bases=bases,
                bases_fetched=route.bases_fetched,
                bases_unread=route.bases_unread,
                store=route.store.root,
                held=inventory.held,
                listing=listing,
            )
        else:
            prompt = compose_prompt(
                nonce=nonce,
                branch=branch,
                tip=tip,
                default_sha=default_sha,
                commits=listed,
                paths=inventory.paths,
                earlier=earlier,
                reasons=stated,
                remote=remote,
                pr_number=pr_number,
                retire=retire,
                evidence=plan.evidence,
                bases=bases,
                bases_fetched=route.bases_fetched,
                bases_unread=route.bases_unread,
                store=route.store.root,
                held=inventory.held,
                listing=listing,
            )
        request = RejectRequest(
            nonce=nonce,
            branch=branch,
            tip=tip,
            default_sha=default_sha,
            inventory=inventory,
            reviewers_required=required,
            prompt_sha256=prompt_digest(prompt),
            created_at=route.now,
            remote=remote,
            reasons=stated,
            vote=plan.vote,
            answers=plan.answers.verdict_id if plan.answers is not None else "",
            listing_sha256="" if listing is None else listing.sha256,
        )
        issued.append(IssuedRequest(request=request, prompt=prompt))
        if listing is not None:
            listings.append(listing)
    for listing in listings:
        route.store.write_listing(listing)
    if plan.vote == VOTE_DECIDE:
        _close_unanswered(route.store, tip, remote=remote, now=route.now)
    for item in issued:
        route.store.write_request(item.request)
    return issued


# --- the main checkout ---------------------------------------------------------------


def main_checkout(repo: Path) -> Path:
    """The MAIN checkout of ``repo``'s repository; raises RejectError when there is none."""
    if _git_out(repo, "rev-parse", "--is-bare-repository").strip() == "true":
        raise RejectError(f"{repo} is a bare repository; there is no main checkout")
    common = Path(_git_out(repo, "rev-parse", "--path-format=absolute", "--git-common-dir").strip())
    if common.name != _GIT_DIR_NAME:
        raise RejectError(f"the git common directory {common} is not a checkout's .git")
    return common.parent.resolve()


# --- the ledger ----------------------------------------------------------------------


@dataclass(frozen=True)
class LedgerLine:
    """One removal, as the tracked ledger records it (RULINGS.md Q8)."""

    branch: str
    tip: str
    default_sha: str
    verdict_ids: tuple[str, ...]
    reviewer_agent_ids: tuple[str, ...]
    reviewer_models: tuple[str, ...]
    reply_sha256s: tuple[str, ...]
    removed_at: float
    #: The removal's scope: empty for a local branch, else the remote (N763).
    remote: str = ""
    #: Vote 1: why the requester wanted the branch gone (Plan 00637 Phase 4, D1).
    reasons: str = ""
    #: Made while the open pool was over its cap: it never counts toward ``refuse_after``.
    #: A line written before the flag existed has none, and counts.
    backlog: bool = False

    def to_dict(self) -> dict[str, Any]:
        return _with_backlog(_with_remote(self._payload(), self.remote), self.backlog)

    def _payload(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "branch": self.branch,
            "tip": self.tip,
            "default_sha": self.default_sha,
            "verdict_ids": list(self.verdict_ids),
            "reviewer_agent_ids": list(self.reviewer_agent_ids),
            "reviewer_models": list(self.reviewer_models),
            "reply_sha256s": list(self.reply_sha256s),
            "reasons": self.reasons,
            "removed_at": self.removed_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LedgerLine:
        _schema(data)
        return cls(
            branch=_str(data, "branch"),
            tip=_str(data, "tip"),
            default_sha=_str(data, "default_sha"),
            verdict_ids=_strs(data, "verdict_ids"),
            reviewer_agent_ids=_strs(data, "reviewer_agent_ids"),
            reviewer_models=_strs(data, "reviewer_models"),
            reply_sha256s=_strs(data, "reply_sha256s"),
            removed_at=_float(data, "removed_at"),
            remote=_remote(data),
            reasons=_optional_str(data, "reasons"),
            backlog=_backlog(data),
        )


def append_ledger(path: Path, line: LedgerLine) -> None:
    """Append one line with a single ``O_APPEND`` write, then fsync."""
    _append_payload(path, line.to_dict())


@dataclass(frozen=True)
class LedgerRefusal:
    """Git refused a removal whose line was already appended (DESIGN.md section 10).

    The ledger line goes in BEFORE git is asked (RULINGS.md section 1 item 5), so a
    refusal is recorded as a second, append-only line naming the same tip and
    verdicts. That attempt then counts as no removal, but its verdicts stay consumed.
    """

    branch: str
    tip: str
    verdict_ids: tuple[str, ...]
    detail: str
    refused_at: float
    #: The refused removal's scope: empty for a local branch, else the remote (N763).
    remote: str = ""

    def to_dict(self) -> dict[str, Any]:
        payload = {
            "schema": SCHEMA_VERSION,
            "outcome": OUTCOME_GIT_REFUSED,
            "branch": self.branch,
            "tip": self.tip,
            "verdict_ids": list(self.verdict_ids),
            "detail": self.detail,
            "refused_at": self.refused_at,
        }
        return _with_remote(payload, self.remote)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LedgerRefusal:
        _schema(data)
        if _str(data, "outcome") != OUTCOME_GIT_REFUSED:
            raise RejectError(f"unknown ledger outcome {data.get('outcome')!r}")
        return cls(
            branch=_str(data, "branch"),
            tip=_str(data, "tip"),
            verdict_ids=_strs(data, "verdict_ids"),
            detail=_str(data, "detail"),
            refused_at=_float(data, "refused_at"),
            remote=_remote(data),
        )


@dataclass(frozen=True)
class LedgerRescue:
    """A branch created as a rescue, with the machine proof that admitted it (#821).

    It removes nothing and consumes no verdict: the ledger is the audit trail, so a
    rescue used to get past a pool is visible beside the removals.
    """

    branch: str
    tip: str
    kind: str
    proof: str
    rescued_at: float

    @property
    def verdict_ids(self) -> tuple[str, ...]:
        """A rescue consumes no verdict."""
        return ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "outcome": OUTCOME_RESCUED,
            "branch": self.branch,
            "tip": self.tip,
            "kind": self.kind,
            "proof": self.proof,
            "rescued_at": self.rescued_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> LedgerRescue:
        _schema(data)
        return cls(
            branch=_str(data, "branch"),
            tip=_str(data, "tip"),
            kind=_str(data, "kind"),
            proof=_str(data, "proof"),
            rescued_at=_float(data, "rescued_at"),
        )


LedgerEntry = LedgerLine | LedgerRefusal | LedgerRescue


def append_rescue(path: Path, rescue: LedgerRescue) -> None:
    """Append a ``rescued`` line with a single ``O_APPEND`` write, then fsync."""
    _append_payload(path, rescue.to_dict())


def _entry_from(data: Mapping[str, Any]) -> LedgerEntry:
    """The ledger entry one JSON object stands for, by its ``outcome``."""
    if data.get("outcome") == OUTCOME_RESCUED:
        return LedgerRescue.from_dict(data)
    return LedgerRefusal.from_dict(data) if "outcome" in data else LedgerLine.from_dict(data)


def _checkout_root(path: Path) -> Path | None:
    """The working tree holding ``path`` (the nearest directory with a ``.git``), else None."""
    start = path.parent
    return next((d for d in (start, *start.parents) if (d / ".git").exists()), None)


def _side_path(path: Path) -> Path | None:
    """Where the daemon's own records for ``path`` go when ``path`` is tracked (#846)."""
    root = _checkout_root(path)
    if root is None:
        return None
    return root / LEDGER_SIDE_DIR / f"{path.stem}{LEDGER_SIDE_INFIX}{path.suffix}"


def ledger_side_file(path: Path) -> Path | None:
    """The untracked side-file the daemon appends to while git tracks ``path``, else None.

    A tracked ledger changed by the daemon's own appends blocks the next ``git switch``,
    merge or upgrade that carries another version of it (#846), so those appends go to a
    gitignored file under the checkout's ``untracked/`` in the same record format. An
    untracked ledger (the default), or one git cannot judge, is appended to directly.
    """
    side = _side_path(path)
    if side is None or not path.parent.is_dir():
        return None
    listed = run_git(path.parent, "ls-files", "--error-unmatch", "--", path.name)
    if listed.returncode == 0:
        return side
    if listed.returncode != _LS_FILES_UNMATCHED:
        _LOG.warning(
            "could not tell whether the ledger %s is tracked (%s), so it is appended to directly",
            path,
            listed.stderr.strip(),
        )
    return None


def fold_side_file(ledger: Path, target: Path) -> int:
    """Append to ``target`` the records waiting beside ``ledger``; returns how many (#1054).

    ``target`` is the same ledger, or its copy in a linked worktree. A record either file
    holds already is left out. The side-file is not emptied, so a record the daemon adds
    meanwhile is never lost; one in both files is read once. Raises RejectError when a
    file cannot be read or holds a damaged line, and nothing is written then.
    """
    there = {_record_key(entry) for entry in _entries_of(target)}
    waiting = [
        entry
        for entry in _side_only(ledger, _entries_of(ledger))
        if _record_key(entry) not in there
    ]
    if not waiting:
        return 0
    try:
        held = target.read_bytes() if target.exists() else b""
    except OSError as exc:
        raise RejectError(f"could not read the ledger {target}: {exc}") from exc
    line_open = "\n" if held and not held.endswith(b"\n") else ""
    _append_text(target, line_open + "".join(f"{_record_key(entry)}\n" for entry in waiting))
    return len(waiting)


def _append_payload(path: Path, data: Mapping[str, Any]) -> None:
    _append_text(ledger_side_file(path) or path, json.dumps(data, sort_keys=True) + "\n")


def _append_text(path: Path, text: str) -> None:
    """Append ``text`` with a single ``O_APPEND`` write, then fsync."""
    payload = text.encode("utf-8")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, _LEDGER_MODE)
        try:
            os.write(descriptor, payload)
            os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise RejectError(f"could not append to the ledger {path}: {exc}") from exc


def append_refusal(path: Path, refusal: LedgerRefusal) -> None:
    """Append a ``git-refused`` line with a single ``O_APPEND`` write, then fsync."""
    _append_payload(path, refusal.to_dict())


def read_ledger_entries(path: Path) -> list[LedgerEntry]:
    """Every ledger entry in file order, then the side-file's not already in it.

    A missing ledger is empty. The side-file (:func:`ledger_side_file`) holds the
    daemon's appends while the ledger is tracked; a record in both is read once.

    Strict: a line that is not JSON, not an object, missing a field or naming an
    unknown outcome raises RejectError, so a damaged ledger refuses the route.
    """
    entries = _entries_of(path)
    return entries + _side_only(path, entries)


def pending_side_records(path: Path) -> int:
    """How many side-file records the ledger at ``path`` does not hold yet."""
    return len(_side_only(path, _entries_of(path)))


def _entries_of(path: Path) -> list[LedgerEntry]:
    if not path.exists():
        return []
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise RejectError(f"could not read the ledger {path}: {exc}") from exc
    return ledger_entries_from_text(text, str(path))


def _side_only(path: Path, entries: Sequence[LedgerEntry]) -> list[LedgerEntry]:
    """The side-file's entries for ``path`` that ``entries`` does not already hold."""
    side = _side_path(path)
    if side is None or side == path:
        return []
    seen = {_record_key(entry) for entry in entries}
    extra: list[LedgerEntry] = []
    for entry in _entries_of(side):
        key = _record_key(entry)
        if key not in seen:
            seen.add(key)
            extra.append(entry)
    return extra


def _record_key(entry: LedgerEntry) -> str:
    return json.dumps(entry.to_dict(), sort_keys=True)


def ledger_entries_from_text(text: str, source: str) -> list[LedgerEntry]:
    """Every ledger entry in ``text`` (a ledger's content, named ``source`` in errors).

    Strict in the same way as :func:`read_ledger_entries`: any damaged line raises.
    """
    entries: list[LedgerEntry] = []
    for number, raw in enumerate(text.splitlines(), start=1):
        if not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except ValueError as exc:
            raise RejectError(f"{source} line {number} is not JSON: {exc}") from exc
        if not isinstance(data, dict):
            raise RejectError(f"{source} line {number} is not a JSON object")
        try:
            entry = _entry_from(data)
        except RejectError as exc:
            raise RejectError(f"{source} line {number}: {exc}") from exc
        entries.append(entry)
    return entries


def effective_removals(entries: Iterable[LedgerEntry]) -> list[LedgerLine]:
    """The removal lines no ``git-refused`` line cancels (same tip and verdicts)."""
    materialised = list(entries)
    refused = {
        (entry.tip, entry.verdict_ids) for entry in materialised if isinstance(entry, LedgerRefusal)
    }
    return [
        entry
        for entry in materialised
        if isinstance(entry, LedgerLine) and (entry.tip, entry.verdict_ids) not in refused
    ]


def read_ledger(path: Path) -> list[LedgerLine]:
    """Every removal that happened; a missing ledger is empty, a damaged one raises."""
    return effective_removals(read_ledger_entries(path))


def consumed_reviewer_agents(entries: Iterable[LedgerEntry]) -> frozenset[str]:
    """Every reviewer agent a removal, or a refused removal attempt, has already used."""
    return frozenset(
        agent_id
        for entry in entries
        if isinstance(entry, LedgerLine)
        for agent_id in entry.reviewer_agent_ids
    )


def consumed_verdict_ids(entries: Iterable[LedgerEntry]) -> frozenset[str]:
    """Every verdict id a removal, or a refused removal attempt, has already used."""
    return frozenset(verdict_id for entry in entries for verdict_id in entry.verdict_ids)


def removals_in_window(
    lines: Iterable[LedgerLine], *, now: float, config: BranchRejectConfig
) -> int:
    """Counted removals within the last ``window_days`` up to ``now`` (backlog ones excluded)."""
    start = now - config.window_days * _SECONDS_PER_DAY
    return sum(1 for line in lines if not line.backlog and start <= line.removed_at <= now)


@dataclass(frozen=True)
class UsedState:
    """What single use and the rate read: this checkout's ledger AND the shared markers.

    The union is never looser than either source. The ledger alone is per checkout
    (and per commit, once tracked), so a removal made from another worktree, or
    recorded on a commit this checkout has switched away from, is seen only through
    the shared markers (RULINGS Q8).
    """

    verdict_ids: frozenset[str]
    agent_ids: frozenset[str]
    removals: int
    #: When each removal counted in ``removals`` happened, oldest first.
    removal_times: tuple[float, ...] = ()


def counted_removals(
    entries: Sequence[LedgerEntry], store: RejectStore, *, now: float, config: BranchRejectConfig
) -> list[tuple[str, float]]:
    """``(remote scope, time)`` of each removal in the window that counts toward the brake.

    The ledger and the shared markers are united. A backlog removal is left out.
    """
    shared = store.consumed()
    cancelled = store.cancelled()
    lines = effective_removals(entries)
    ledger_keys = {line.verdict_ids[0] for line in lines if line.verdict_ids}
    start = now - config.window_days * _SECONDS_PER_DAY
    shared_only = {
        record.removal: record
        for record in shared
        if record.removal not in cancelled and record.removal not in ledger_keys
    }
    # The shared marker is the authority on the flag: the checkout's ledger file is
    # editable and never un-counts a removal the shared record counted.
    shared_by_removal = {record.removal: record for record in shared}

    def is_backlog(line: LedgerLine) -> bool:
        record = shared_by_removal.get(line.verdict_ids[0]) if line.verdict_ids else None
        return line.backlog if record is None else record.backlog

    found = [(line.remote, line.removed_at) for line in lines if not is_backlog(line)]
    found += [
        (record.remote, record.removed_at) for record in shared_only.values() if not record.backlog
    ]
    return sorted((scope, at) for scope, at in found if start <= at <= now)


def used_state(
    entries: Sequence[LedgerEntry],
    store: RejectStore,
    *,
    now: float,
    config: BranchRejectConfig,
    remote: str = "",
) -> UsedState:
    """Read single use and the removal count of one remote scope; raises RejectError on damage.

    ``remote`` is the scope the count is taken over: empty for local removals, else a
    remote's name. Removals of another scope and backlog removals are not counted.
    """
    shared = store.consumed()
    times = sorted(
        at
        for scope, at in counted_removals(entries, store, now=now, config=config)
        if scope == remote
    )
    return UsedState(
        verdict_ids=consumed_verdict_ids(entries) | {r.verdict_id for r in shared},
        agent_ids=consumed_reviewer_agents(entries) | store.consumed_agents(),
        removals=len(times),
        removal_times=tuple(times),
    )


def window_reopens_at(
    removal_times: Sequence[float], pending: int, *, now: float, limit: int, window_days: int
) -> float:
    """When enough removals leave the window for one more to fit under ``limit``.

    ``pending`` removals approved in this batch count as made ``now``.
    """
    times = sorted([*removal_times, *([now] * pending)])
    excess = len(times) - limit
    if excess < 0:
        return now
    return times[excess] + window_days * _SECONDS_PER_DAY


# --- the delete route (slice 2, DESIGN.md section 10) ----------------------------------


@dataclass(frozen=True)
class RemovalApproval:
    """Everything the guard recomputed that lets one ``unproven`` branch go."""

    branch: str
    tip: str
    default_sha: str
    verdicts: tuple[Verdict, ...]
    #: The removal's scope: empty for a local branch, else the remote (N763).
    remote: str = ""
    #: Vote 1: the requester's reasons, read from the requests the verdicts answer.
    reasons: str = ""
    #: Judged while the open pool was over its cap: recorded as a backlog removal.
    backlog: bool = False


def _over_cap(route: RejectRoute, branch: str, remote: str, *, removed: int) -> bool:
    """True when removing ``branch`` shrinks an open pool that, less ``removed``, is over its cap.

    A pool that cannot be read, or a removal that leaves it as it is (no reader, or a
    reader that returns None), is not over its cap: the removal counts as it always did.
    """
    if route.open_pool is None:
        return False
    reading = route.open_pool(branch, remote)
    if reading is None:
        return False
    count, cap = reading
    return count - removed > cap


def _verdict_refusal(verdicts: Sequence[Verdict], problems: Mapping[str, list[str]]) -> str:
    detail = "; ".join(
        f"verdict {verdict_id[:12]}: {', '.join(found)}" for verdict_id, found in problems.items()
    )
    count = len(verdicts)
    return f"{count} verdict(s) on file for this tip, none usable" + (
        f" ({detail})" if detail else ""
    )


def _usability(
    repo: Path, route: RejectRoute, used: UsedState, default_ref: str
) -> Callable[[Verdict], list[str]]:
    """What stops a delete from using a verdict, as :func:`verdict_problems` finds it now."""

    def problems_of(verdict: Verdict) -> list[str]:
        return verdict_problems(
            verdict,
            repo=repo,
            store=route.store,
            default_ref=default_ref,
            now=route.now,
            consumed=used.verdict_ids,
            consumed_agents=used.agent_ids,
            config=route.config,
            also=route.also_refs,
        )

    return problems_of


def _last_failure(store: RejectStore, tip: str, *, remote: str) -> str:
    """How the last review of ``tip`` that gave no verdict ended; empty when none did."""
    failures = [record for record in store.failures() if record.tip == tip]
    for record in sorted(failures, key=lambda each: each.recorded_at, reverse=True):
        request = store.read_request(record.nonce)
        if request is not None and request.remote == remote:
            return (
                f"; review {record.nonce[:12]} of it ended with none on "
                f"{_utc(record.recorded_at)}: {record.reason}"
            )
    return ""


def _way_on(
    route: RejectRoute,
    unusable: Verdict,
    *,
    decider_required: str,
    problems_of: Callable[[Verdict], Sequence[str]],
) -> str:
    """What to do about a tip whose verdict is ``unusable``: a new vote, or why none opens.

    The vote planner is asked, so a refusal never names a request that would be refused.
    """
    try:
        plan = plan_vote(
            route.store,
            unusable.branch,
            unusable.tip,
            unusable.inventory,
            remote=unusable.remote,
            decider_required=decider_required,
            now=route.now,
            keep_days=route.completion_days,
            lifetime_hours=route.config.verdict_lifetime_hours,
            problems_of=problems_of,
        )
    except RejectRefusedError as exc:
        return str(exc)
    return f"run `branch-reject request` again: it opens a new vote {plan.vote} on this tip"


def _removed_before(
    entries: Sequence[LedgerEntry], store: RejectStore, branch: str, tip: str, *, remote: str
) -> str:
    """That ``branch`` was removed at ``tip`` before, with the date; empty when it was not."""
    cancelled = store.cancelled()
    times = [
        line.removed_at
        for line in effective_removals(entries)
        if (line.branch, line.tip, line.remote) == (branch, tip, remote)
    ]
    times += [
        record.removed_at
        for record in store.consumed()
        if (record.branch, record.tip, record.remote) == (branch, tip, remote)
        and record.removal not in cancelled
    ]
    if not times:
        return ""
    return f"{branch} was removed at this tip on {_date(max(times))} and is there again"


def _validated(
    verdicts: Sequence[Verdict],
    repo: Path,
    route: RejectRoute,
    used: UsedState,
    default_ref: str,
) -> tuple[list[Verdict], list[RejectRequest], dict[str, list[str]]]:
    """The verdicts that pass every check, their requests, and every other one's problems."""
    valid: list[Verdict] = []
    requests: list[RejectRequest] = []
    problems: dict[str, list[str]] = {}
    problems_of = _usability(repo, route, used, default_ref)
    for verdict in verdicts:
        found = problems_of(verdict)
        if found:
            problems[verdict.verdict_id] = found
            continue
        request = route.store.read_request(verdict.nonce)
        if request is None:
            raise RejectError(f"the request {verdict.nonce[:12]} vanished during the check")
        valid.append(verdict)
        requests.append(request)
    return valid, requests, problems


def _check_sole_decider(
    store: RejectStore, verdict: Verdict, *, remote: str, since: float = 0.0
) -> None:
    """Refuse a vote-3 ``remove`` unless its request is the tip's only live vote-3 request.

    Two live deciders on one tip are a re-roll: the first ``remove`` would otherwise
    pass before a rival's ``complete`` is on file. The tip stays open work instead.
    """
    live = live_decider_requests(store, verdict.tip, remote=remote, since=since)
    rivals = [request.nonce[:12] for request in live if request.nonce != verdict.nonce]
    if rivals or len(live) != 1:
        raise RejectRefusedError(
            f"vote 3 must be exactly one vote-3 request on tip {verdict.tip[:12]}, and "
            f"{len(live)} are live (rivals: {', '.join(rivals) or 'none'}); more than one "
            "decider on a tip cannot unlock a delete: the branch stays open work"
        )


def _agreed_verdicts(
    repo: Path,
    branch: str,
    tip: str,
    route: RejectRoute,
    used: UsedState,
    *,
    default_ref: str,
    remote: str,
    decider_required: str,
) -> tuple[list[Verdict], list[RejectRequest]]:
    """The votes that agree this tip goes: a vote-3 ``remove``, or vote-2 concessions.

    Only the current round counts (:func:`vote_epoch`): a live completion record
    refuses for the same work, and votes from before an overdue record's date are history.
    So are those up to a vote-3 ``remove`` no delete can use (:func:`spent_decision`).
    """
    every = route.store.verdicts_for(branch, tip, remote=remote)
    epoch = vote_epoch(
        route.store,
        tip,
        {sha for verdict in every for sha in verdict.inventory.commits},
        remote=remote,
        now=route.now,
        days=route.completion_days,
    )
    on_tip = [v for v in every if v.issued_at >= epoch.since]
    decided = [v for v in on_tip if v.vote == VOTE_DECIDE]
    if any(v.overall == DECISION_COMPLETE for v in decided):
        raise RejectRefusedError(
            f"vote 3 answered complete for this tip; that decision is final: {epoch.ways_on}"
        )
    closed = _withdrawn_decision_refusal(route.store, tip, remote=remote, since=epoch.since)
    if closed:
        raise RejectRefusedError(closed)
    if epoch.refusal:
        raise RejectRefusedError(epoch.refusal)
    if not on_tip:
        raise RejectRefusedError(
            "no reviewer verdict is on file for this tip"
            + _last_failure(route.store, tip, remote=remote)
        )
    since = epoch.since
    problems_of = _usability(repo, route, used, default_ref)
    spent = spent_decision(route.store, decided, remote=remote, problems_of=problems_of)
    if spent is not None:
        since = spent.since
        on_tip = [v for v in on_tip if v.issued_at >= since]
        decided = [v for v in decided if v.issued_at >= since]
        if not on_tip:
            old = spent.verdict
            refusal = _verdict_refusal([old], {old.verdict_id: list(spent.problems)})
            way_on = _way_on(route, old, decider_required=decider_required, problems_of=problems_of)
            raise RejectRefusedError(f"{refusal}; {way_on}")
    if decided:
        valid, requests, problems = _validated(decided, repo, route, used, default_ref)
        if not valid:
            raise RejectRefusedError(_verdict_refusal(decided, problems))
        _check_sole_decider(route.store, valid[0], remote=remote, since=since)
        return valid[:1], requests[:1]
    kept = any(k.tip == tip and k.recorded_at >= since for k in route.store.keeps()) or bool(
        withdrawn_requests(route.store, tip, remote=remote, vote=VOTE_DEFEND, since=since)
    )
    if kept or any(
        v.overall != DECISION_CONCEDE or any(i.decision != DECISION_CONCEDE for i in v.items)
        for v in on_tip
    ):
        raise RejectRefusedError(
            "vote 2 argued keep for this tip, so vote 3 decides: run `branch-reject request` "
            "again for the decider's prompt"
        )
    if decider_required:
        raise RejectRefusedError(
            f"{decider_required}, so vote 3 is required even on a concession: run "
            "`branch-reject request` again for the decider's prompt"
        )
    valid, requests, problems = _validated(on_tip, repo, route, used, default_ref)
    if not valid:
        way_on = _way_on(
            route, on_tip[-1], decider_required=decider_required, problems_of=problems_of
        )
        raise RejectRefusedError(f"{_verdict_refusal(on_tip, problems)}; {way_on}")
    set_problems = verdict_set_problems(valid, required=DEFENDERS_PER_VOTE)
    if set_problems:
        raise RejectRefusedError("; ".join(set_problems))
    return valid, requests


def approve_removal(
    repo: Path,
    branch: str,
    tip: str,
    route: RejectRoute,
    *,
    default_ref: str,
    pending: int = 0,
    pending_backlog: int = 0,
    remote: str = "",
    decider_required: str = "",
) -> RemovalApproval:
    """Recompute every fact the route rests on; raise RejectRefusedError or RejectError.

    In order: the ledger reads cleanly; the agreed votes on THIS tip are found
    (:func:`_agreed_verdicts`): a valid vote-3 ``remove``, or else valid vote-2
    concessions from enough distinct defenders, with no keep among them and no
    ``decider_required`` evidence (unresolved review threads), which makes vote 3
    required even on a concession (D5). A vote-3 ``complete`` refuses: it is final.
    Then the removal-rate window, when set: past ``refuse_after`` counted removals of this scope
    an agreed deletion is deferred with RejectDeferredError naming when the window
    reopens, never refused (D5). A removal judged while the open pool is over its cap
    is a backlog removal: it is recorded as one, never counts and is never deferred.
    The approval carries the requester's reasons from the requests.

    ``pending`` is the number of counted removals this same batch has already approved
    and ``pending_backlog`` the number of backlog ones: none of them is in the ledger
    or the pool count yet, and the rate and the cap must see them all the same.
    ``remote`` is the scope: only verdicts of exactly that scope are offered (N763),
    and only removals of that scope count toward the rate.
    """
    route.store.prune_deferrals(
        now=route.now,
        lifetime_hours=route.config.verdict_lifetime_hours,
        window_days=route.config.window_days,
    )
    entries = read_ledger_entries(route.ledger_path)
    used = used_state(entries, route.store, now=route.now, config=route.config, remote=remote)
    used = replace(used, removals=used.removals + pending)
    default_sha = _resolve(repo, _full_ref(default_ref))
    try:
        valid, requests = _agreed_verdicts(
            repo,
            branch,
            tip,
            route,
            used,
            default_ref=default_ref,
            remote=remote,
            decider_required=decider_required,
        )
    except RejectRefusedError as exc:
        again = _removed_before(entries, route.store, branch, tip, remote=remote)
        if not again:
            raise
        raise RejectRefusedError(f"{exc}; {again}") from exc
    stated: list[str] = []
    for request in requests:
        if not request.reasons:
            continue
        finding = route.text_finding(request.reasons)
        text = f"[reasons left out: the text {finding}]" if finding else request.reasons
        if text not in stated:
            stated.append(text)
    if not stated:
        raise RejectRefusedError(
            "no reasons were stated for removing this branch (its request predates vote 1); "
            "lodge a fresh branch-reject request that states why it should go"
        )
    backlog = _over_cap(route, branch, remote, removed=pending + pending_backlog)
    limit = route.config.refuse_after
    if limit is not None and not backlog and used.removals >= limit:
        reopens = window_reopens_at(
            used.removal_times,
            pending,
            now=route.now,
            limit=limit,
            window_days=route.config.window_days,
        )
        for verdict in valid:
            # The agreed votes stay usable until the window reopens, on this tip only.
            route.store.record_deferral(Deferral(verdict.verdict_id, tip, reopens, route.now))
        raise RejectDeferredError(
            f"the votes agreed, but the removal is deferred: {used.removals} removals in "
            f"{route.config.window_days} days reach refuse_after {limit}. "
            f"The window reopens at {_utc(reopens)}; run "
            f"{worktree_vote.removal_command(branch)} again then"
        )
    return RemovalApproval(
        branch=branch,
        tip=tip,
        default_sha=default_sha,
        verdicts=tuple(valid),
        remote=remote,
        reasons=" | ".join(stated),
        backlog=backlog,
    )


def _utc(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def record_removal(approval: RemovalApproval, route: RejectRoute) -> LedgerLine:
    """Re-check the verdicts' single use, then append the ledger line.

    Called after the tip re-check and BEFORE git is asked to delete (RULINGS.md
    section 1 item 5). Raises RejectError when anything no longer holds; the branch
    is then left in place.
    """
    ids = tuple(v.verdict_id for v in approval.verdicts)
    agents = tuple(v.reviewer.agent_id for v in approval.verdicts)
    entries = read_ledger_entries(route.ledger_path)
    used = used_state(entries, route.store, now=route.now, config=route.config)
    reused = (used.verdict_ids & set(ids)) | (used.agent_ids & set(agents))
    if reused:
        raise RejectError(f"verdict(s) already used by a concurrent removal: {sorted(reused)}")
    line = LedgerLine(
        branch=approval.branch,
        tip=approval.tip,
        default_sha=approval.default_sha,
        verdict_ids=ids,
        reviewer_agent_ids=tuple(v.reviewer.agent_id for v in approval.verdicts),
        reviewer_models=tuple(m for v in approval.verdicts for m in v.reviewer.models),
        reply_sha256s=tuple(v.reviewer.reply_sha256 for v in approval.verdicts),
        removed_at=route.now,
        remote=approval.remote,
        reasons=approval.reasons,
        backlog=approval.backlog,
    )
    # The exclusive claim is the single-use decision; the read above only names the
    # common case early. Of two checkouts racing on one verdict, exactly one claims it.
    try:
        route.store.claim_consumed(
            [
                ConsumedRecord(
                    verdict_id=verdict_id,
                    removal=ids[0],
                    branch=approval.branch,
                    tip=approval.tip,
                    reviewer_agent_ids=agents,
                    removed_at=route.now,
                    remote=approval.remote,
                    backlog=approval.backlog,
                )
                for verdict_id in ids
            ]
        )
    except RejectRefusedError as exc:
        raise RejectError(f"verdict(s) {exc} (a concurrent removal)") from exc
    append_ledger(route.ledger_path, line)
    # An executed vote's deferral can hold nothing more: the claim above consumed it.
    route.store.discard_deferrals(ids)
    return line


def record_git_refusal(line: LedgerLine, detail: str, route: RejectRoute) -> None:
    """Cancel ``line`` in the shared rate and the ledger; raises RejectError on failure.

    Its verdicts stay consumed: only the count of removals forgets it.
    """
    if line.verdict_ids:
        route.store.cancel_removal(line.verdict_ids[0])
    append_refusal(
        route.ledger_path,
        LedgerRefusal(
            branch=line.branch,
            tip=line.tip,
            verdict_ids=line.verdict_ids,
            detail=detail,
            refused_at=route.now,
            remote=line.remote,
        ),
    )


# --- the digest (slice 3, RULINGS.md section 3 item 5) --------------------------------


def entry_key(entry: LedgerEntry) -> str:
    """The sha256 of the entry's canonical JSON: its identity, not its position.

    The ledger merges with ``merge=union``, so a line can arrive by a merge AFTER a
    digest, anywhere in the file. A positional or time watermark would read such a
    line as already digested; an identity key never does.
    """
    canonical = json.dumps(entry.to_dict(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class DigestState:
    """The digest watermark: what an explicit mark-read has recorded as read.

    It gates nothing. ``approve_removal`` never reads it, so an agent that marks
    entries read hides them from the digest only, never unlocks a delete.
    """

    ledger_keys: frozenset[str]
    keep_ids: frozenset[str]
    marked_at: float | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": SCHEMA_VERSION,
            "ledger_keys": sorted(self.ledger_keys),
            "keep_ids": sorted(self.keep_ids),
            "marked_at": self.marked_at,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> DigestState:
        _schema(data)
        ledger_keys = _strs(data, "ledger_keys")
        keep_ids = _strs(data, "keep_ids")
        if not all(_ENTRY_KEY.fullmatch(key) for key in ledger_keys):
            raise RejectError("a digest ledger key is not a 64-hex entry key")
        if not all(_ID.fullmatch(key) for key in keep_ids):
            raise RejectError("a digest keep id is not a record id")
        return cls(
            ledger_keys=frozenset(ledger_keys),
            keep_ids=frozenset(keep_ids),
            marked_at=_float(data, "marked_at"),
        )


_NEVER_MARKED = DigestState(ledger_keys=frozenset(), keep_ids=frozenset(), marked_at=None)


def read_digest_state(path: Path) -> DigestState:
    """The watermark; a missing file was never marked, a damaged one raises RejectError."""
    if not path.exists():
        return _NEVER_MARKED
    return DigestState.from_dict(RejectStore._load(path))


def write_digest_state(path: Path, state: DigestState) -> None:
    """Write the watermark atomically (a sibling temp file, then ``os.replace``)."""
    if state.marked_at is None:
        raise RejectError("a written digest state records when it was marked")
    tmp = path.with_name(f".{path.name}.{new_id()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps(state.to_dict(), sort_keys=True), encoding="utf-8")
        tmp.replace(path)
    except OSError as exc:
        raise RejectError(f"could not write {path}: {exc}") from exc
    finally:
        with suppress(FileNotFoundError, NotADirectoryError):
            tmp.unlink()


@dataclass(frozen=True)
class Digest:
    """Everything not yet marked read, and the route's rate state now.

    ``ledger_keys`` are the keys of the listed entries, so a mark-read marks exactly
    what was listed and never an entry that arrived after the listing.
    """

    removals: tuple[LedgerLine, ...]
    refusals: tuple[LedgerRefusal, ...]
    keeps: tuple[KeepRecord, ...]
    ledger_keys: frozenset[str]
    removals_in_window: int
    #: True while the window is full and agreed removals are deferred (D5).
    deferring: bool
    last_marked_at: float | None

    @property
    def is_empty(self) -> bool:
        return not (self.removals or self.refusals or self.keeps)


def build_digest(
    ledger_path: Path, store: RejectStore, *, now: float, config: BranchRejectConfig
) -> Digest:
    """List every undigested ledger entry and keep record; never writes anything.

    Strict: a damaged ledger, keep record or watermark raises RejectError, so an
    unreadable state never reads as "nothing to digest". The rate counts every
    removal in the window, marked read or not.
    """
    entries = read_ledger_entries(ledger_path)
    keeps = store.keeps()
    state = read_digest_state(store.digest_path)
    fresh = [entry for entry in entries if entry_key(entry) not in state.ledger_keys]
    per_scope = Counter(
        scope for scope, _ in counted_removals(entries, store, now=now, config=config)
    )
    removals = max(per_scope.values(), default=0)
    return Digest(
        removals=tuple(entry for entry in fresh if isinstance(entry, LedgerLine)),
        refusals=tuple(entry for entry in fresh if isinstance(entry, LedgerRefusal)),
        keeps=tuple(keep for keep in keeps if keep.verdict_id not in state.keep_ids),
        ledger_keys=frozenset(entry_key(entry) for entry in fresh),
        removals_in_window=removals,
        deferring=config.refuse_after is not None and removals >= config.refuse_after,
        last_marked_at=state.marked_at,
    )


def mark_digest_read(store: RejectStore, digest: Digest, *, now: float) -> DigestState:
    """Add exactly the listed entries to the watermark, recording when; returns it."""
    current = read_digest_state(store.digest_path)
    state = DigestState(
        ledger_keys=current.ledger_keys | digest.ledger_keys,
        keep_ids=current.keep_ids | {keep.verdict_id for keep in digest.keeps},
        marked_at=now,
    )
    write_digest_state(store.digest_path, state)
    return state


def branch_still_at_tip(repo: Path, line: LedgerLine) -> bool:
    """True when the removed branch still resolves at the recorded tip.

    A crash between the ledger append and git's answer leaves exactly that. Absent
    is the normal case and is False; any other git failure raises RejectError, so a
    failed lookup never reads as "removed".
    """
    if worktree_vote.is_subject(line.branch):
        try:
            return worktree_vote.state_of(repo, line.branch).commit == line.tip
        except worktree_vote.NoWorktreeError:
            return False
        except SnapshotError as exc:
            raise RejectError(f"could not read {line.branch}: {exc}") from exc
    result = run_git(
        repo,
        "rev-parse",
        "--verify",
        "--quiet",
        f"{subject_ref(line.branch, line.remote)}^{{commit}}",
        timeout=_git_budget(),
    )
    if result.returncode == 0:
        return result.stdout.strip() == line.tip
    if result.returncode == 1 and not result.stdout.strip() and not result.stderr.strip():
        return False
    raise RejectError(f"could not resolve {line.branch}: {result.stderr.strip() or 'no detail'}")
