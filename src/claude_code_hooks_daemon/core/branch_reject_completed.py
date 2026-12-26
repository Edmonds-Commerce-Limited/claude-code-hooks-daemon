"""``branch-reject completed``: kept work that was finished in another commit (GitHub #1137).

A vote-3 ``complete`` is final until its completion date. When the work was finished without
merging the kept branch, in this repository or another, the verb names the commit that holds
it. The daemon checks that the commit is on that repository's default branch and opens the
next round at once, in which the voters judge whether the commit covers the work.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from pathlib import Path
from typing import Final

from claude_code_hooks_daemon.core.branch_block import Lookups
from claude_code_hooks_daemon.core.branch_keep import (
    BranchKeepError,
    CompletionKeep,
    mark_completed,
)
from claude_code_hooks_daemon.core.branch_reject import (
    GH_NOT_FOUND,
    RejectRefusedError,
    RejectStore,
    clean_reasons,
    named_completion,
    related_completions,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhError

_COMMIT: Final[re.Pattern[str]] = re.compile(
    r"(?P<repo>[A-Za-z0-9][A-Za-z0-9-]*/(?!\.{1,2}@)[A-Za-z0-9._-]+)@(?P<sha>[0-9a-f]{40}|[0-9a-f]{64})"
)
_BRANCH: Final[re.Pattern[str]] = re.compile(r"[^\s?#%]+")
#: What GitHub's compare answers for ``<commit>...<branch>`` when the branch holds the commit.
_HELD: Final[frozenset[str]] = frozenset({"ahead", "identical"})
_NOT_HELD: Final[frozenset[str]] = frozenset({"behind", "diverged"})


def _check_on_default_branch(repo: str, sha: str, lookups: Lookups) -> None:
    """Refuse unless ``gh`` says the default branch of ``repo`` holds ``sha``."""
    cited = f"{repo}@{sha[:12]}"
    try:
        default = lookups.gh(["api", f"repos/{repo}", "--jq", ".default_branch"]).strip()
        if _BRANCH.fullmatch(default) is None:
            raise RejectRefusedError(
                f"{cited} could not be checked: gh named no default branch of {repo}"
            )
        status = lookups.gh(
            ["api", f"repos/{repo}/compare/{sha}...{default}", "--jq", ".status"]
        ).strip()
    except GhError as exc:
        if any(marker in str(exc) for marker in GH_NOT_FOUND):
            raise RejectRefusedError(
                f"{cited}: no such commit or repository, or gh may not read it here"
            ) from exc
        raise RejectRefusedError(
            f"{cited} could not be checked, so the branch stays ({exc}); try again once gh answers"
        ) from exc
    if status in _NOT_HELD:
        raise RejectRefusedError(
            f"{cited} is not on its default branch ({default}): merge the work there first"
        )
    if status not in _HELD:
        raise RejectRefusedError(f"{cited} could not be checked: gh answered {status[:80]!r}")


def complete_kept_branch(
    store: RejectStore,
    repo: Path,
    branch: str,
    commit: str,
    reason: str,
    *,
    remote: str = "",
    default_refs: Sequence[str],
    lookups: Lookups,
    now: float,
    days: int,
) -> CompletionKeep:
    """Record that ``commit`` finished the kept work of ``branch``, which reopens the vote.

    Raises RejectRefusedError when ``commit`` is not a full commit on the default branch of
    a repository ``gh`` can read, was cited for this work before, the reason is unusable or
    no live record stands; RejectError on a damaged store or an unanswered git read.
    """
    named = _COMMIT.fullmatch(commit.strip())
    if named is None:
        raise RejectRefusedError(
            f"--commit takes <owner>/<repo>@<full commit id>, got {commit.strip()[:120]!r}"
        )
    why = clean_reasons(reason)
    cited = f"{named['repo']}@{named['sha']}"
    keep = named_completion(store, repo, branch, remote=remote, default_refs=default_refs)
    for earlier in related_completions(store, keep.tip, keep.commits, remote=remote):
        if (
            earlier.verdict_id != keep.verdict_id
            and earlier.completed_by.casefold() == cited.casefold()
        ):
            raise RejectRefusedError(
                f"{cited} was cited before for this work and vote 3 answered complete again: "
                "finish what that decision names, then cite the commit that holds it"
            )
    try:
        completed = mark_completed(keep, commit=cited, reason=why, now=now, max_age_days=days)
    except BranchKeepError as exc:
        raise RejectRefusedError(str(exc)) from exc
    _check_on_default_branch(named["repo"], named["sha"], lookups)
    store.write_completion(completed)
    return completed
