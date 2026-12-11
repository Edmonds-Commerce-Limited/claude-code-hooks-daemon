"""Human-via-teamchat release authorisation (Plan 00643 Task 1.7, minimal form).

A human's ``/release`` message in teamchat may start a release, exactly as
``/release`` typed in the terminal does. The decision is deterministic: the
message is fetched through ``teamchat verify`` and judged by field, never by a
model reading an envelope. An agent's or a peer's message never qualifies.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shlex
import subprocess  # nosec B404 - argv only, never a shell
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, TextIO

from claude_code_hooks_daemon.utils.git_repo import run_git

#: Untracked ledger of every accepted event id (one JSON object per line).
LEDGER_FILE: Final = "untracked/release-authorisations.jsonl"
#: Untracked record of the latest accepted authorisation.
AUTHORISATION_FILE: Final = "untracked/release-authorisation.json"
#: Where a consumed authorisation is moved, so it can never authorise again.
USED_AUTHORISATION_FILE: Final = "untracked/release-authorisation.used.json"
_TOKEN_PREFIX: Final = "teamchat:"

VERIFY_TIMEOUT_SECONDS: Final = 30
MAX_AGE_MS: Final = 24 * 3600 * 1000
#: Clock skew tolerated for a message stamped ahead of this machine.
FUTURE_SKEW_MS: Final = 5 * 60 * 1000

_RELEASE_WORD: Final = "/release"
_BUMPS: Final = frozenset({"major", "minor", "patch"})
_MODES: Final = frozenset({"accept-wip", "hotfix"})
_VERSION: Final = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
#: Bumps a hotfix may not take: invoke.sh refuses them, so the parser does too.
_NOT_HOTFIX_BUMPS: Final = frozenset({"major", "minor"})
_INVOKE_PREFIX: Final = "bash .claude/skills/release/invoke.sh"


class ReleaseAuthoriseError(Exception):
    """The message does not authorise a release; the text says why."""


class InvalidReleaseLine(ReleaseAuthoriseError):
    """A ``/release`` line whose own arguments are invalid, not merely prose after them."""


@dataclass(frozen=True)
class Authorisation:
    """One accepted human release authorisation."""

    event_id: str
    team: str
    sender: str
    body_sha256: str
    args: list[str]
    accepted_at: str
    sent_ms: int
    #: Exclusive end of validity: ``invoke.sh`` accepts only while now is below it.
    valid_until_ms: int

    def as_record(self) -> dict[str, Any]:
        """The ledger and state-file shape."""
        return {
            "event_id": self.event_id,
            "team": self.team,
            "from": self.sender,
            "body_sha256": self.body_sha256,
            "args": self.args,
            "accepted_at": self.accepted_at,
            "sent_ms": self.sent_ms,
            "valid_until_ms": self.valid_until_ms,
        }


Verifier = Callable[[str, str], str]


def run_teamchat_verify(event_id: str, team: str) -> str:
    """Run ``teamchat verify <event-id> --team <team>`` and return its stdout.

    Raises:
        ReleaseAuthoriseError: On an option-shaped argument, a missing binary,
            a timeout or a non-zero exit.
    """
    for value in (event_id, team):
        if not value or value.startswith("-"):
            raise ReleaseAuthoriseError("refused: invalid teamchat verify argument")
    argv = ["teamchat", "verify", event_id, "--team", team]
    try:
        done = subprocess.run(  # nosec B603 - argv list, validated, no shell
            argv,
            capture_output=True,
            text=True,
            timeout=VERIFY_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise ReleaseAuthoriseError("teamchat verify timed out") from exc
    except OSError as exc:
        raise ReleaseAuthoriseError(f"teamchat verify could not be run: {exc}") from exc
    if done.returncode != 0:
        raise ReleaseAuthoriseError(f"teamchat verify exited {done.returncode}")
    return done.stdout


_FENCES: Final = ("```", "~~~")
_QUOTE: Final = ">"
#: What a refusal tells the human to send when no line authorises.
_LINE_TO_SEND: Final = (
    "send /release [major|minor|patch|X.Y.Z] [accept-wip|hotfix] on a line of its own"
)


def _parse_release_line(line: str) -> list[str]:
    """The arguments of one line that starts with the ``/release`` word.

    An optional bump (major, minor, patch or X.Y.Z) then an optional mode
    (accept-wip or hotfix); punctuation may follow, a word may not.

    Raises:
        ReleaseAuthoriseError: On a word after the arguments, or a hotfix that is
            not a patch.
    """
    rest = line.split()[1:]
    args: list[str] = []
    if rest and (rest[0] in _BUMPS or _VERSION.match(rest[0])):
        args.append(rest.pop(0))
    if rest and rest[0] in _MODES:
        args.append(rest.pop(0))
    if "hotfix" in args and _NOT_HOTFIX_BUMPS.intersection(args):
        raise InvalidReleaseLine("refused: a hotfix is a patch release, not major or minor")
    for token in rest:
        if any(char.isalnum() for char in token):
            raise ReleaseAuthoriseError(
                f"refused: unrecognised word {token!r} after /release "
                f"(commentary belongs on its own line; {_LINE_TO_SEND})"
            )
    return args


def _release_lines(text: str) -> list[str]:
    """Every line starting with the ``/release`` word, outside quotes and code fences."""
    found: list[str] = []
    fenced = False
    for raw in text.split("\n"):
        line = raw.rstrip("\r")
        stripped = line.lstrip()
        if stripped.startswith(_FENCES):
            fenced = not fenced
            continue
        if fenced or stripped.startswith(_QUOTE):
            continue
        tokens = line.split()
        if tokens and tokens[0] == _RELEASE_WORD and line.startswith(_RELEASE_WORD):
            found.append(line)
    return found


def parse_release_args(text: str) -> list[str]:
    """The ``/release`` arguments a human's message carries (#646 part A).

    The first line that starts with ``/release`` and parses fully authorises;
    every other line is commentary. A line inside a ``>`` quote or a code fence
    never counts, so a quoted command cannot authorise. A ``/release`` line with
    words after its arguments is prose and is passed over, but a line whose
    arguments are themselves invalid (a hotfix that is not a patch) refuses the
    message. Two parseable lines asking for different releases refuse it too.

    Raises:
        ReleaseAuthoriseError: When no line authorises, a line is invalid, or two
            lines disagree; the text says which, and what to send.
    """
    parsed: list[tuple[str, list[str]]] = []
    first_error: ReleaseAuthoriseError | None = None
    for line in _release_lines(text):
        try:
            parsed.append((line.strip(), _parse_release_line(line)))
        except InvalidReleaseLine:
            raise
        except ReleaseAuthoriseError as exc:
            first_error = first_error or exc
    if not parsed:
        if first_error is not None:
            raise first_error
        raise ReleaseAuthoriseError(f"refused: no line starts with /release ({_LINE_TO_SEND})")
    first_line, args = parsed[0]
    for line, other in parsed[1:]:
        if other != args:
            raise ReleaseAuthoriseError(
                f"refused: two /release lines disagree: {first_line!r} and {line!r}; " "send one"
            )
    return args


def main_checkout_root(start: Path) -> Path:
    """The main checkout's root, whichever worktree ``start`` is inside.

    The replay ledger and the team list are shared by every worktree of a
    repository, so one event cannot be accepted once per worktree.

    Raises:
        ReleaseAuthoriseError: When ``start`` is not inside a git repository.
    """
    done = run_git(
        start,
        "rev-parse",
        "--path-format=absolute",
        "--git-common-dir",
        timeout=VERIFY_TIMEOUT_SECONDS,
    )
    if done.returncode != 0 or not done.stdout.strip():
        raise ReleaseAuthoriseError(f"refused: {start} is not inside a git repository")
    return Path(done.stdout.strip()).resolve().parent


def invoke_line(args: list[str], event_id: str) -> str:
    """The exact skill invocation for ``args``, naming the teamchat route.

    The final ``teamchat:<event-id>`` token is quoted (event ids start with
    ``$``) and is what lets ``invoke.sh`` use the authorisation file; a plain
    terminal ``/release`` never carries it.
    """
    return " ".join([_INVOKE_PREFIX, *args, shlex.quote(f"teamchat:{event_id}")])


def _parse_record(raw: str) -> dict[str, Any]:
    try:
        document = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ReleaseAuthoriseError("refused: teamchat verify did not answer JSON") from exc
    if not isinstance(document, dict):
        raise ReleaseAuthoriseError("refused: teamchat verify did not answer a JSON object")
    return document


def _judge(
    record: dict[str, Any], event_id: str, team: str, now_ms: int
) -> tuple[str, str, str, int]:
    """Check the verified record; return ``(sender, body_sha256, text, sent_ms)``."""
    if record.get("kind") != "verified":
        raise ReleaseAuthoriseError("refused: the message is not verified")
    if record.get("item") != "human" or record.get("human") is not True:
        raise ReleaseAuthoriseError("refused: the message is not from a human")
    if record.get("id") != event_id or record.get("team") != team:
        raise ReleaseAuthoriseError("refused: the verified record names another event or team")
    sender, digest, text, sent = (
        record.get("from"),
        record.get("body_sha256"),
        record.get("text"),
        record.get("sent_ms"),
    )
    if not isinstance(sender, str) or not isinstance(digest, str) or not isinstance(text, str):
        raise ReleaseAuthoriseError("refused: the verified record is malformed")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != digest:
        raise ReleaseAuthoriseError("refused: the body hash does not match the message text")
    if not isinstance(sent, int) or isinstance(sent, bool):
        raise ReleaseAuthoriseError("refused: the verified record has no send time")
    if sent - now_ms > FUTURE_SKEW_MS:
        raise ReleaseAuthoriseError("refused: the message is stamped in the future")
    if now_ms - sent > MAX_AGE_MS:
        raise ReleaseAuthoriseError("refused: the message is older than 24 hours")
    return sender, digest, text, sent


def _ledger_has(ledger: Path, event_id: str) -> bool:
    if not ledger.exists():
        return False
    for line in ledger.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReleaseAuthoriseError(f"refused: the ledger {ledger} is corrupt") from exc
        if isinstance(entry, dict) and entry.get("event_id") == event_id:
            return True
    return False


def authorise(
    *,
    event_id: str,
    team: str,
    allowed_teams: tuple[str, ...],
    root: Path,
    now_ms: int,
    verify: Verifier = run_teamchat_verify,
) -> Authorisation:
    """Accept a human's teamchat ``/release`` message, once.

    Raises:
        ReleaseAuthoriseError: With the reason, when the message is refused.
    """
    if team not in allowed_teams:
        raise ReleaseAuthoriseError(
            f"refused: team {team!r} is not allowed to start a release " "(release_authorise.teams)"
        )
    sender, digest, text, sent = _judge(
        _parse_record(verify(event_id, team)), event_id, team, now_ms
    )
    args = parse_release_args(text)
    accepted = Authorisation(
        event_id=event_id,
        team=team,
        sender=sender,
        body_sha256=digest,
        args=args,
        accepted_at=datetime.fromtimestamp(now_ms / 1000, tz=UTC).isoformat(),
        sent_ms=sent,
        valid_until_ms=sent + MAX_AGE_MS,
    )
    ledger = root / LEDGER_FILE
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        if _ledger_has(ledger, event_id):
            raise ReleaseAuthoriseError(f"refused: event {event_id} was already accepted")
        # The authorisation file lands first: a failed write must not burn the event.
        state = {**accepted.as_record(), "authorised_by": f"teamchat:{event_id}"}
        authorisation_file = root / AUTHORISATION_FILE
        _write_atomically(authorisation_file, json.dumps(state, indent=2) + "\n")
        try:
            _append_ledger(handle, accepted.as_record())
        except BaseException:
            # A file with no ledger line could be accepted again: take it back.
            authorisation_file.unlink(missing_ok=True)
            raise
    return accepted


def _append_ledger(handle: TextIO, record: dict[str, Any]) -> None:
    """Append one whole replay-ledger line, or leave the ledger as it was.

    Written with ``os.write`` on the descriptor, not through the text buffer, so a
    failed write cannot be flushed again on close; a partial line is truncated away,
    because one corrupt line makes every later authorisation refuse.
    """
    descriptor = handle.fileno()
    data = (json.dumps(record) + "\n").encode("utf-8")
    start = os.fstat(descriptor).st_size
    try:
        written = 0
        while written < len(data):
            written += os.write(descriptor, data[written:])
    except BaseException:
        os.ftruncate(descriptor, start)
        raise


def _write_atomically(target: Path, content: str) -> None:
    """Write ``content`` to ``target`` through a temp file and an atomic rename."""
    temp = target.with_name(f".{target.name}.tmp")
    try:
        temp.write_text(content, encoding="utf-8")
        temp.replace(target)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def consume_authorisation(root: Path, event: str) -> None:
    """Use the teamchat authorisation up, once Stage 0 has passed (#646 part B).

    ``invoke.sh`` only checks the file; the release's slate gate calls this when
    it is about to return 0, so an attempt that stops at Stage 0 (or never
    reaches it) leaves the human's authorisation usable within its window. The
    file is renamed, not deleted, so the record of what was used survives.

    Args:
        root: The main checkout's root.
        event: The event id, bare or as the ``teamchat:<event-id>`` token.

    Raises:
        ReleaseAuthoriseError: When the file is missing, unreadable, or names
            another event; the file is left as it was.
    """
    event_id = event.removeprefix(_TOKEN_PREFIX)
    path = root / AUTHORISATION_FILE
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ReleaseAuthoriseError(
            f"refused: {AUTHORISATION_FILE} is missing (already used, or never written)"
        ) from exc
    except (OSError, ValueError) as exc:
        raise ReleaseAuthoriseError(f"refused: {AUTHORISATION_FILE} is unreadable: {exc}") from exc
    if not isinstance(state, dict) or state.get("event_id") != event_id:
        raise ReleaseAuthoriseError(
            f"refused: {AUTHORISATION_FILE} is for another event, not {event_id}"
        )
    path.replace(root / USED_AUTHORISATION_FILE)
