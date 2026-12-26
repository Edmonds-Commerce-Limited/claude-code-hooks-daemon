"""Which runner holds a GitHub issue, when several share one login (GitHub #1183).

The assignee names a login only. A claim therefore also posts one comment on the issue
that holds a hidden marker with the name of the runner. A runner is a clone of the
project, not a session: one that died and was started again finds its own claim.

- Only a comment written by the signed-in login counts, so nobody else can lock an issue.
- Of two claims the comment with the lower id holds: ids are ordered, times are whole
  seconds. A claim is posted first, then read back, then decided.
- A claim counts for :data:`CLAIM_LIFETIME` from its own comment's last edit. The holder's
  next claim renews it by editing that comment, so a claim is always one comment.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ValidationError

from claude_code_hooks_daemon.utils.github_issue_validity import GhError, GhRunner

CLAIM_LIFETIME: Final[timedelta] = timedelta(hours=24)
RUNNER_ID_FILENAME: Final[str] = "issue-runner-id"

_NAME_LENGTH: Final[int] = 12
_ID_BYTES: Final[int] = 16
_ID: Final[re.Pattern[str]] = re.compile(r"[0-9a-f]{32}")
_MARKER_START: Final[str] = "<!-- hooks-daemon-issue-claim"
#: A claim is a comment that STARTS with the marker: one that quotes it is no claim.
_MARKER: Final[re.Pattern[str]] = re.compile(
    re.escape(_MARKER_START) + r" runner=([0-9a-z]{1,64}) at=\S+ -->"
)
_REPO: Final[str] = "repos/{owner}/{repo}"
_COMMENT_FIELDS: Final[str] = (
    f'.[] | select(.body | startswith("{_MARKER_START}")) '
    "| {id, login: .user.login, body, updated_at}"
)


@dataclass(frozen=True, slots=True)
class Claim:
    """One runner's claim: its comment, its name and when it was last renewed."""

    comment: int
    runner: str
    renewed: datetime


class ClaimHeldElsewhere(Exception):
    """Another runner with the same login holds the issue."""

    def __init__(self, issue: int, claim: Claim) -> None:
        self.claim = claim
        until = claim.renewed + CLAIM_LIFETIME
        super().__init__(
            f"issue #{issue} is held by another runner of this login ({claim.runner}), "
            f"claimed or renewed at {claim.renewed:%Y-%m-%d %H:%M} UTC; the claim ends at "
            f"{until:%Y-%m-%d %H:%M} UTC unless it is renewed"
        )


class _Comment(BaseModel):
    id: int
    login: str
    body: str
    updated_at: datetime


def runner_name(state_dir: Path) -> str:
    """The public name of the clone whose untracked state directory is ``state_dir``.

    It is a digest of a random id made once and kept there. A name made from the path or
    the host would be shared: containers often hold their project at the same path.

    Raises:
        OSError: The id cannot be stored or read, or the file does not hold one.
    """
    state_dir.mkdir(parents=True, exist_ok=True)
    path = state_dir / RUNNER_ID_FILENAME
    if not path.exists():
        draft = state_dir / f".{RUNNER_ID_FILENAME}.{os.getpid()}"
        draft.write_text(secrets.token_hex(_ID_BYTES), encoding="utf-8")
        try:
            os.link(draft, path)  # fails when another process has just stored one
        except FileExistsError:
            return runner_name(state_dir)
        finally:
            draft.unlink()
    stored = path.read_text(encoding="utf-8").strip()
    if not _ID.fullmatch(stored):
        raise OSError(f"{path} does not hold a runner id; remove it to make a new one")
    return hashlib.sha256(stored.encode()).hexdigest()[:_NAME_LENGTH]


class IssueClaims:
    """Reads and writes the claims of one runner through ``gh api``.

    Every method raises :class:`GhError` when ``gh`` fails or its answer cannot be read.
    """

    def __init__(
        self,
        gh: GhRunner,
        *,
        login: str,
        runner: str,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._gh = gh
        self._login = login.casefold()
        self._runner = runner
        self._clock = clock

    def holder(self, issue: int) -> Claim | None:
        """The claim that holds the issue now, whichever runner made it; None when free."""
        return min(self._live(issue), key=lambda claim: claim.comment, default=None)

    def held_elsewhere(self, issue: int) -> ClaimHeldElsewhere | None:
        """The reason another runner's claim gives to leave the issue alone, or None."""
        holder = self.holder(issue)
        if holder is None or holder.runner == self._runner:
            return None
        return ClaimHeldElsewhere(issue, holder)

    def claim(self, issue: int, *, replacing: Claim | None = None) -> None:
        """Hold the issue for this runner, in place of the claim ``replacing`` if one is given.

        A claim is replaced by removing its comment and posting a new one. Editing it would
        let two runners that replace the same claim each read their own name back.

        Raises:
            ClaimHeldElsewhere: Another runner holds it, with a claim other than ``replacing``.
        """
        holder = self.holder(issue)
        if holder is not None and holder.runner != self._runner:
            if replacing is None or replacing.comment != holder.comment:
                raise ClaimHeldElsewhere(issue, holder)
            self._gh(["api", "-X", "DELETE", _comment(holder.comment)])
            holder = None
        if holder is None:
            self.release(issue)  # its own claim from before, whose time is over
            self._gh(["api", "-X", "POST", _comments(issue), "-f", f"body={self._body()}"])
        else:
            self._gh(["api", "-X", "PATCH", _comment(holder.comment), "-f", f"body={self._body()}"])
        winner = self.holder(issue)
        if winner is None:
            raise GhError(f"the claim on issue #{issue} was written but cannot be read back")
        if winner.runner != self._runner:
            self.release(issue)
            raise ClaimHeldElsewhere(issue, winner)

    def release(self, issue: int) -> None:
        """Drop this runner's own claims on the issue; another runner's stay."""
        for claim in self._all(issue):
            if claim.runner == self._runner:
                self._gh(["api", "-X", "DELETE", _comment(claim.comment)])

    def _body(self) -> str:
        now = self._clock()
        return (
            f"{_MARKER_START} runner={self._runner} at={now:%Y-%m-%dT%H:%M:%SZ} -->\n"
            f"An automated runner ({self._runner}) is working on this issue. The claim ends "
            f"at {now + CLAIM_LIFETIME:%Y-%m-%d %H:%M} UTC unless it is renewed."
        )

    def _live(self, issue: int) -> list[Claim]:
        oldest = self._clock() - CLAIM_LIFETIME
        return [claim for claim in self._all(issue) if claim.renewed >= oldest]

    def _all(self, issue: int) -> list[Claim]:
        answer = self._gh(["api", _comments(issue), "--paginate", "--jq", _COMMENT_FIELDS])
        claims: list[Claim] = []
        for line in answer.splitlines():
            if not line.strip():
                continue
            try:
                comment = _Comment.model_validate(json.loads(line))
            except (json.JSONDecodeError, ValidationError) as exc:
                raise GhError(f"the comments of issue #{issue} could not be read") from exc
            marker = _MARKER.match(comment.body)
            if marker is not None and comment.login.casefold() == self._login:
                claims.append(Claim(comment.id, marker.group(1), comment.updated_at))
        return claims


def _comments(issue: int) -> str:
    return f"{_REPO}/issues/{issue}/comments"


def _comment(comment: int) -> str:
    return f"{_REPO}/issues/comments/{comment}"
