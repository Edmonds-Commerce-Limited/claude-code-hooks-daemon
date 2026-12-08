"""Plan 00637: the coordinator's no-value retire of an UNMERGED remote branch.

The owner ruling (Q17): a coordinator may delete an unmerged remote branch an
independent reviewer judged no-value, provided the verdict is ledgered, the branch
is listed in the daily report, and a branch with an open review comment is never
deleted. These fixtures pin each refusal. Every remote is a local bare repository
under ``tmp_path`` and ``gh`` is a fake runner, so nothing reaches a real remote.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig, BranchRejectConfig
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import branch_reject_remote as remote_route
from claude_code_hooks_daemon.core.branch_reject import (
    DECISION_KEEP,
    DECISION_NO_VALUE,
    DispatchRecord,
    LedgerLine,
    RejectError,
    RejectRefusedError,
    RejectRoute,
    Reviewer,
    Verdict,
    append_ledger,
    new_id,
    read_ledger,
    read_ledger_entries,
)
from claude_code_hooks_daemon.core.data_layer import reset_data_layer
from claude_code_hooks_daemon.handlers.pre_tool_use.destructive_git import DestructiveGitHandler
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from claude_code_hooks_daemon.utils.teamchat_seat import (
    ProbeReason,
    RoleKind,
    SeatContext,
    SeatState,
    TeamSeat,
)
from tests.support.git_fixtures import run_git
from tests.unit.core.test_branch_reject import HOUR, NOW, OPUS, _items, _reviewer
from tests.unit.core.test_branch_reject_remote import (
    PR,
    REMOTE,
    SLUG,
    FakeGh,
    _git,
    _heads,
    _pr,
    _tip,
    branches,
    origin_and_clone,
    review_threads,
    route,
    work,
)

__all__ = ["branches", "origin_and_clone", "route", "work"]

NO_PR = FakeGh([])


def _seat(*seats: TeamSeat) -> SeatContext:
    return SeatContext(SeatState.RESOLVED, ProbeReason.RESOLVED, seats=seats)


COORDINATOR = _seat(TeamSeat("alpha", RoleKind.DECLARED, "coordinator"))


def _issue(
    work: Path,
    branches: BranchesConfig,
    route: RejectRoute,
    gh: FakeGh,
    *,
    at: float = NOW - HOUR,
    decision: str = DECISION_NO_VALUE,
    reviewer: Reviewer | None = None,
) -> Verdict:
    """A coordinator's remote review: request, bound dispatch and a recorded verdict."""
    _subject, issued = remote_route.issue_remote_requests(
        work, branches, "main", "novel", route, gh, coordinator=True
    )
    (item,) = issued
    request = item.request
    judge = reviewer or _reviewer()
    route.store.write_dispatch(
        DispatchRecord(
            nonce=request.nonce,
            session_id=judge.session_id,
            tool_use_id="toolu_x",
            agent_id=judge.agent_id,
        )
    )
    verdict = Verdict(
        verdict_id=request.nonce,
        nonce=request.nonce,
        branch=request.branch,
        tip=request.tip,
        default_sha=request.default_sha,
        inventory=request.inventory,
        items=_items(request.inventory, decision),
        overall=decision,
        issued_at=at,
        reviewer=judge,
        remote=request.remote,
    )
    route.store.write_verdict(verdict)
    return verdict


def _retire(
    work: Path, branches: BranchesConfig, route: RejectRoute, gh: FakeGh, **kw: Any
) -> remote_route.RemoteRemoval:
    kw.setdefault("coordinator", True)
    return remote_route.delete_rejected_remote(work, branches, "main", "novel", route, gh, **kw)


def _untouched(work: Path, route: RejectRoute) -> None:
    assert "refs/heads/novel" in _heads(work)
    assert read_ledger_entries(route.ledger_path) == []


class TestCoordinatorSeat:
    def test_a_declared_coordinator_in_a_held_team_is_one(self) -> None:
        assert remote_route.coordinator_seat(COORDINATOR) is True

    def test_coordinator_in_one_of_several_teams_is_one(self) -> None:
        context = _seat(
            TeamSeat("alpha", RoleKind.DECLARED, "worker"),
            TeamSeat("beta", RoleKind.DECLARED, "Coordinator"),
        )
        assert remote_route.coordinator_seat(context) is True

    @pytest.mark.parametrize(
        "context",
        [
            _seat(TeamSeat("alpha", RoleKind.DECLARED, "worker")),
            _seat(TeamSeat("alpha", RoleKind.UNKNOWN)),
            _seat(TeamSeat("alpha", RoleKind.DECLARED, "worker", duty="coordinator")),
            _seat(),
            SeatContext.absent(ProbeReason.NO_RUNTIME_SIGNAL),
            SeatContext.unresolved(ProbeReason.COMMAND_TIMEOUT),
        ],
        ids=["worker", "unknown-role", "duty-only", "no-seats", "absent", "unresolved"],
    )
    def test_anything_else_is_not(self, context: SeatContext) -> None:
        assert remote_route.coordinator_seat(context) is False

    def test_the_probe_reads_the_session_environment(self) -> None:
        context = remote_route.probe_seat({}, detection_enabled=True)
        assert context.state is SeatState.ABSENT


def _prs(*records: dict[str, object]) -> list[remote_route.BranchPr]:
    return remote_route.parse_branch_prs(json.dumps(list(records)), "novel")


class TestRetirePr:
    def test_no_pull_request_is_accepted_for_a_coordinator_only(self) -> None:
        assert remote_route.retire_pr([], "novel", "a" * 40, coordinator=True) is None
        with pytest.raises(RejectRefusedError, match="coordinator"):
            remote_route.retire_pr([], "novel", "a" * 40, coordinator=False)

    def test_a_closed_pr_at_another_head_is_accepted_for_a_coordinator_only(self) -> None:
        prs = _prs(_pr(oid="b" * 40))
        assert remote_route.retire_pr(prs, "novel", "a" * 40, coordinator=True) is None
        with pytest.raises(RejectRefusedError, match="head commit"):
            remote_route.retire_pr(prs, "novel", "a" * 40, coordinator=False)

    @pytest.mark.parametrize("coordinator", [True, False])
    def test_a_closed_pr_at_the_tip_is_named(self, coordinator: bool) -> None:
        prs = _prs(_pr(oid="a" * 40))
        assert remote_route.retire_pr(prs, "novel", "a" * 40, coordinator=coordinator) == PR

    def test_a_fork_or_other_head_pr_is_not_the_branchs(self) -> None:
        prs = _prs(_pr(oid="a" * 40, isCrossRepository=True), _pr(oid="a" * 40, name="other"))
        assert prs == []

    @pytest.mark.parametrize(
        ("state", "needle"), [("OPEN", "is open"), ("MERGED", "merged"), ("ODD", "state")]
    )
    def test_an_open_merged_or_odd_pr_refuses_a_coordinator_too(
        self, state: str, needle: str
    ) -> None:
        with pytest.raises(RejectRefusedError, match=needle):
            remote_route.retire_pr(
                _prs(_pr(state, oid="a" * 40)), "novel", "a" * 40, coordinator=True
            )


class TestOpenReviewComments:
    def _prs(self, *records: dict[str, object]) -> list[remote_route.BranchPr]:
        return _prs(*records)

    def test_resolved_threads_pass_and_the_query_names_the_repository(self) -> None:
        gh = FakeGh([], threads={PR: review_threads(True, True)})
        remote_route.refuse_open_review_comments(gh, SLUG, "novel", self._prs(_pr(oid="a" * 40)))
        (call,) = gh.calls
        assert call[:2] == ["api", "graphql"]
        assert call[call.index("--hostname") + 1] == "github.com"
        assert "owner=acme" in call
        assert "name=widgets" in call
        assert f"number={PR}" in call

    @pytest.mark.parametrize(
        "repository",
        ["", "acme/widgets", "github.com/acme", "github.com//widgets", "github.com/acme/a/b"],
    )
    def test_a_malformed_repository_refuses_instead_of_raising_value_error(
        self, repository: str
    ) -> None:
        gh = FakeGh([])
        with pytest.raises(RejectRefusedError, match="host/owner/name"):
            remote_route.open_review_threads(gh, repository, PR)
        assert gh.calls == []

    def test_no_pull_request_asks_nothing(self) -> None:
        gh = FakeGh([])
        remote_route.refuse_open_review_comments(gh, SLUG, "novel", [])
        assert gh.calls == []

    def test_an_unresolved_thread_on_a_closed_pr_refuses(self) -> None:
        gh = FakeGh([], threads={PR: review_threads(True, False)})
        with pytest.raises(RejectRefusedError, match=f"#{PR}.*open review comment"):
            remote_route.refuse_open_review_comments(
                gh, SLUG, "novel", self._prs(_pr(oid="a" * 40))
            )

    def test_an_unresolved_thread_on_any_pr_refuses(self) -> None:
        gh = FakeGh([], threads={18: review_threads(False)})
        prs = self._prs(_pr(oid="a" * 40), _pr(oid="b" * 40, number=18))
        with pytest.raises(RejectRefusedError, match="#18"):
            remote_route.refuse_open_review_comments(gh, SLUG, "novel", prs)

    @pytest.mark.parametrize(
        "answer",
        [
            GhError("gh: not logged in"),
            "not json",
            ["a list"],
            {"errors": [{"message": "boom"}], "data": None},
            {"data": {"repository": {"pullRequest": None}}},
            {"data": {"repository": None}},
            review_threads(True, more=True),
            review_threads(True, total=2),
            {"data": {"repository": {"pullRequest": {"reviewThreads": {"nodes": []}}}}},
            {
                "data": {
                    "repository": {
                        "pullRequest": {
                            "reviewThreads": {
                                "totalCount": 1,
                                "pageInfo": {"hasNextPage": False},
                                "nodes": [{"isResolved": "yes"}],
                            }
                        }
                    }
                }
            },
        ],
        ids=[
            "gh-error",
            "not-json",
            "not-object",
            "graphql-errors",
            "no-pr",
            "no-repo",
            "truncated-page",
            "count-mismatch",
            "no-count",
            "untyped-flag",
        ],
    )
    def test_an_unreadable_answer_refuses(self, answer: object) -> None:
        gh = FakeGh([], threads={PR: answer})
        with pytest.raises(RejectRefusedError, match="could not be read"):
            remote_route.refuse_open_review_comments(
                gh, SLUG, "novel", self._prs(_pr(oid="a" * 40))
            )


class TestRequest:
    def test_a_coordinator_may_request_a_review_of_a_branch_with_no_pr(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        subject, issued = remote_route.issue_remote_requests(
            work, branches, "main", "novel", route, NO_PR, coordinator=True
        )
        assert subject.pr_number is None
        (item,) = issued
        assert item.request.remote == REMOTE
        assert item.request.tip == _tip(work)
        assert "no closed pull request" in item.prompt
        assert f"`{REMOTE}/novel`" in item.prompt

    @pytest.mark.parametrize("gh", [NO_PR, FakeGh([_pr(oid="b" * 40)])], ids=["no-pr", "stale"])
    def test_any_other_seat_is_refused_and_stores_nothing(
        self, work: Path, branches: BranchesConfig, route: RejectRoute, gh: FakeGh
    ) -> None:
        with pytest.raises(RejectRefusedError):
            remote_route.issue_remote_requests(work, branches, "main", "novel", route, gh)
        assert not (route.store.root / "requests").exists()

    def test_an_open_review_comment_refuses_the_request(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        gh = FakeGh([_pr(oid="b" * 40)], threads={PR: review_threads(False)})
        with pytest.raises(RejectRefusedError, match="open review comment"):
            remote_route.issue_remote_requests(
                work, branches, "main", "novel", route, gh, coordinator=True
            )
        assert not (route.store.root / "requests").exists()

    def test_the_closed_pr_route_refuses_an_open_review_comment_too(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        gh = FakeGh([_pr(oid=_tip(work))], threads={PR: review_threads(False)})
        with pytest.raises(RejectRefusedError, match="open review comment"):
            remote_route.issue_remote_requests(work, branches, "main", "novel", route, gh)

    def test_an_unreadable_pr_lookup_refuses(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        with pytest.raises(RejectRefusedError, match="could not be read"):
            remote_route.issue_remote_requests(
                work, branches, "main", "novel", route, FakeGh(GhError("x")), coordinator=True
            )

    def test_the_removal_window_is_shared_with_local_removals(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        """Task 2.4: a local removal plus a remote retire past the one limit refuses."""
        tight = replace(route, config=BranchRejectConfig(refuse_after=1, two_reviewer_after=1))
        append_ledger(
            tight.ledger_path,
            LedgerLine(
                branch="local-scratch",
                tip="1" * 40,
                default_sha="2" * 40,
                verdict_ids=(new_id(),),
                reviewer_agent_ids=("r0",),
                reviewer_models=(OPUS,),
                reply_sha256s=("a" * 64,),
                bundle_path="/m/x.bundle",
                bundle_sha256="c" * 64,
                restore_commands=("git branch local-scratch " + "1" * 40,),
                removed_at=NOW - HOUR,
            ),
        )
        with pytest.raises(RejectRefusedError, match="removal rate"):
            remote_route.issue_remote_requests(
                work, branches, "main", "novel", tight, NO_PR, coordinator=True
            )


class TestRetire:
    def test_a_coordinator_retires_a_no_pr_branch_on_a_no_value_verdict(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        tip = _tip(work)
        verdict = _issue(work, branches, route, NO_PR)
        removal = _retire(work, branches, route, NO_PR)
        assert "refs/heads/novel" not in _heads(work)
        assert (removal.tip, removal.pr_number) == (tip, None)
        assert removal.bundle.is_file()
        (line,) = read_ledger(route.ledger_path)
        assert (line.branch, line.remote, line.tip) == ("novel", REMOTE, tip)
        assert line.verdict_ids == (verdict.verdict_id,)
        assert line.bundle_path == str(removal.bundle)

    def test_a_closed_pr_at_another_head_is_retired_by_a_coordinator(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        stale = FakeGh([_pr(oid="b" * 40)])
        _issue(work, branches, route, stale)
        _retire(work, branches, route, stale)
        assert "refs/heads/novel" not in _heads(work)

    def test_no_verdict_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        with pytest.raises(RejectRefusedError, match="no reviewer verdict"):
            _retire(work, branches, route, NO_PR)
        _untouched(work, route)

    def test_a_keep_verdict_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        _issue(work, branches, route, NO_PR, decision=DECISION_KEEP)
        with pytest.raises(RejectRefusedError):
            _retire(work, branches, route, NO_PR)
        _untouched(work, route)

    def test_an_expired_verdict_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        lifetime = branches.reject.verdict_lifetime_hours * HOUR
        _issue(work, branches, route, NO_PR, at=NOW - lifetime - HOUR)
        with pytest.raises(RejectRefusedError, match="expired"):
            _retire(work, branches, route, NO_PR)
        _untouched(work, route)

    @pytest.mark.parametrize(
        "reviewer",
        [_reviewer(models=("claude-sonnet-4-5",)), _reviewer(downgraded=True)],
        ids=["below-opus", "downgraded"],
    )
    def test_a_reviewer_below_opus_or_downgraded_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute, reviewer: Reviewer
    ) -> None:
        _issue(work, branches, route, NO_PR, reviewer=reviewer)
        with pytest.raises(RejectRefusedError):
            _retire(work, branches, route, NO_PR)
        _untouched(work, route)

    def test_a_used_verdict_is_refused_the_second_time(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        tip = _tip(work)
        _issue(work, branches, route, NO_PR)
        _retire(work, branches, route, NO_PR)
        _git(work, "push", "-q", REMOTE, f"{tip}:refs/heads/novel")
        _git(work, "fetch", "-q", REMOTE)
        with pytest.raises((RejectRefusedError, RejectError)):
            _retire(work, branches, route, NO_PR)
        assert "refs/heads/novel" in _heads(work)

    @pytest.mark.parametrize(
        "context",
        [
            _seat(TeamSeat("alpha", RoleKind.DECLARED, "worker")),
            _seat(TeamSeat("alpha", RoleKind.UNKNOWN)),
            SeatContext.absent(ProbeReason.NO_RUNTIME_SIGNAL),
        ],
        ids=["worker", "unknown", "absent"],
    )
    def test_a_non_coordinator_cannot_spend_a_coordinator_verdict(
        self,
        work: Path,
        branches: BranchesConfig,
        route: RejectRoute,
        context: SeatContext,
    ) -> None:
        _issue(work, branches, route, NO_PR)
        with pytest.raises(RejectRefusedError, match="coordinator"):
            _retire(
                work,
                branches,
                route,
                NO_PR,
                coordinator=remote_route.coordinator_seat(context),
            )
        _untouched(work, route)

    def test_a_review_comment_opened_after_the_verdict_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        stale = FakeGh([_pr(oid="b" * 40)])
        _issue(work, branches, route, stale)
        commented = FakeGh([_pr(oid="b" * 40)], threads={PR: review_threads(False)})
        with pytest.raises(RejectRefusedError, match="open review comment"):
            _retire(work, branches, route, commented)
        _untouched(work, route)

    @pytest.mark.parametrize(
        "gh",
        [
            FakeGh(GhError("gh: timed out")),
            FakeGh([_pr(oid="b" * 40)], threads={PR: GhError("gh: auth")}),
            FakeGh([_pr(oid="b" * 40)], threads={PR: review_threads(True, more=True)}),
        ],
        ids=["pr-lookup", "thread-lookup", "truncated"],
    )
    def test_an_unreadable_gh_at_delete_time_is_refused(
        self, work: Path, branches: BranchesConfig, route: RejectRoute, gh: FakeGh
    ) -> None:
        _issue(work, branches, route, FakeGh([_pr(oid="b" * 40)]))
        with pytest.raises(RejectRefusedError, match="could not be read"):
            _retire(work, branches, route, gh)
        _untouched(work, route)

    def test_a_tip_moved_since_the_review_is_refused(
        self,
        origin_and_clone: tuple[Path, Path],
        branches: BranchesConfig,
        route: RejectRoute,
        tmp_path: Path,
    ) -> None:
        origin, work = origin_and_clone
        _issue(work, branches, route, NO_PR)
        other = tmp_path / "other"
        run_git(tmp_path, "clone", "-q", str(origin), str(other))
        run_git(other, "config", "user.email", "t@example.invalid")
        run_git(other, "config", "user.name", "Tester")
        run_git(other, "checkout", "-q", "novel")
        run_git(other, "commit", "-q", "--allow-empty", "-m", "more")
        run_git(other, "push", "-q", "origin", "novel")
        run_git(work, "fetch", "-q", REMOTE)
        with pytest.raises(RejectRefusedError, match="tip"):
            _retire(work, branches, route, NO_PR)
        assert _tip(work) in _heads(work)
        assert read_ledger_entries(route.ledger_path) == []


class TestDailyReport:
    def test_each_retired_remote_branch_gets_one_line(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        tip = _tip(work)
        verdict = _issue(work, branches, route, NO_PR)
        _retire(work, branches, route, NO_PR)
        (line,) = remote_route.remote_retirements(route.ledger_path, now=NOW + HOUR, hours=24)
        text = remote_route.retirement_line(line)
        assert f"{REMOTE}/novel" in text
        assert tip[:12] in text
        assert verdict.verdict_id in text
        assert verdict.reviewer.agent_id in text
        assert str(line.bundle_path) in text

    def test_local_old_and_refused_lines_are_not_listed(self, tmp_path: Path) -> None:
        ledger = tmp_path / "ledger.jsonl"
        base = LedgerLine(
            branch="x",
            tip="1" * 40,
            default_sha="2" * 40,
            verdict_ids=(new_id(),),
            reviewer_agent_ids=("r1",),
            reviewer_models=(OPUS,),
            reply_sha256s=("a" * 64,),
            bundle_path="/m/x.bundle",
            bundle_sha256="c" * 64,
            restore_commands=("git branch x " + "1" * 40,),
            removed_at=NOW,
        )
        append_ledger(ledger, base)
        append_ledger(ledger, replace(base, remote=REMOTE, removed_at=NOW - 48 * HOUR))
        assert remote_route.remote_retirements(ledger, now=NOW + HOUR, hours=24) == []

    def test_a_reviewer_model_count_mismatch_is_printed_not_dropped(self) -> None:
        line = LedgerLine(
            branch="x",
            tip="1" * 40,
            default_sha="2" * 40,
            verdict_ids=(new_id(),),
            reviewer_agent_ids=("r1", "r2"),
            reviewer_models=(OPUS,),
            reply_sha256s=("a" * 64,),
            bundle_path="/m/x.bundle",
            bundle_sha256="c" * 64,
            restore_commands=("git branch x " + "1" * 40,),
            removed_at=NOW,
            remote=REMOTE,
        )
        text = remote_route.retirement_line(line)
        assert "r1" in text
        assert "r2" in text
        assert "2 reviewer ids but 1 models" in text

    def test_a_missing_ledger_lists_nothing(self, tmp_path: Path) -> None:
        assert remote_route.remote_retirements(tmp_path / "none", now=NOW, hours=24) == []


class TestGuardsUnchanged:
    """The route is the ONLY way a verdict permits a remote delete."""

    @pytest.fixture(autouse=True)
    def _reset(self) -> Any:
        reset_data_layer()
        yield
        reset_data_layer()

    def test_a_valid_verdict_never_lets_a_bare_git_push_delete_through(
        self, work: Path, branches: BranchesConfig, route: RejectRoute
    ) -> None:
        tip = _tip(work)
        _issue(work, branches, route, NO_PR)
        handler = DestructiveGitHandler()
        denials = {
            f"git push {REMOTE} --delete novel": RuleID.GIT_PUSH_DELETE_REMOTE,
            f"git push --delete {REMOTE} novel": RuleID.GIT_PUSH_DELETE_REMOTE,
            f"git push {REMOTE} :novel": RuleID.GIT_PUSH_DELETE_REMOTE,
            f"git push --force-with-lease=novel:{tip} {REMOTE} :novel": RuleID.GIT_PUSH_FORCE,
        }
        for command, rule in denials.items():
            hook_input = {
                "tool_name": "Bash",
                "tool_input": {"command": command},
                "cwd": str(work),
            }
            result = handler.handle(hook_input)
            assert result.decision == "deny", command
            assert result.reason is not None
            assert rule in result.reason, command
        assert "refs/heads/novel" in _heads(work)
