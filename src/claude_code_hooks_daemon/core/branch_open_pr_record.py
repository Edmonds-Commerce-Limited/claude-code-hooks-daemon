"""The open pull request each branch is the head of, recorded for the stop guard (Plan 00665 A3).

A branch that is the head of an open pull request is handed to that pull request's lane:
the third way an agent's branch may end, beside merged-and-removed and filed for the
removal vote. The stop hook never calls ``gh``. The hygiene runner reads the open pull
requests (one ``gh pr list``) and writes this record; the guard reads the file. A record
that is missing, older than :data:`OPEN_PR_RECORD_MAX_AGE_SECONDS`, dated in the future or
unreadable reads as nothing, so the finding it would have cleared stays.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, TypeGuard

from claude_code_hooks_daemon.core.project_context import ProjectContext
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.github_issue_validity import (
    LIST_LIMIT,
    GhError,
    GhRunner,
    make_gh_runner,
)
from claude_code_hooks_daemon.utils.temp_names import unique_temp_path

logger = logging.getLogger(__name__)

#: The record's file name in the daemon's untracked directory.
OPEN_PR_RECORD_FILENAME: Final[str] = "branch-open-prs.json"
#: Three hygiene intervals: a record the runner has not refreshed since is not trusted.
OPEN_PR_RECORD_MAX_AGE_SECONDS: Final[float] = 1800.0

_PR_FIELDS: Final[str] = "number,headRefName,baseRefName,headRefOid,isCrossRepository"
_RECORDED_AT: Final[str] = "recorded_at"
_PRS: Final[str] = "prs"


@dataclass(frozen=True)
class HandedPr:
    """The open pull request a branch is the head of, and the commit it holds as head."""

    number: int
    base: str
    head_sha: str


@dataclass(frozen=True)
class PrRows:
    """The rows of one ``gh pr list`` and the wall-clock time the read began."""

    rows: list[Any]
    read_at: float


#: Seconds the record step may reuse a read a removal caller just made in the same pass.
_ROWS_REUSE_SECONDS: Final[float] = 60.0
_rows_cache: dict[Path, tuple[float, PrRows]] = {}
_rows_lock = threading.Lock()


def clear_open_pr_rows_cache() -> None:
    """Forget every reused ``gh pr list`` answer."""
    with _rows_lock:
        _rows_cache.clear()


def open_pr_rows(repo: Path, run_gh: GhRunner | None = None, *, reuse: bool = False) -> PrRows:
    """The rows of one ``gh pr list`` of the open pull requests.

    Every call reads afresh unless ``reuse`` is given, because a removal decision must see
    a pull request opened a moment ago. Only the record step passes ``reuse``: it takes the
    real read a removal caller made in the same pass (at most :data:`_ROWS_REUSE_SECONDS`
    old) so one pass calls gh once. Each fresh real read is kept for that purpose. A runner
    given by the caller is called and never cached.

    Raises:
        GhError: When gh fails, or its answer is unreadable or may be incomplete.
    """
    if reuse and run_gh is None:
        with _rows_lock:
            cached = _rows_cache.get(repo)
        if cached is not None and time.monotonic() - cached[0] < _ROWS_REUSE_SECONDS:
            return cached[1]
    read_at = time.time()
    run = run_gh if run_gh is not None else make_gh_runner(cwd=repo)
    out = run(["pr", "list", "--state", "open", "--limit", str(LIST_LIMIT), "--json", _PR_FIELDS])
    try:
        rows = json.loads(out)
    except json.JSONDecodeError as exc:
        raise GhError("gh pr list printed no JSON") from exc
    if not isinstance(rows, list):
        raise GhError("gh pr list printed no list")
    if len(rows) >= LIST_LIMIT:
        raise GhError(f"gh pr list returned {LIST_LIMIT} open pull requests; may be incomplete")
    read = PrRows(rows, read_at)
    if run_gh is None:
        with _rows_lock:
            _rows_cache[repo] = (time.monotonic(), read)
    return read


def heads_of(rows: list[Any]) -> dict[str, HandedPr]:
    """Every open pull request of this repository by its head branch.

    A pull request from a fork is skipped: its head name is not a branch here. A row
    with no head commit is skipped too, since nothing could be matched to it.
    """
    found: dict[str, HandedPr] = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("isCrossRepository") is True:
            continue
        head, base, number = row.get("headRefName"), row.get("baseRefName"), row.get("number")
        sha = row.get("headRefOid")
        if (
            isinstance(head, str)
            and isinstance(base, str)
            and isinstance(sha, str)
            and sha
            and _is_int(number)
        ):
            found[head] = HandedPr(number, base, sha)
    return found


def open_pr_heads(repo: Path, run_gh: GhRunner | None = None) -> dict[str, HandedPr]:
    """:func:`heads_of` the open pull requests, read afresh.

    Raises:
        GhError: As :func:`open_pr_rows`.
    """
    return heads_of(open_pr_rows(repo, run_gh).rows)


def _is_int(value: object) -> TypeGuard[int]:
    return isinstance(value, int) and not isinstance(value, bool)


def record_open_prs(directory: Path, prs: Mapping[str, HandedPr], *, now: float) -> None:
    """Write the record into ``directory`` atomically.

    Raises:
        OSError: When the directory or file cannot be written.
    """
    document: dict[str, Any] = {
        _RECORDED_AT: now,
        _PRS: {
            name: {"number": pr.number, "base": pr.base, "head": pr.head_sha}
            for name, pr in prs.items()
        },
    }
    path = directory / OPEN_PR_RECORD_FILENAME
    directory.mkdir(parents=True, exist_ok=True)
    temp = unique_temp_path(path)
    temp.write_text(json.dumps(document), encoding="utf-8")
    temp.replace(path)


def read_open_pr_record(path: Path, *, now: float) -> dict[str, HandedPr]:
    """The recorded open pull requests; nothing when the record is missing, stale or unreadable."""
    try:
        document = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"the open pull request record {path} is unreadable, so no branch is "
            "treated as handed to a pull request",
            level=logging.DEBUG,
        )
        return {}
    if not isinstance(document, dict):
        return {}
    recorded_at, prs = document.get(_RECORDED_AT), document.get(_PRS)
    if not isinstance(recorded_at, int | float) or isinstance(recorded_at, bool):
        return {}
    age = now - recorded_at
    if age < 0 or age > OPEN_PR_RECORD_MAX_AGE_SECONDS or not isinstance(prs, dict):
        return {}
    found: dict[str, HandedPr] = {}
    for name, entry in prs.items():
        if not isinstance(entry, dict):
            continue
        number, base, sha = entry.get("number"), entry.get("base"), entry.get("head")
        if (
            isinstance(name, str)
            and _is_int(number)
            and isinstance(base, str)
            and isinstance(sha, str)
            and sha
        ):
            found[name] = HandedPr(number, base, sha)
    return found


def record_open_prs_for(repo: Path, directory: Path) -> None:
    """Read the open pull requests of ``repo`` and record them in ``directory``.

    The read may be one a removal caller made earlier in the same pass; the record is
    stamped with the time that read began, so its age bound is the true one.

    A failed read writes nothing: the earlier record ages out, so no branch stays handed
    on an answer the runner could not renew.
    """
    try:
        read = open_pr_rows(repo, reuse=True)
        record_open_prs(directory, heads_of(read.rows), now=read.read_at)
    except (GhError, OSError) as exc:
        log_and_continue(
            logger,
            exc,
            reason="branch hygiene: the open pull request record was not written; the stop "
            "guard keeps every finding until a later run renews it",
            level=logging.WARNING,
        )


def record_open_prs_default(repo: Path) -> None:
    """The runner's step: record into the daemon's untracked directory, when there is one."""
    if not ProjectContext.is_initialized():
        return
    record_open_prs_for(repo, ProjectContext.daemon_untracked_dir())


def recorded_open_prs(*, now: float) -> dict[str, HandedPr]:
    """The project's recorded open pull requests by head branch; nothing without a project."""
    if not ProjectContext.is_initialized():
        return {}
    directory = ProjectContext.daemon_untracked_dir()
    return read_open_pr_record(directory / OPEN_PR_RECORD_FILENAME, now=now)
