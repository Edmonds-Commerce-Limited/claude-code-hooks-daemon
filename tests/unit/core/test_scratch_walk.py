"""The shared walk budget: one deadline and one inode cap (Plan 00665)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core.scratch_walk import WalkBudget


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class TestWalkBudget:
    def test_a_budget_with_room_left_spends_to_nothing(self) -> None:
        budget = WalkBudget(seconds=10, max_inodes=3)
        assert budget.spend() == ""
        assert budget.spent_reason == ""

    def test_the_inode_cap_stops_the_walk_and_stays_spent(self) -> None:
        budget = WalkBudget(seconds=10, max_inodes=2)
        assert budget.spend() == ""
        assert budget.spend() == ""
        reason = budget.spend()
        assert "inode cap of 2 reached" in reason
        assert budget.spend() == reason

    def test_the_deadline_stops_the_walk(self) -> None:
        clock = _Clock()
        budget = WalkBudget(seconds=5, max_inodes=100, clock=clock)
        assert budget.spend() == ""
        clock.now += 6
        assert "walk deadline reached" in budget.spend()

    def test_an_entry_that_overruns_its_share_stops_alone(self) -> None:
        clock = _Clock()
        budget = WalkBudget(seconds=10, max_inodes=100, clock=clock, entry_share=0.5)
        budget.begin_entry()
        clock.now += 6
        assert "entry cap of 50%" in budget.spend()
        assert budget.spent_reason == ""
        budget.begin_entry()
        assert budget.spend() == ""

    def test_a_budget_needs_positive_limits(self) -> None:
        with pytest.raises(ValueError):
            WalkBudget(seconds=0, max_inodes=1)
        with pytest.raises(ValueError):
            WalkBudget(seconds=1, max_inodes=0)

    @pytest.mark.parametrize("share", [0.0, 1.5])
    def test_an_entry_share_is_a_fraction_above_zero_up_to_one(self, share: float) -> None:
        with pytest.raises(ValueError):
            WalkBudget(seconds=1, max_inodes=1, entry_share=share)
