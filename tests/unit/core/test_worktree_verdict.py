"""The one worktree verdict: keep (a named reason), remove (lossless) or human (Plan 00646 Task 2.1)."""

from __future__ import annotations

from collections.abc import Sequence

import pytest

from claude_code_hooks_daemon.core.worktree_verdict import (
    KeepReason,
    Problem,
    VerdictKind,
    WorktreeFacts,
    judge_worktree,
)

_SCRATCH = "untracked/scratch/"


def _describe(blockers: Sequence[str]) -> str:
    return f"holds {len(blockers)} path(s) a removal would lose: {', '.join(blockers)}"


def _facts(
    *,
    problems: tuple[Problem, ...] = (),
    blockers: tuple[str, ...] = (),
    unstarted: str | None = None,
    human: str | None = None,
    held: str | None = None,
    foreign_side: bool = False,
    unpushed: bool = False,
    scratch_only: bool | None = None,
) -> WorktreeFacts:
    only = blockers == (_SCRATCH,) if scratch_only is None else scratch_only
    return WorktreeFacts(
        name="wt",
        problems=problems,
        problems_text="wt is not safe to reap: " + "; ".join(p.text for p in problems),
        blockers=lambda: blockers,
        scratch_only=lambda: only,
        describe_blockers=_describe,
        unstarted=lambda: unstarted,
        unpushed=lambda: unpushed,
        human=human,
        held=held,
        foreign_side=foreign_side,
    )


class TestKeepVerdicts:
    def test_unmerged_commits_keep_as_unmerged(self) -> None:
        verdict = judge_worktree(_facts(problems=(Problem(KeepReason.UNMERGED, "2 commit(s)"),)))
        assert verdict.kind is VerdictKind.KEEP
        assert verdict.keep is KeepReason.UNMERGED
        assert verdict.label == "keep: unmerged"

    def test_commits_no_remote_holds_keep_as_unpushed(self) -> None:
        verdict = judge_worktree(
            _facts(problems=(Problem(KeepReason.UNMERGED, "2 commit(s)"),), unpushed=True)
        )
        assert verdict.keep is KeepReason.UNPUSHED
        assert verdict.label == "keep: unpushed"

    def test_uncommitted_paths_keep_as_dirty(self) -> None:
        verdict = judge_worktree(_facts(problems=(Problem(KeepReason.DIRTY, "1 uncommitted"),)))
        assert verdict.keep is KeepReason.DIRTY

    def test_ignored_content_a_removal_would_lose_keeps_as_dirty(self) -> None:
        verdict = judge_worktree(_facts(blockers=("node_modules/",)))
        assert verdict.kind is VerdictKind.KEEP
        assert verdict.keep is KeepReason.DIRTY
        assert verdict.blockers == ("node_modules/",)
        assert "a removal would lose" in verdict.line("wt")

    def test_a_live_process_keeps_as_live_process(self) -> None:
        verdict = judge_worktree(_facts(problems=(Problem(KeepReason.LIVE_PROCESS, "pid 4"),)))
        assert verdict.keep is KeepReason.LIVE_PROCESS

    def test_an_owning_agent_keeps_as_live_process(self) -> None:
        verdict = judge_worktree(_facts(held="a running work-queue agent owns it"))
        assert verdict.keep is KeepReason.LIVE_PROCESS
        assert verdict.line("wt") == "wt: a running work-queue agent owns it"

    def test_a_worktree_inside_the_minimum_age_keeps_as_young(self) -> None:
        verdict = judge_worktree(_facts(problems=(Problem(KeepReason.YOUNG, "created 4s ago"),)))
        assert verdict.keep is KeepReason.YOUNG

    def test_an_unstarted_branch_needing_scratch_consent_keeps_as_young(self) -> None:
        verdict = judge_worktree(_facts(blockers=(_SCRATCH,), unstarted="unstarted: no commit"))
        assert verdict.keep is KeepReason.YOUNG
        assert verdict.line("wt") == (
            "wt: evacuation refused: unstarted: no commit; nothing was changed"
        )

    def test_the_most_urgent_reason_leads_and_all_are_listed(self) -> None:
        verdict = judge_worktree(
            _facts(
                problems=(
                    Problem(KeepReason.YOUNG, "young"),
                    Problem(KeepReason.UNMERGED, "ahead"),
                    Problem(KeepReason.LIVE_PROCESS, "pid"),
                )
            )
        )
        assert verdict.keep is KeepReason.LIVE_PROCESS
        assert set(verdict.reasons) == {
            KeepReason.LIVE_PROCESS,
            KeepReason.UNMERGED,
            KeepReason.YOUNG,
        }

    def test_the_reap_refusal_text_is_the_line_for_a_problem_keep(self) -> None:
        verdict = judge_worktree(_facts(problems=(Problem(KeepReason.DIRTY, "1 uncommitted"),)))
        assert verdict.line("wt") == "wt is not safe to reap: 1 uncommitted"


class TestRemoveVerdicts:
    def test_nothing_in_the_way_is_lossless(self) -> None:
        verdict = judge_worktree(_facts())
        assert verdict.kind is VerdictKind.REMOVE
        assert verdict.label == "remove: lossless"
        assert verdict.scratch_first is False

    def test_scratch_alone_is_lossless_once_archived(self) -> None:
        verdict = judge_worktree(_facts(blockers=(_SCRATCH,)))
        assert verdict.kind is VerdictKind.REMOVE
        assert verdict.label == "remove: lossless"
        assert verdict.scratch_first is True
        assert verdict.blockers == (_SCRATCH,)

    def test_a_path_under_scratch_is_not_scratch_alone_unless_the_predicate_says_so(self) -> None:
        verdict = judge_worktree(_facts(blockers=(_SCRATCH + "x.txt",), scratch_only=False))
        assert verdict.kind is VerdictKind.KEEP
        assert verdict.keep is KeepReason.DIRTY
        assert verdict.scratch_first is False


class TestHumanVerdicts:
    def test_an_unreadable_listing_or_probe_is_for_a_human(self) -> None:
        verdict = judge_worktree(_facts(human="liveness unknown: no process could be read"))
        assert verdict.kind is VerdictKind.HUMAN
        assert verdict.label == "human: liveness unknown: no process could be read"
        assert verdict.foreign_side is False

    def test_a_foreign_side_worktree_is_never_removable_from_this_side(self) -> None:
        verdict = judge_worktree(_facts(foreign_side=True))
        assert verdict.kind is VerdictKind.HUMAN
        assert verdict.foreign_side is True
        assert "other side" in verdict.detail

    @pytest.mark.parametrize(
        "problem", [KeepReason.DIRTY, KeepReason.UNMERGED, KeepReason.LIVE_PROCESS]
    )
    def test_foreign_side_outranks_every_keep_reason(self, problem: KeepReason) -> None:
        verdict = judge_worktree(
            _facts(problems=(Problem(problem, "x"),), foreign_side=True, blockers=("a",))
        )
        assert verdict.kind is VerdictKind.HUMAN
