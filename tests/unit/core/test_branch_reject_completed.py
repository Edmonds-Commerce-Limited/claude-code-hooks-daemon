"""``branch-reject completed``: the kept work was finished in another commit (GitHub #1137).

A vote-3 ``complete`` holds a branch until its completion date. When the work is finished
without merging that branch, the verb names the commit that holds it and opens the next
round at once. It decides nothing: the voters are shown the commit and judge it.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchRejectConfig
from claude_code_hooks_daemon.core.branch_block import Lookups
from claude_code_hooks_daemon.core.branch_keep import CompletionKeep, completion_days
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_COMPLETE,
    DECISION_KEEP,
    VOTE_DECIDE,
    VOTE_DEFEND,
    RejectRefusedError,
    RejectStore,
    issue_requests,
)
from claude_code_hooks_daemon.core.branch_reject_completed import complete_kept_branch
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from tests.unit.core.test_branch_reject import DAY, NOW, REASONS, _git, config, repo, store
from tests.unit.core.test_branch_reject_decider import (
    TestCompletionFinality as _Finality,
)
from tests.unit.core.test_branch_reject_decider import _approve, _route, _stop_reviewer

__all__ = ["config", "repo", "store"]

SHA = "a" * 40
CITED = f"example/other@{SHA}"
WHY = "the fix and its tests are ported"
DAYS = completion_days(BranchesConfig())
Ask = Callable[[Sequence[str]], str]


def _gh(status: str = "ahead", *, default: str = "trunk", error: str = "") -> Ask:
    """A ``gh`` whose repository ``example/other`` answers ``status`` for every commit."""

    def ask(args: Sequence[str]) -> str:
        if error:
            raise GhError(error)
        if args[1] == "repos/example/other":
            return f"{default}\n"
        assert args[1].startswith("repos/example/other/compare/"), args
        assert args[1].endswith(f"...{default}"), args
        return f"{status}\n"

    return ask


def _completed(
    repo: Path,
    store: RejectStore,
    *,
    commit: str = CITED,
    reason: str = WHY,
    gh: Ask | None = None,
    now: float = NOW + DAY,
    remote: str = "",
) -> CompletionKeep:
    return complete_kept_branch(
        store,
        repo,
        "feat",
        commit,
        reason,
        remote=remote,
        default_refs=("refs/heads/main",),
        lookups=Lookups(gh=gh or _gh(), plan_status=lambda _n: None, default_ref="main"),
        now=now,
        days=DAYS,
    )


@pytest.fixture
def kept(repo: Path, store: RejectStore, config: BranchRejectConfig) -> RejectStore:
    """The store after vote 3 answered ``complete`` on ``feat``."""
    _Finality._complete(repo, store, config)
    return store


@pytest.mark.parametrize("status", ["ahead", "identical"])
def test_a_commit_on_the_default_branch_opens_a_round_that_quotes_it(
    repo: Path, kept: RejectStore, config: BranchRejectConfig, status: str
) -> None:
    _completed(repo, kept, gh=_gh(status))
    (record,) = kept.completions()
    assert (record.completed_by, record.completed_reason) == (CITED, WHY)
    assert record.completed_at == NOW + DAY
    route = _route(repo, kept, config, now=NOW + DAY)
    (defence,) = issue_requests(repo, "feat", route, reasons=REASONS)
    assert defence.request.vote == VOTE_DEFEND
    assert CITED in defence.prompt
    assert f"the requester says of it: {WHY}" in defence.prompt
    assert "cited before" not in defence.prompt
    _stop_reviewer(kept, defence.request, defence.prompt, DECISION_KEEP, now=NOW + DAY)
    (decider,) = issue_requests(repo, "feat", route, reasons=REASONS)
    assert decider.request.vote == VOTE_DECIDE
    assert CITED in decider.prompt


def test_the_verb_itself_lets_nothing_be_deleted(
    repo: Path, kept: RejectStore, config: BranchRejectConfig
) -> None:
    _completed(repo, kept)
    with pytest.raises(RejectRefusedError, match="no reviewer verdict"):
        _approve(repo, _route(repo, kept, config, now=NOW + DAY))


@pytest.mark.parametrize(
    ("gh", "named"),
    [
        (_gh("behind"), "not on its default branch"),
        (_gh("diverged"), "not on its default branch"),
        (_gh(""), "could not be checked"),
        (_gh(default=""), "could not be checked"),
        (_gh(error="HTTP 404: Not Found"), "no such commit or repository"),
        (_gh(error="gh is not installed"), "could not be checked"),
    ],
)
def test_a_commit_that_is_not_proven_there_keeps_the_branch(
    repo: Path, kept: RejectStore, config: BranchRejectConfig, gh: Ask, named: str
) -> None:
    with pytest.raises(RejectRefusedError, match=named):
        _completed(repo, kept, gh=gh)
    assert kept.completions()[0].completed_at is None
    with pytest.raises(RejectRefusedError, match="final"):
        issue_requests(repo, "feat", _route(repo, kept, config, now=NOW + DAY), reasons=REASONS)


@pytest.mark.parametrize(
    "commit", ["", SHA, "example/other", "example/other@abc123", f"a/b/c@{SHA}", f"../x@{SHA}"]
)
def test_a_citation_that_names_no_full_commit_is_refused(
    repo: Path, kept: RejectStore, commit: str
) -> None:
    with pytest.raises(RejectRefusedError, match="<owner>/<repo>@<full commit id>"):
        _completed(repo, kept, commit=commit)


@pytest.mark.parametrize("reason", ["", "two\nlines"])
def test_an_unusable_reason_is_refused(repo: Path, kept: RejectStore, reason: str) -> None:
    with pytest.raises(RejectRefusedError):
        _completed(repo, kept, reason=reason)


def test_without_a_standing_record_it_is_refused(repo: Path, store: RejectStore) -> None:
    with pytest.raises(RejectRefusedError, match="no standing completion record"):
        _completed(repo, store)


def test_a_citation_for_the_local_branch_leaves_a_remote_record_alone(
    repo: Path, kept: RejectStore
) -> None:
    with pytest.raises(RejectRefusedError, match="no standing completion record"):
        _completed(repo, kept, remote="origin")
    assert kept.completions()[0].completed_at is None


def test_a_record_already_back_in_the_vote_takes_no_second_commit(
    repo: Path, kept: RejectStore
) -> None:
    _completed(repo, kept)
    with pytest.raises(RejectRefusedError, match="branch-reject request"):
        _completed(repo, kept, commit=f"example/other@{'b' * 40}", now=NOW + 2 * DAY)


def test_after_a_second_complete_the_same_commit_opens_nothing(
    repo: Path, kept: RejectStore, config: BranchRejectConfig
) -> None:
    _completed(repo, kept)
    late = NOW + DAY
    route = _route(repo, kept, config, now=late)
    (defence,) = issue_requests(repo, "feat", route, reasons=REASONS)
    _stop_reviewer(kept, defence.request, defence.prompt, DECISION_KEEP, now=late)
    (decider,) = issue_requests(repo, "feat", route, reasons=REASONS)
    _stop_reviewer(kept, decider.request, decider.prompt, DECISION_COMPLETE, now=late)
    assert len(kept.completions()) == 2
    with pytest.raises(RejectRefusedError, match="cited before"):
        _completed(repo, kept, commit=f"Example/Other@{SHA}", now=late + DAY)
    _completed(repo, kept, commit=f"example/other@{'b' * 40}", now=late + DAY)
    (again,) = issue_requests(
        repo, "feat", _route(repo, kept, config, now=late + DAY), reasons=REASONS
    )
    assert "b" * 40 in again.prompt
    assert f"cited before for the same work, and answered complete again: {CITED}" in again.prompt


@pytest.mark.parametrize("moved", [False, True])
def test_the_refusal_names_the_date_and_this_way_out(
    repo: Path, kept: RejectStore, config: BranchRejectConfig, moved: bool
) -> None:
    if moved:
        _git(repo, "switch", "-q", "feat")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "a token commit")
        _git(repo, "switch", "-q", "main")
    route = _route(repo, kept, config, now=NOW + DAY)
    with pytest.raises(RejectRefusedError) as refused:
        issue_requests(repo, "feat", route, reasons=REASONS)
    assert "completion date 20" in str(refused.value)
    assert "branch-reject completed feat --commit" in str(refused.value)


def test_the_delete_refusal_names_them_too(
    repo: Path, kept: RejectStore, config: BranchRejectConfig
) -> None:
    with pytest.raises(RejectRefusedError) as refused:
        _approve(repo, _route(repo, kept, config, now=NOW + DAY))
    assert "completion date 20" in str(refused.value)
    assert "branch-reject completed feat --commit" in str(refused.value)


def test_a_record_written_before_the_verb_is_still_read(kept: RejectStore) -> None:
    (record,) = kept.completions()
    old = {k: v for k, v in record.to_dict().items() if not k.startswith("completed_")}
    assert CompletionKeep.from_dict(old) == record
