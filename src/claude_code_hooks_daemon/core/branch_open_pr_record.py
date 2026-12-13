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


#: Seconds a real ``gh pr list`` answer is reused, so one hygiene pass reads it once.
_ROWS_REUSE_SECONDS: Final[float] = 60.0
_rows_cache: dict[Path, tuple[float, list[Any]]] = {}
_rows_lock = threading.Lock()


def clear_open_pr_rows_cache() -> None:
    """Forget every reused ``gh pr list`` answer."""
    with _rows_lock:
        _rows_cache.clear()


def open_pr_rows(repo: Path, run_gh: GhRunner | None = None) -> list[Any]:
    """The rows of one ``gh pr list`` of the open pull requests.

    A read through the real runner is reused for :data:`_ROWS_REUSE_SECONDS`, so the
    names the sweep keeps and the record the stop guard reads come from ONE gh call. A
    runner given by the caller is always called.

    Raises:
        GhError: When gh fails, or its answer is unreadable or may be incomplete.
    """
    if run_gh is None:
        with _rows_lock:
            cached = _rows_cache.get(repo)
        if cached is not None and time.monotonic() - cached[0] < _ROWS_REUSE_SECONDS:
            return cached[1]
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
    if run_gh is None:
        with _rows_lock:
            _rows_cache[repo] = (time.monotonic(), rows)
    return rows


def open_pr_heads(repo: Path, run_gh: GhRunner | None = None) -> dict[str, HandedPr]:
    """Every open pull request of this repository by its head branch.

    A pull request from a fork is skipped: its head name is not a branch here. A row
    with no head commit is skipped too, since nothing could be matched to it.

    Raises:
        GhError: As :func:`open_pr_rows`.
    """
    found: dict[str, HandedPr] = {}
    for row in open_pr_rows(repo, run_gh):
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


def record_open_prs_for(repo: Path, directory: Path, *, now: float) -> None:
    """Read the open pull requests of ``repo`` and record them in ``directory``.

    A failed read writes nothing: the earlier record ages out, so no branch stays handed
    on an answer the runner could not renew.
    """
    try:
        prs = open_pr_heads(repo)
        record_open_prs(directory, prs, now=now)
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
    record_open_prs_for(repo, ProjectContext.daemon_untracked_dir(), now=time.time())
