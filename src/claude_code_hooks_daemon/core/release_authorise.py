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
import logging
import os
import re
import shlex
import string
import subprocess  # nosec B404 - argv only, never a shell
import time
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import pairwise
from pathlib import Path
from typing import Any, Final, TextIO

from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.git_repo import run_git

_LOG = logging.getLogger(__name__)

#: Untracked ledger of every accepted event id (one JSON object per line).
LEDGER_FILE: Final = "untracked/release-authorisations.jsonl"
#: Untracked record of the latest accepted authorisation.
AUTHORISATION_FILE: Final = "untracked/release-authorisation.json"
#: Where a consumed authorisation is moved, so it can never authorise again.
USED_AUTHORISATION_FILE: Final = "untracked/release-authorisation.used.json"
_TOKEN_PREFIX: Final = "teamchat:"
#: Every use of a standing grant that passed Stage 0 (one JSON object per line).
GRANT_USES_FILE: Final = "untracked/release-grant-uses.jsonl"
#: Every withdraw the owner sent (one JSON object per line); it ends every earlier approval.
WITHDRAWALS_FILE: Final = "untracked/release-withdrawals.jsonl"
MAX_GRANT_USES: Final = 10
_GRANT_WORD: Final = "grant"
_WITHDRAW_WORD: Final = "withdraw"
_UNTIL_WITHDRAWN: Final = "withdrawn"
_USES_UNLIMITED: Final = "unlimited"
_GRANT_BUMPS: Final = ("minor", "patch")
_GRANT_KEYWORDS: Final = ("accept-wip", "until", "uses")
_GRANT_STAMP: Final = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}Z$")
_GRANT_STAMP_FORMAT: Final = "%Y-%m-%dT%H:%MZ"
#: Words that, anywhere else in a message, stop a /release line off line 1 from
#: counting (#646 review ruling 3; any n't contraction counts, also one written without its
#: apostrophe, a bare "no" does not): a false refusal costs one message, a false accept costs
#: a release.
_HOLD_WORDS: Final = re.compile(
    r"(?<![\w'\u2019])"
    r"(?:not|cannot|never|hold|wait|stop|cancel|abort|later|\w+n['\u2019]t"
    r"|(?:do|does|did|is|are|was|were|have|has|had|ca|wo|must|need|should|would|could)nt)"
    r"(?![\w'\u2019])",
    re.IGNORECASE,
)
#: Words that, above a release line, make it a question or a wish (#1179).
_HEDGE_WORDS: Final = re.compile(
    r"(?<!\w)(?:maybe|perhaps|might|could|should\s+we)(?!\w)", re.IGNORECASE
)
#: The start of a sentence that makes what follows depend on something (#1179).
_CONDITION: Final = re.compile(
    r"(?:^|[.!?;]\s)[\W_]{0,9}(?:if|once|when|unless|after)(?!\w)", re.IGNORECASE
)
#: How a line ends that leads up to the next one, and the markup that may follow it.
_LEAD_ENDS: Final = (":", ",")
_CLOSING_MARKUP: Final = "*_~`\"')] \t"
_GRANT_LINE: Final = (
    "/release grant <minor|patch>[,...] [accept-wip] "
    "until <YYYY-MM-DDTHH:MMZ|withdrawn> [uses N (or unlimited with until withdrawn)]"
)

VERIFY_TIMEOUT_SECONDS: Final = 30
MAX_AGE_MS: Final = 24 * 3600 * 1000
#: Clock skew tolerated for a message stamped ahead of this machine.
FUTURE_SKEW_MS: Final = 5 * 60 * 1000

_RELEASE_WORD: Final = "/release"
_BUMPS: Final = frozenset({"major", "minor", "patch"})
_MODES: Final = frozenset({"accept-wip", "hotfix"})
#: The release skill's own default, the same as giving no bump (N975).
_AUTO: Final = "auto"
#: The only characters a word after the arguments may be made of (N976). Any other
#: symbol or emoji can ask, as "?" does; a false refusal costs one message.
_SEPARATORS: Final = frozenset(".,;:!-\u2013\u2014")
_VERSION: Final = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
#: A version missing its patch number: the refusal suggests the `.0` release (N964).
_PARTIAL_VERSION: Final = re.compile(r"^[0-9]+\.[0-9]+$")
#: A word that starts like a dotted version ("1.2", "3.0.0,", "1.2.3x"), after normalising.
_DOTTED_NUMBER: Final = re.compile(r"^\d+\.\d")
#: Edits within which an unrecognised word is taken as a misspelt argument (N964).
_NEAR_MISS_EDITS: Final = 2
#: Bumps a hotfix may not take: invoke.sh refuses them, so the parser does too.
_NOT_HOTFIX_BUMPS: Final = frozenset({"major", "minor"})
_INVOKE_PREFIX: Final = "bash .claude/skills/release/invoke.sh"


class ReleaseAuthoriseError(Exception):
    """The message does not authorise a release; the text says why."""


class InvalidReleaseLine(ReleaseAuthoriseError):
    """A ``/release`` line whose own arguments are invalid, not merely prose after them."""


class WithdrawLine(ReleaseAuthoriseError):
    """The message is a ``/release withdraw``: record it with :func:`withdraw`, never authorise.

    Raised by :func:`authorise` so the one route an agent runs for a teamchat
    ``/release`` message also records the owner's withdraw (#789 review 1).
    """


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


@dataclass(frozen=True)
class Grant:
    """A standing release approval (#646 part C): what it allows, until when, how often."""

    bumps: frozenset[str]
    accept_wip: bool
    #: Exclusive end, in milliseconds since the epoch (UTC); None means until withdrawn.
    until_ms: int | None
    #: Releases the grant covers; None means unlimited (only with ``until_ms`` None).
    uses: int | None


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


#: A line that opens a code block, or closes one: its indentation, its run of backticks or
#: tildes, and the text after it.
_FENCE: Final = re.compile(r"^(\s*)(`{3,}|~{3,})(.*)$")
#: Columns a fence may be indented by: with more it is text of an indented code block.
_FENCE_INDENT: Final = 3
_QUOTE: Final = ">"
#: What a refusal tells the human to send when no line authorises.
_LINE_TO_SEND: Final = (
    "send /release [major|minor|patch|X.Y.Z] [accept-wip|hotfix] on a line of its own"
)


def _parse_release_line(line: str) -> list[str]:
    """The arguments of one line that starts with the ``/release`` word.

    An optional bump (major, minor, patch, X.Y.Z, or "auto" for none) then an
    optional mode (accept-wip or hotfix); separator punctuation may follow, but
    not a word, nor a symbol or emoji, which can ask as "?" does (N976).

    Raises:
        ReleaseAuthoriseError: On a word after the arguments, or a hotfix that is
            not a patch.
    """
    rest = line.split()[1:]
    args: list[str] = []
    if rest and rest[0] == _AUTO:
        rest.pop(0)
    elif rest and (rest[0] in _BUMPS or _VERSION.match(rest[0])):
        args.append(rest.pop(0))
    if rest and rest[0] in _MODES:
        args.append(rest.pop(0))
    if "hotfix" in args and _NOT_HOTFIX_BUMPS.intersection(args):
        raise InvalidReleaseLine("refused: a hotfix is a patch release, not major or minor")
    for position, token in enumerate(rest):
        if any(char.isalnum() for char in token) or "?" in token:
            last = position == len(rest) - 1
            hint = _closest_line_hint(args, token) if last else ""
            raise ReleaseAuthoriseError(
                f"refused: unrecognised word {token!r} after /release{hint} "
                f"(commentary belongs on its own line; {_LINE_TO_SEND})"
            )
        if not set(token) <= _SEPARATORS:
            line_meant = " ".join([_RELEASE_WORD, *args])
            raise ReleaseAuthoriseError(
                f"refused: {token!r} after /release is not punctuation the line accepts; "
                f"a symbol or emoji can ask, as '?' does, so send {line_meant!r} "
                f"(commentary belongs on its own line)"
            )
    return args


def _edit_distance(left: str, right: str) -> int:
    """The Levenshtein distance between two short words."""
    previous = list(range(len(right) + 1))
    for row, left_char in enumerate(left, start=1):
        current = [row]
        for column, right_char in enumerate(right, start=1):
            current.append(
                min(
                    previous[column] + 1,
                    current[column - 1] + 1,
                    previous[column - 1] + (left_char != right_char),
                )
            )
        previous = current
    return previous[-1]


def _nearest_argument(word: str) -> str | None:
    """The one bump or mode within the near-miss distance of ``word``; None when none or tied."""
    scored = sorted((_edit_distance(word, name), name) for name in _BUMPS | _MODES | {_AUTO})
    best, name = scored[0]
    if best > _NEAR_MISS_EDITS or (len(scored) > 1 and scored[1][0] == best):
        return None
    return name


def _closest_line_hint(args: list[str], token: str) -> str:
    """``; did you mean '/release ...'?`` for a near-miss argument, else "" (N964).

    A hint only: the line is refused either way. No guess is offered for a second
    bump or mode, for a word far from every argument, or when the guess would be a
    line the parser refuses (a hotfix that is not a patch).
    """
    word = token.lower()
    bump = next((arg for arg in args if arg in _BUMPS or _VERSION.match(arg)), None)
    mode = next((arg for arg in args if arg in _MODES), None)
    guess = f"{word}.0" if _PARTIAL_VERSION.match(word) else _nearest_argument(word)
    if guess is None:
        return ""
    if guess == _AUTO:
        if bump is not None:
            return ""
        bump = guess
    elif guess in _MODES:
        if mode is not None:
            return ""
        mode = guess
    else:
        if bump is not None:
            return ""
        bump = guess
    if mode == "hotfix" and bump in _NOT_HOTFIX_BUMPS:
        return ""
    line = " ".join([_RELEASE_WORD, *(part for part in (bump, mode) if part)])
    return f"; did you mean {line!r}?"


def _fenced(lines: list[str], *, any_indent: bool) -> list[bool]:
    """For each line, whether it is a fence or stands inside a code block (CommonMark).

    A block is closed only by its own character, at least as many as opened it, with nothing
    after them. ``any_indent`` counts a fence indented further than CommonMark allows too, as
    one inside a list is.
    """
    result: list[bool] = []
    opened = ""
    for line in lines:
        fence = _FENCE.match(line)
        if fence and (any_indent or len(fence[1].expandtabs()) <= _FENCE_INDENT):
            run, rest = fence[2], fence[3]
            if not opened:
                # Backticks after backticks close them again: code inside the line, no block.
                opened = "" if run[0] == "`" and "`" in rest else run
                result.append(bool(opened))
                continue
            if run.startswith(opened) and not rest.strip():
                opened = ""
                result.append(True)
                continue
        result.append(bool(opened))
    return result


def _release_lines(text: str) -> list[str]:
    """Every line starting with the ``/release`` word, outside quotes and code fences.

    A far indented fence is read both ways; a line inside a block by either does not count.
    """
    found: list[str] = []
    lines = [raw.rstrip("\r") for raw in text.split("\n")]
    near, far = _fenced(lines, any_indent=False), _fenced(lines, any_indent=True)
    for line, *fenced in zip(lines, near, far, strict=True):
        if any(fenced) or line.lstrip().startswith(_QUOTE):
            continue
        tokens = line.split()
        if tokens and tokens[0] == _RELEASE_WORD and line.startswith(_RELEASE_WORD):
            found.append(line)
    return found


def _first_line(text: str) -> str:
    """The message's first non-blank line, with its indentation."""
    for raw in text.split("\n"):
        if raw.strip():
            return raw.rstrip()
    return ""


def _leads_with_a_condition(line: str) -> bool:
    """Whether ``line`` states a condition and leads up to the next one: "Once CI is green:"."""
    return line.rstrip(_CLOSING_MARKUP).endswith(_LEAD_ENDS) and _CONDITION.search(line) is not None


def _directly_above(lines: list[str], command: str) -> list[str]:
    """The line above each ``command`` line, blank lines passed over."""
    written = [line for line in lines if line]
    return [above for above, line in pairwise(written) if line == command]


def _refuse_held_paste(text: str, line: str) -> None:
    """Refuse a release line off line 1 when the message holds it back.

    It does when another line holds or negates (ruling 3), when a line above it hedges or
    leads up to it with a condition, or when the line directly above it states a condition,
    whatever that line ends with (#1179).
    """
    command = line.strip()
    if command == _first_line(text):
        return
    lines = [raw.strip() for raw in text.split("\n")]
    last = len(lines) - 1 - lines[::-1].index(command)
    if any(_HOLD_WORDS.search(other) for other in lines if other != command):
        reason = "the message also says hold, wait or not"
    elif any(_HEDGE_WORDS.search(above) for above in lines[:last]):
        reason = "a line above it says maybe, perhaps, might, could or should we"
    elif any(_leads_with_a_condition(above) for above in lines[:last]) or any(
        _CONDITION.search(above) for above in _directly_above(lines, command)
    ):
        reason = "a line above it makes it depend on something (if, once, when, unless, after)"
    else:
        return
    raise ReleaseAuthoriseError(
        f"refused: {command!r} is not line 1 and {reason}; "
        f"send {command!r} as line 1 of a new message"
    )


def _asks_for_a_release(line: str) -> bool:
    """Whether a refused ``/release`` line still asks for a release, so it is not commentary.

    It does when the word after ``/release`` is an argument, a near miss of one, a
    version-shaped word ("3.0.0,", "v1.2.3", "1.2.3x", "=1.2.3"), a bare number alone
    on the line ("/release 3"), a symbol standing where an argument goes, or the first
    half of a mode split by a space ("accept wip"). A line whose first word is prose
    ("/release the next minor"), or a number that starts a sentence ("/release 2 things
    to note", "/release 3rd party"), is commentary.
    """
    words = line.split()[1:]
    if not words:
        return False
    first = words[0]
    if not any(char.isalnum() for char in first):
        return True
    word = _argument_core(first)
    if _DOTTED_NUMBER.match(word) or (word.isdigit() and len(words) == 1):
        return True
    if _names_an_argument(word):
        return True
    return len(words) > 1 and _names_an_argument(f"{word}-{_argument_core(words[1])}")


def _argument_core(word: str) -> str:
    """``word`` NFKC-normalised and lower-cased, with no punctuation at either end and no ``v`` before a digit.

    "3.0.0,", "=1.2.3", "v1.2.3" and full-width "\uff11.\uff12.\uff13" then read as the
    versions they name, and "major," as "major".
    """
    normal = unicodedata.normalize("NFKC", word)
    start, end = 0, len(normal)
    while start < end and not normal[start].isalnum():
        start += 1
    while end > start and not normal[end - 1].isalnum():
        end -= 1
    core = normal[start:end].lower()
    if core[:1] == "v" and core[1:2].isdigit():
        return core[1:]
    return core


def _names_an_argument(word: str) -> bool:
    """Whether ``word`` is a bump, a mode, "auto", or a near miss of one."""
    if word in _BUMPS or word in _MODES or word == _AUTO or _VERSION.match(word):
        return True
    return bool(_PARTIAL_VERSION.match(word)) or _nearest_argument(word) is not None


def parse_release_args(text: str) -> list[str]:
    """The ``/release`` arguments a human's message carries (#646 part A).

    The first line that starts with ``/release`` and parses fully authorises;
    every other line is commentary. A line inside a ``>`` quote or a code fence
    never counts, so a quoted command cannot authorise. A ``/release`` line with
    words after its arguments is prose and is passed over, but a line whose
    arguments are themselves invalid (a hotfix that is not a patch) refuses the
    message. Two parseable lines asking for different releases refuse it too, and so
    does a refused line that still asks for a release (:func:`_asks_for_a_release`)
    beside one that parses: the message then names no single release.

    Raises:
        ReleaseAuthoriseError: When no line authorises, a line is invalid, or two
            lines disagree; the text says which, and what to send.
    """
    parsed: list[tuple[str, list[str]]] = []
    errors: list[ReleaseAuthoriseError] = []
    refused_requests: list[str] = []
    for line in _release_lines(text):
        try:
            parsed.append((line.strip(), _parse_release_line(line)))
        except InvalidReleaseLine:
            raise
        except ReleaseAuthoriseError as exc:
            errors.append(exc)
            if _asks_for_a_release(line):
                refused_requests.append(line.strip())
    if not parsed:
        if errors:
            raise errors[0]
        raise ReleaseAuthoriseError(f"refused: no line starts with /release ({_LINE_TO_SEND})")
    first_line, args = parsed[0]
    if refused_requests:
        raise ReleaseAuthoriseError(
            f"refused: {refused_requests[0]!r} asks for a release but was refused, so beside "
            f"{first_line!r} the message names no single release; send one line"
        )
    for line, other in parsed[1:]:
        if other != args:
            raise ReleaseAuthoriseError(
                f"refused: two /release lines disagree: {first_line!r} and {line!r}; " "send one"
            )
    _refuse_held_paste(text, first_line)
    return args


def _grant_refusal(detail: str) -> ReleaseAuthoriseError:
    return ReleaseAuthoriseError(f"refused: {detail} (a grant line is {_GRANT_LINE})")


def _parse_grant_line(line: str) -> Grant:
    """Parse one ``/release grant`` line; refuse anything it does not spell exactly."""
    rest = line.split()[2:]
    bump_token = rest.pop(0) if rest else ""
    bumps = bump_token.split(",")
    if not bump_token or any(bump not in _GRANT_BUMPS for bump in bumps):
        raise _grant_refusal(
            f"unrecognised bump {bump_token!r} in the grant "
            f"(accepted bumps: {', '.join(_GRANT_BUMPS)})"
        )
    accept_wip = False
    until_ms: int | None = None
    until_seen = False
    uses: int | None = 1
    seen: set[str] = set()
    while rest:
        word = rest.pop(0)
        if word in _GRANT_KEYWORDS:
            if word in seen:
                raise _grant_refusal(f"{word!r} appears more than once in the grant")
            seen.add(word)
        if word == "accept-wip":
            accept_wip = True
        elif word == "until":
            stamp = rest.pop(0) if rest else ""
            until_seen = True
            if stamp == _UNTIL_WITHDRAWN:
                until_ms = None
                continue
            if not _GRANT_STAMP.match(stamp):
                raise _grant_refusal(
                    f"the grant's until {stamp!r} is not YYYY-MM-DDTHH:MMZ or {_UNTIL_WITHDRAWN}"
                )
            try:
                moment = datetime.strptime(stamp, _GRANT_STAMP_FORMAT).replace(tzinfo=UTC)
            except ValueError as exc:
                raise _grant_refusal(f"the grant's until {stamp!r} is not a real date") from exc
            until_ms = int(moment.timestamp() * 1000)
        elif word == "uses":
            count = rest.pop(0) if rest else ""
            if count == _USES_UNLIMITED:
                uses = None
            elif count.isascii() and count.isdigit() and 1 <= int(count) <= MAX_GRANT_USES:
                uses = int(count)
            else:
                raise _grant_refusal(
                    f"the grant's uses {count!r} is not a whole number from 1 to "
                    f"{MAX_GRANT_USES} ({_USES_UNLIMITED} is allowed only with until "
                    f"{_UNTIL_WITHDRAWN})"
                )
        elif any(char.isalnum() for char in word):
            raise _grant_refusal(
                f"unrecognised word {word!r} in the grant "
                f"(accepted after the bumps: {', '.join(_GRANT_KEYWORDS)})"
            )
    if not until_seen:
        raise _grant_refusal("the grant names no until time")
    if uses is None and until_ms is not None:
        raise _grant_refusal(
            f"uses {_USES_UNLIMITED} is allowed only with until {_UNTIL_WITHDRAWN}"
        )
    return Grant(frozenset(bumps), accept_wip, until_ms, uses)


def _is_withdraw_line(line: str) -> bool:
    """True for ``/release withdraw`` followed by nothing but punctuation."""
    tokens = line.split()
    if len(tokens) < 2:
        return False
    word = tokens[1].rstrip(string.punctuation)
    if word != _WITHDRAW_WORD:
        return False
    return not any(any(char.isalnum() for char in token) for token in tokens[2:])


def parse_withdraw(text: str) -> bool:
    """True when the message carries a ``/release withdraw`` line of its own.

    Quotes and code fences never count, and only punctuation may follow the word.
    """
    return any(_is_withdraw_line(line) for line in _release_lines(text))


def parse_grant(text: str) -> Grant | None:
    """The standing grant a human's message carries, or None when it carries none.

    The first ``/release grant`` line outside quotes and code fences counts, as
    for a release line. A misspelt bump, mode or keyword refuses the message,
    naming the accepted spellings: a grant is never read loosely.

    Raises:
        ReleaseAuthoriseError: When the grant line does not parse.
    """
    lines = [
        line
        for line in _release_lines(text)
        if len(line.split()) > 1 and line.split()[1] == _GRANT_WORD
    ]
    if not lines:
        return None
    if parse_withdraw(text):
        raise _grant_refusal(
            "the message carries a withdraw line as well as a grant; send them apart"
        )
    if len(lines) > 1:
        raise _grant_refusal(f"the message has two grant lines, {lines[0]!r} and {lines[1]!r}")
    grant = _parse_grant_line(lines[0])
    _refuse_held_paste(text, lines[0])
    return grant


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
    record: dict[str, Any], event_id: str, team: str, now_ms: int, *, check_age: bool = True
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
    if check_age and now_ms - sent > MAX_AGE_MS:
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
    requested_args: list[str] | None = None,
) -> Authorisation:
    """Accept a human's teamchat ``/release`` message, once, or one use of a standing grant.

    A plain release message is accepted once, within 24 hours of sending; when
    ``requested_args`` is given it must equal the message's own. A standing grant
    (``/release grant ...``, #646 part C) is accepted once per release: the
    caller names the release with ``requested_args``, which must fit the grant's
    scope, before its expiry, while uses remain. A use is counted only when
    Stage 0 consumes the authorisation (:func:`consume_authorisation`).

    Raises:
        ReleaseAuthoriseError: With the reason, when the message is refused.
    """
    if team not in allowed_teams:
        raise ReleaseAuthoriseError(
            f"refused: team {team!r} is not allowed to start a release " "(release_authorise.teams)"
        )
    sender, digest, text, sent = _judge(
        _parse_record(verify(event_id, team)), event_id, team, now_ms, check_age=False
    )
    grant = parse_grant(text)
    if grant is not None:
        return _authorise_grant_use(
            grant,
            requested_args,
            Authorisation(
                event_id=event_id,
                team=team,
                sender=sender,
                body_sha256=digest,
                args=list(requested_args or []),
                accepted_at=datetime.fromtimestamp(now_ms / 1000, tz=UTC).isoformat(),
                sent_ms=now_ms,
                valid_until_ms=(
                    now_ms + MAX_AGE_MS
                    if grant.until_ms is None
                    else min(grant.until_ms, now_ms + MAX_AGE_MS)
                ),
            ),
            message_sent_ms=sent,
            root=root,
        )
    if parse_withdraw(text):
        raise WithdrawLine(f"event {event_id} is a /release withdraw, not a release request")
    if now_ms - sent > MAX_AGE_MS:
        raise ReleaseAuthoriseError("refused: the message is older than 24 hours")
    args = parse_release_args(text)
    if requested_args is not None and requested_args != args:
        raise ReleaseAuthoriseError(
            f"refused: the message asks for args {args}, not {list(requested_args)}"
        )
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
        _refuse_withdrawn(root, sent)
        _refuse_pending_other(root, event_id, now_ms)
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


def _refuse_pending_other(root: Path, event_id: str, now_ms: int) -> None:
    """Never overwrite another event's approval while it is still usable (#646 review 5).

    An expired or unreadable file is replaced: it can authorise nothing.
    """
    path = root / AUTHORISATION_FILE
    if not path.exists():
        return
    pending: object = None
    try:
        pending = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log_and_continue(
            _LOG,
            exc,
            reason="an unreadable pending authorisation can authorise nothing, so it is replaced",
            level=logging.INFO,
        )
    if not isinstance(pending, dict) or pending.get("event_id") == event_id:
        return
    until = pending.get("valid_until_ms")
    if isinstance(until, int) and not isinstance(until, bool) and now_ms < until:
        raise ReleaseAuthoriseError(
            f"refused: an approval for event {pending.get('event_id')} is pending until it is "
            "used at Stage 0 or expires; finish that release first"
        )


def _check_grant_scope(grant: Grant, args: list[str]) -> None:
    """Refuse a release the grant does not cover: a bump it names, accept-wip if it allows."""
    allowed = ", ".join(sorted(grant.bumps)) + (" [accept-wip]" if grant.accept_wip else "")
    if not args or args[0] not in grant.bumps:
        raise ReleaseAuthoriseError(f"refused: the grant allows {allowed}, not {args}")
    extra = args[1:]
    if extra == ["accept-wip"] and not grant.accept_wip:
        raise ReleaseAuthoriseError("refused: the grant does not allow accept-wip")
    if extra and extra != ["accept-wip"]:
        raise ReleaseAuthoriseError(f"refused: the grant allows {allowed}, not {args}")


def _grant_uses(root: Path, event_id: str) -> int:
    """How many releases have passed Stage 0 under grant ``event_id``."""
    path = root / GRANT_USES_FILE
    if not path.exists():
        return 0
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReleaseAuthoriseError(f"refused: the grant ledger {path} is corrupt") from exc
        if isinstance(entry, dict) and entry.get("grant") == event_id:
            count += 1
    return count


def _authorise_grant_use(
    grant: Grant,
    requested_args: list[str] | None,
    accepted: Authorisation,
    *,
    message_sent_ms: int,
    root: Path,
) -> Authorisation:
    """Write the authorisation file for one release under a standing grant."""
    if requested_args is None:
        raise ReleaseAuthoriseError(
            f"refused: event {accepted.event_id} is a standing grant; name the release "
            "with --args (for example --args minor accept-wip)"
        )
    _check_grant_scope(grant, list(requested_args))
    now_ms = accepted.sent_ms
    if grant.until_ms is not None and now_ms >= grant.until_ms:
        expired = datetime.fromtimestamp(grant.until_ms / 1000, tz=UTC).strftime(
            _GRANT_STAMP_FORMAT
        )
        raise ReleaseAuthoriseError(f"refused: the grant expired at {expired}")
    ledger = root / LEDGER_FILE
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a+", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        _refuse_withdrawn(root, message_sent_ms)
        used = _grant_uses(root, accepted.event_id)
        if grant.uses is not None and used >= grant.uses:
            raise ReleaseAuthoriseError(
                f"refused: the grant's {grant.uses} use(s) are used up ({used} passed Stage 0)"
            )
        _refuse_pending_other(root, accepted.event_id, now_ms)
        state = {
            **accepted.as_record(),
            "grant": True,
            "grant_uses": grant.uses,
            "message_sent_ms": message_sent_ms,
            "authorised_by": f"teamchat:{accepted.event_id}",
        }
        _write_atomically(root / AUTHORISATION_FILE, json.dumps(state, indent=2) + "\n")
        _append_ledger(handle, {**accepted.as_record(), "grant": True})
    return accepted


def _withdrawals(root: Path) -> list[dict[str, Any]]:
    """Every recorded withdraw; a corrupt file refuses, because it cannot be trusted."""
    path = root / WITHDRAWALS_FILE
    if not path.exists():
        return []
    try:
        content = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ReleaseAuthoriseError(f"refused: the withdrawals file {path} is unreadable") from exc
    entries: list[dict[str, Any]] = []
    for line in content.splitlines():
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ReleaseAuthoriseError(f"refused: the withdrawals file {path} is corrupt") from exc
        sent = entry.get("sent_ms") if isinstance(entry, dict) else None
        if not isinstance(sent, int) or isinstance(sent, bool):
            raise ReleaseAuthoriseError(f"refused: the withdrawals file {path} is corrupt")
        entries.append(entry)
    return entries


def _refuse_withdrawn(root: Path, message_sent_ms: object) -> None:
    """Refuse an authorisation whose message was not sent after the latest withdraw.

    Call under the ledger lock. A message with no readable send time cannot be
    placed against a withdraw, so it is refused once any withdraw exists; nor can
    one sent in the same millisecond, so a tie refuses too.
    """
    entries = _withdrawals(root)
    if not entries:
        return
    latest = max(int(entry["sent_ms"]) for entry in entries)
    if (
        not isinstance(message_sent_ms, int)
        or isinstance(message_sent_ms, bool)
        or message_sent_ms <= latest
    ):
        raise ReleaseAuthoriseError(
            "refused: the approval was sent before the owner's /release withdraw "
            "and is withdrawn; the owner sends a new message"
        )


@dataclass(frozen=True)
class Withdrawal:
    """One recorded owner withdraw."""

    event_id: str
    team: str
    sender: str
    body_sha256: str
    sent_ms: int
    recorded_at: str

    def as_record(self) -> dict[str, Any]:
        """The withdrawals-ledger shape."""
        return {
            "event_id": self.event_id,
            "team": self.team,
            "from": self.sender,
            "body_sha256": self.body_sha256,
            "sent_ms": self.sent_ms,
            "recorded_at": self.recorded_at,
        }


def withdraw(
    *,
    event_id: str,
    team: str,
    allowed_teams: tuple[str, ...],
    root: Path,
    now_ms: int,
    verify: Verifier = run_teamchat_verify,
) -> Withdrawal:
    """Record a human's teamchat ``/release withdraw``, once per event (#768).

    The message is verified exactly as for a grant, with no age limit: a withdraw
    only removes authority. Every approval whose message was sent before it is
    refused afterwards, at authorise and at the Stage 0 consume.

    Raises:
        ReleaseAuthoriseError: With the reason, when the message is refused.
    """
    if team not in allowed_teams:
        raise ReleaseAuthoriseError(
            f"refused: team {team!r} is not allowed to start a release (release_authorise.teams)"
        )
    sender, digest, text, sent = _judge(
        _parse_record(verify(event_id, team)), event_id, team, now_ms, check_age=False
    )
    if not parse_withdraw(text):
        raise ReleaseAuthoriseError(
            "refused: no line is /release withdraw (send it on a line of its own)"
        )
    recorded = Withdrawal(
        event_id=event_id,
        team=team,
        sender=sender,
        body_sha256=digest,
        sent_ms=sent,
        recorded_at=datetime.fromtimestamp(now_ms / 1000, tz=UTC).isoformat(),
    )
    ledger = root / LEDGER_FILE
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if any(entry.get("event_id") == event_id for entry in _withdrawals(root)):
            return recorded
        with (root / WITHDRAWALS_FILE).open("a", encoding="utf-8") as handle:
            _append_ledger(handle, recorded.as_record())
    return recorded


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


def _window_open(state: dict[str, Any], now_ms: int) -> bool:
    sent, until = state.get("sent_ms"), state.get("valid_until_ms")
    return (
        isinstance(sent, int)
        and isinstance(until, int)
        and not isinstance(sent, bool)
        and not isinstance(until, bool)
        and sent <= now_ms < until
    )


def consume_authorisation(root: Path, event: str, *, now_ms: int | None = None) -> None:
    """Use the teamchat authorisation up, once Stage 0 has passed (#646 part B).

    ``invoke.sh`` only checks the file; the release's slate gate calls this when
    it is about to return 0, so an attempt that stops at Stage 0 (or never
    reaches it) leaves the human's authorisation usable within its window. The
    file is renamed, not deleted, so the record of what was used survives.

    Check and record are one step under the authorisation ledger's lock, the
    lock ``authorise`` writes under: the window is re-checked, and a grant's
    uses are re-counted against its limit, so two racing consumes of a
    one-use grant let exactly one through.

    Args:
        root: The main checkout's root.
        event: The event id, bare or as the ``teamchat:<event-id>`` token.
        now_ms: The time to judge the window at; the clock when omitted.

    Raises:
        ReleaseAuthoriseError: When the file is missing, unreadable, names
            another event, is outside its window, or its grant is used up; the
            file is left as it was.
    """
    event_id = event.removeprefix(_TOKEN_PREFIX)
    now = int(time.time() * 1000) if now_ms is None else now_ms
    path = root / AUTHORISATION_FILE
    ledger = root / LEDGER_FILE
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("a+", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ReleaseAuthoriseError(
                f"refused: {AUTHORISATION_FILE} is missing (already used, or never written)"
            ) from exc
        except (OSError, ValueError) as exc:
            raise ReleaseAuthoriseError(
                f"refused: {AUTHORISATION_FILE} is unreadable: {exc}"
            ) from exc
        if not isinstance(state, dict) or state.get("event_id") != event_id:
            raise ReleaseAuthoriseError(
                f"refused: {AUTHORISATION_FILE} is for another event, not {event_id}"
            )
        if not _window_open(state, now):
            raise ReleaseAuthoriseError(
                f"refused: {AUTHORISATION_FILE} is outside its sent_ms to valid_until_ms window"
            )
        is_grant = state.get("grant") is True
        _refuse_withdrawn(root, state.get("message_sent_ms" if is_grant else "sent_ms"))
        if is_grant:
            limit = state.get("grant_uses")
            unlimited = "grant_uses" in state and limit is None
            if not unlimited and (
                not isinstance(limit, int) or isinstance(limit, bool) or limit < 1
            ):
                raise ReleaseAuthoriseError(
                    f"refused: {AUTHORISATION_FILE} is a grant use with no valid grant_uses"
                )
            used = _grant_uses(root, event_id)
            if limit is not None and used >= limit:
                raise ReleaseAuthoriseError(
                    f"refused: the grant's {limit} use(s) are used up ({used} passed Stage 0)"
                )
            # Counted BEFORE the rename: a failure between the two over-counts
            # (fails closed) rather than letting a grant authorise one more.
            with (root / GRANT_USES_FILE).open("a", encoding="utf-8") as handle:
                _append_ledger(handle, {"grant": event_id, "used_at_ms": now})
        path.replace(root / USED_AUTHORISATION_FILE)
