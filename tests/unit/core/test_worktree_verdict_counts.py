"""Worktrees counted by verdict, with the command that clears each removable group (Plan 00646 Task 3.1)."""

from __future__ import annotations

from claude_code_hooks_daemon.core.worktree_verdict import (
    KeepReason,
    VerdictCounts,
    VerdictKind,
    WorktreeVerdict,
    count_verdicts,
    verdict_summary,
)

_KEEP = WorktreeVerdict(VerdictKind.KEEP, "x", keep=KeepReason.UNMERGED)
_REMOVE = WorktreeVerdict(VerdictKind.REMOVE, "nothing")
_REMOVE_SCRATCH = WorktreeVerdict(VerdictKind.REMOVE, "scratch", scratch_first=True)
_HUMAN = WorktreeVerdict(VerdictKind.HUMAN, "git could not say")
_FOREIGN = WorktreeVerdict(VerdictKind.HUMAN, "other side", foreign_side=True)
_COMMAND = "hooks-daemon worktree-reap --reap"


class TestCounting:
    def test_each_verdict_is_counted_once_in_its_own_group(self) -> None:
        counts = count_verdicts([_KEEP, _KEEP, _REMOVE, _REMOVE_SCRATCH, _HUMAN, _FOREIGN])
        assert counts == VerdictCounts(
            kept=2, removable=2, removable_scratch=1, human=1, foreign_side=1, incomplete=False
        )

    def test_a_foreign_side_worktree_is_not_also_a_human_one(self) -> None:
        counts = count_verdicts([_FOREIGN])
        assert counts.human == 0
        assert counts.foreign_side == 1

    def test_nothing_is_nothing(self) -> None:
        assert count_verdicts([]) == VerdictCounts(0, 0, 0, 0, 0, False)

    def test_an_unfinished_read_is_carried(self) -> None:
        assert count_verdicts([_KEEP], incomplete=True).incomplete is True


class TestSummaryLines:
    def test_every_group_is_counted_and_each_removable_group_names_its_command(self) -> None:
        lines = verdict_summary(
            count_verdicts([_KEEP, _REMOVE, _REMOVE_SCRATCH, _HUMAN, _FOREIGN]),
            reap_command=_COMMAND,
        )
        text = "\n".join(lines)
        assert "1 kept" in text
        assert "2 removable" in text
        assert "1 human" in text
        assert "1 foreign-side" in text
        assert f"`{_COMMAND}`" in text
        assert "1 archives its scratch" in text

    def test_no_removable_group_means_no_clear_command(self) -> None:
        lines = verdict_summary(count_verdicts([_KEEP, _HUMAN]), reap_command=_COMMAND)
        assert _COMMAND not in "\n".join(lines)

    def test_a_foreign_side_worktree_is_said_to_be_left_to_its_own_side(self) -> None:
        text = "\n".join(verdict_summary(count_verdicts([_FOREIGN]), reap_command=_COMMAND))
        assert "never removed from this side" in text

    def test_only_kept_worktrees_are_silent(self) -> None:
        assert verdict_summary(count_verdicts([_KEEP, _KEEP]), reap_command=_COMMAND) == []

    def test_no_worktree_is_silent(self) -> None:
        assert verdict_summary(count_verdicts([]), reap_command=_COMMAND) == []

    def test_an_unfinished_read_that_found_nothing_still_says_partial(self) -> None:
        lines = verdict_summary(count_verdicts([], incomplete=True), reap_command=_COMMAND)
        text = "\n".join(lines)
        assert "partial" in text
        assert "0 kept, 0 removable, 0 human, 0 foreign-side" in text
        assert _COMMAND not in text

    def test_an_unfinished_read_that_found_only_kept_worktrees_says_partial(self) -> None:
        lines = verdict_summary(count_verdicts([_KEEP], incomplete=True), reap_command=_COMMAND)
        assert "partial" in "\n".join(lines)

    def test_an_unfinished_read_says_the_counts_are_partial(self) -> None:
        lines = verdict_summary(count_verdicts([_REMOVE], incomplete=True), reap_command=_COMMAND)
        assert "partial" in "\n".join(lines)
