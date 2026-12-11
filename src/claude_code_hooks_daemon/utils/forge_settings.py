"""Repository (forge) settings that defeat merge-commit landings (issue #629).

Owner rule: history is kept as it happened, and the default branch moves only
by merge commit. The daemon's landing guards see tool calls; the forge can undo
them on its own side. Three settings do:

* squash or rebase merging allowed (``allow_squash_merge``,
  ``allow_rebase_merge``) -- the merge button lands a topic under new shas;
* ``required_linear_history`` on the default branch, by branch protection or a
  ruleset -- the forge then REFUSES merge commits;
* force pushes allowed on the default branch -- including when the branch has
  no protection and no ruleset forbids a non-fast-forward push.

:func:`read_forge_settings` reads them through ``gh api`` once per
:data:`CACHE_TTL_SECONDS` (cached on disk) and fails open: when ``gh`` is
missing, unauthenticated or answers something unreadable, it returns no
findings and the reason, which the caller logs. :func:`enabling_command`
recognises an agent command that would switch one of them on.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Final

from claude_code_hooks_daemon.utils.command_position import command_position_segments
from claude_code_hooks_daemon.utils.deliberate_swallow import log_and_continue
from claude_code_hooks_daemon.utils.shell_segmentation import strip_inert_spans

logger = logging.getLogger(__name__)

#: Runs ``gh <args>`` and answers ``(returncode, stdout, stderr)``.
GhRunner = Callable[[Sequence[str]], "tuple[int, str, str]"]

CACHE_TTL_SECONDS: Final[float] = 24 * 60 * 60.0

_REPO_ENDPOINT: Final[str] = "repos/{owner}/{repo}"
_API: Final[str] = "api"
_NOT_FOUND_MARKERS: Final[tuple[str, ...]] = ("404", "not protected", "not found")
# Only this answer means "no protection". Reading protection needs admin rights,
# so a 403 or a bare 404 from a non-admin token says nothing about the branch.
_UNPROTECTED_MARKER: Final[str] = "branch not protected"
_CACHE_AT: Final[str] = "at"
_CACHE_FINDINGS: Final[str] = "findings"
_LINEAR_RULE: Final[str] = "required_linear_history"
_NON_FAST_FORWARD_RULE: Final[str] = "non_fast_forward"
_ENABLED: Final[str] = "enabled"
_RULE_TYPE: Final[str] = "type"


@dataclass(frozen=True)
class ForgeReading:
    """The settings findings, or the reason none could be read (fail-open)."""

    findings: list[str] = field(default_factory=list)
    reason: str | None = None


def _enabled(block: Any) -> bool:
    return isinstance(block, dict) and block.get(_ENABLED) is True


def forge_findings(
    repo: dict[str, Any],
    protection: dict[str, Any] | None,
    rules: list[Any],
    *,
    protection_readable: bool = True,
) -> list[str]:
    """Each setting of ``repo`` that defeats merge-commit landings, as a sentence.

    ``protection`` is None for an unprotected branch. With
    ``protection_readable`` False the token could not read the protection at
    all, so nothing is concluded from it and the finding says so instead.
    """
    default = str(repo.get("default_branch") or "the default branch")
    rule_types = {str(rule.get(_RULE_TYPE)) for rule in rules if isinstance(rule, dict)}
    findings: list[str] = []
    if repo.get("allow_squash_merge") is True:
        findings.append("allow_squash_merge is on: the merge button can squash a topic")
    if repo.get("allow_rebase_merge") is True:
        findings.append("allow_rebase_merge is on: the merge button can rebase a topic")
    if _enabled((protection or {}).get(_LINEAR_RULE)) or _LINEAR_RULE in rule_types:
        findings.append(
            f"required_linear_history is on for {default}: the forge refuses merge commits"
        )
    if not protection_readable:
        findings.append(
            f"cannot read the branch protection of {default} (it needs admin rights): "
            "whether it allows force pushes or requires linear history is unchecked"
        )
    elif protection is not None and _enabled(protection.get("allow_force_pushes")):
        findings.append(f"force pushes to {default} are allowed by its branch protection")
    elif protection is None and _NON_FAST_FORWARD_RULE not in rule_types:
        findings.append(
            f"force pushes to {default} are not prevented: it has no branch protection "
            "and no ruleset blocks non-fast-forward pushes"
        )
    return findings


def _read_cache(cache_path: Path, now: float) -> list[str] | None:
    """Fresh cached findings; None when there is no cache or it is stale or malformed.

    Raises:
        OSError: the cache file exists but cannot be read.
        ValueError: the cache file is not JSON.
    """
    if not cache_path.is_file():
        return None
    data = json.loads(cache_path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        return None
    at = data.get(_CACHE_AT)
    findings = data.get(_CACHE_FINDINGS)
    if not isinstance(at, int | float) or not isinstance(findings, list):
        return None
    if now - at >= CACHE_TTL_SECONDS:
        return None
    return [str(item) for item in findings]


def _write_cache(cache_path: Path, now: float, findings: list[str]) -> None:
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps({_CACHE_AT: now, _CACHE_FINDINGS: findings}), encoding="utf-8")


class _ReadFailedError(Exception):
    """A gh answer the reading cannot use; its message is the fail-open reason."""


def _query(run_gh: GhRunner, endpoint: str, *, missing_ok: bool) -> Any:
    code, stdout, stderr = run_gh([_API, endpoint])
    if code != 0:
        if missing_ok and any(marker in stderr.lower() for marker in _NOT_FOUND_MARKERS):
            return None
        raise _ReadFailedError(f"gh api {endpoint} failed ({code}): {stderr.strip()}")
    try:
        return json.loads(stdout)
    except ValueError as exc:
        raise _ReadFailedError(f"gh api {endpoint} answered unreadable JSON: {exc}") from exc


def _fetch(run_gh: GhRunner) -> list[str]:
    repo = _query(run_gh, _REPO_ENDPOINT, missing_ok=False)
    if not isinstance(repo, dict):
        raise _ReadFailedError("gh api returned no repository object")
    default = str(repo.get("default_branch") or "")
    if not default:
        raise _ReadFailedError("the repository object names no default branch")
    protection, protection_readable = _query_protection(run_gh, default)
    rules = _query(run_gh, f"{_REPO_ENDPOINT}/rules/branches/{default}", missing_ok=True)
    return forge_findings(
        repo,
        protection,
        rules if isinstance(rules, list) else [],
        protection_readable=protection_readable,
    )


def _query_protection(run_gh: GhRunner, default: str) -> tuple[dict[str, Any] | None, bool]:
    """(protection or None when unprotected, whether the token could read it)."""
    endpoint = f"{_REPO_ENDPOINT}/branches/{default}/protection"
    code, stdout, stderr = run_gh([_API, endpoint])
    if code != 0:
        if _UNPROTECTED_MARKER in stderr.lower():
            return None, True
        logger.info("gh api %s unreadable (%s): %s", endpoint, code, stderr.strip())
        return None, False
    try:
        protection = json.loads(stdout)
    except ValueError as exc:
        raise _ReadFailedError(f"gh api {endpoint} answered unreadable JSON: {exc}") from exc
    return (protection if isinstance(protection, dict) else None), True


def read_forge_settings(run_gh: GhRunner, cache_path: Path, *, now: float) -> ForgeReading:
    """The forge findings, from the cache when it is fresh; fail-open with a reason."""
    try:
        cached = _read_cache(cache_path, now)
    except (OSError, ValueError) as exc:
        log_and_continue(
            logger,
            exc,
            reason=f"forge settings cache {cache_path} is unreadable; it is refetched and rewritten",
            level=logging.INFO,
        )
        cached = None
    if cached is not None:
        return ForgeReading(findings=cached)
    try:
        findings = _fetch(run_gh)
    except _ReadFailedError as exc:
        return ForgeReading(reason=str(exc))
    try:
        _write_cache(cache_path, now, findings)
    except OSError as exc:
        return ForgeReading(findings=findings, reason=f"cache not written: {exc}")
    return ForgeReading(findings=findings)


_GH_REPO_EDIT: Final[re.Pattern[str]] = re.compile(r"\bgh\s+repo\s+edit\b")
_GH_API: Final[re.Pattern[str]] = re.compile(r"\bgh\s+api\b")
_ENABLE_MERGE_FLAG: Final[re.Pattern[str]] = re.compile(
    r"--enable-(squash|rebase)-merge(?:=(\S+))?"
)
_FALSE_VALUES: Final[frozenset[str]] = frozenset({"false", "0", "no"})
_GET: Final[str] = "GET"
_POST: Final[str] = "POST"
_API_METHOD: Final[re.Pattern[str]] = re.compile(r"(?:-X|--method)(?:=|\s+)[\"']?([A-Za-z]+)")
# gh api sends a body, and so defaults to POST, when given a field or an input.
_API_BODY_FLAG: Final[re.Pattern[str]] = re.compile(
    r"(?:^|\s)(?:-[fF]|--field\b|--raw-field\b|--input\b)"
)
_SETTING_ON: Final[re.Pattern[str]] = re.compile(
    r"(allow_squash_merge|allow_rebase_merge|allow_force_pushes|required_linear_history"
    r"|squashMergeAllowed|rebaseMergeAllowed|requiresLinearHistory|allowsForcePushes)"
    r"(?:\]|\[enabled\])?[\"']?\s*[:=]\s*[\"']?(?:true|1)\b",
    re.IGNORECASE,
)
_PULL_MERGE_ENDPOINT: Final[re.Pattern[str]] = re.compile(r"\bpulls/\d+/merge\b")
_REST_MERGE_METHOD: Final[re.Pattern[str]] = re.compile(
    r"merge_method[\"']?\s*[:=]\s*[\"']?(squash|rebase)\b", re.IGNORECASE
)
_GRAPHQL_MERGE_METHOD: Final[re.Pattern[str]] = re.compile(r"\bmergeMethod\s*:\s*(SQUASH|REBASE)\b")
_HEAD_REF_ENDPOINT: Final[re.Pattern[str]] = re.compile(r"\bgit/refs/heads/([^\s'\"?]+)")


def _written_api_calls(command: str) -> list[str]:
    """The text after ``gh api`` of each call in ``command`` that is not a GET.

    Each call is read within its own command segment, so a GET elsewhere in
    the command does not excuse a write. A body sent with ``--input <file>``
    is not visible here.
    """
    calls: list[str] = []
    for segment in command_position_segments(strip_inert_spans(command)):
        call = _GH_API.search(segment)
        if call is None:
            continue
        rest = segment[call.end() :]
        explicit = _API_METHOD.search(rest)
        if explicit is not None:
            method = explicit.group(1).upper()
        else:
            method = _POST if _API_BODY_FLAG.search(rest) else _GET
        if method != _GET:
            calls.append(rest)
    return calls


def api_merge_method(command: str) -> str | None:
    """``squash``/``rebase`` when a ``gh api`` call merges a pull request that way, else None.

    Covers the REST merge endpoint (``pulls/<n>/merge`` with ``merge_method``)
    and the GraphQL ``mergeMethod`` argument (``mergePullRequest``,
    ``enablePullRequestAutoMerge``).
    """
    for call in _written_api_calls(command):
        if _PULL_MERGE_ENDPOINT.search(call):
            rest_method = _REST_MERGE_METHOD.search(call)
            if rest_method is not None:
                return rest_method.group(1).lower()
        graphql_method = _GRAPHQL_MERGE_METHOD.search(call)
        if graphql_method is not None:
            return graphql_method.group(1).lower()
    return None


def api_ref_writes(command: str) -> list[str]:
    """Branches whose ref a non-GET ``gh api`` call to ``git/refs/heads/<branch>`` moves.

    A PATCH there moves the branch to any commit (with ``force``, like a
    force push); a DELETE removes it.
    """
    return [
        match.group(1)
        for call in _written_api_calls(command)
        for match in _HEAD_REF_ENDPOINT.finditer(call)
    ]


_LINEAR_RULE_TYPE: Final[re.Pattern[str]] = re.compile(
    r"type\]?[\"']?\s*[:=]\s*[\"']?required_linear_history", re.IGNORECASE
)


def enabling_command(command: str) -> str | None:
    """What a ``gh`` command would switch on that defeats merge-commit landings, or None."""
    segments = command_position_segments(strip_inert_spans(command))
    for segment in segments:
        if _GH_REPO_EDIT.search(segment):
            for match in _ENABLE_MERGE_FLAG.finditer(segment):
                value = (match.group(2) or "true").strip("'\"").lower()
                if value not in _FALSE_VALUES:
                    return f"gh repo edit --enable-{match.group(1)}-merge"
    for call in _written_api_calls(command):
        setting = _SETTING_ON.search(call)
        if setting is not None:
            return f"gh api setting {setting.group(1)} on"
        if _LINEAR_RULE_TYPE.search(call):
            return "gh api adding a required_linear_history rule"
    return None
