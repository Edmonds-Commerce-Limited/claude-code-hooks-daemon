"""A keep stamped by a fast clock lapses instead of living forever (Plan 00665, D7)."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import patch

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_inventory, branch_stop_guard
from claude_code_hooks_daemon.core.branch_inventory import BranchRecord, BranchState
from claude_code_hooks_daemon.core.branch_keep import (
    KEEP_SKEW_TOLERANCE_SECONDS,
    CompletionKeep,
    Keep,
    completion_lapsed,
    keep_lapsed,
)

_DAY = 86_400.0
_NOW = 1_800_000_000.0


class TestKeepLapsed:
    def test_a_fresh_keep_is_live(self) -> None:
        assert keep_lapsed(_NOW - _DAY, now=_NOW, max_age_days=30) is False

    def test_an_old_keep_lapses_at_the_limit(self) -> None:
        assert keep_lapsed(_NOW - 30 * _DAY, now=_NOW, max_age_days=30) is True
        assert keep_lapsed(_NOW - 29 * _DAY, now=_NOW, max_age_days=30) is False

    def test_a_stamp_a_little_ahead_counts_as_made_now(self) -> None:
        ahead = _NOW + KEEP_SKEW_TOLERANCE_SECONDS - 1
        assert keep_lapsed(ahead, now=_NOW, max_age_days=30) is False

    @pytest.mark.parametrize("years", [1, 5, 50])
    def test_a_stamp_far_in_the_future_lapses(self, years: int) -> None:
        assert keep_lapsed(_NOW + years * 365 * _DAY, now=_NOW, max_age_days=30) is True

    def test_a_stamp_just_past_the_tolerance_lapses(self) -> None:
        ahead = _NOW + KEEP_SKEW_TOLERANCE_SECONDS + 1
        assert keep_lapsed(ahead, now=_NOW, max_age_days=30) is True

    def test_the_exact_tolerance_boundary_stays_live(self) -> None:
        ahead = _NOW + KEEP_SKEW_TOLERANCE_SECONDS
        assert keep_lapsed(ahead, now=_NOW, max_age_days=30) is False


class TestConsumers:
    """The two readers of a keep stamp both apply the rule."""

    @staticmethod
    def _record(kept_at: float) -> BranchRecord:
        return BranchRecord(
            name="b",
            state=BranchState.MERGED_DEFAULT,
            local_tip="a" * 40,
            remote_tip=None,
            upstream=None,
            worktree=None,
            ahead=None,
            behind=None,
            lines=None,
            committed_at=None,
            age_days=None,
            parked_reason=None,
            plan=None,
            issue=None,
            kept_reason="why",
            kept_at=int(kept_at),
        )

    def test_the_stop_guard_does_not_hold_a_future_stamped_keep(self) -> None:
        config = BranchesConfig()
        with patch.object(branch_stop_guard.time, "time", return_value=_NOW):
            assert branch_stop_guard._is_kept(self._record(_NOW - _DAY), config) is True
            assert branch_stop_guard._is_kept(self._record(_NOW + 5 * 365 * _DAY), config) is False

    @pytest.mark.parametrize(
        ("stamp", "stale"),
        [(_NOW + 5 * 365 * _DAY, True), (_NOW + 60, False), (_NOW - _DAY, False)],
    )
    def test_the_inventory_marks_a_future_stamped_keep_stale(
        self, stamp: float, stale: bool
    ) -> None:
        run = SimpleNamespace(config=BranchesConfig(), repo=Path(), within_budget=lambda: True)
        keep = Keep(reason="why", by="u", at=int(stamp))
        with patch.object(branch_inventory, "read_branch_keeps", return_value={"b": keep}):
            out = branch_inventory._with_merged_pool(
                cast("Any", run), {"b": self._record(stamp)}, _NOW
            )
        assert out["b"].stale is stale


class TestCompletionLapsed:
    def _keep(self, recorded_at: float) -> CompletionKeep:
        return CompletionKeep(
            verdict_id="v",
            branch="b",
            tip="a" * 40,
            commits=(),
            remote="origin",
            recorded_at=recorded_at,
            citation="plan 1",
        )

    def test_a_future_record_lapses(self) -> None:
        keep = self._keep(_NOW + 10 * 365 * _DAY)
        assert completion_lapsed(keep, now=_NOW, max_age_days=30) is True

    def test_an_extension_stamped_in_the_future_lapses(self) -> None:
        keep = replace(self._keep(_NOW - _DAY), extended_at=_NOW + 10 * 365 * _DAY)
        assert completion_lapsed(keep, now=_NOW, max_age_days=30) is True

    def test_an_honest_extension_extends_a_record_that_would_have_lapsed(self) -> None:
        keep = replace(self._keep(_NOW - 100 * _DAY), extended_at=_NOW - _DAY)
        assert completion_lapsed(keep, now=_NOW, max_age_days=30) is False

    def test_a_recent_record_is_live(self) -> None:
        assert completion_lapsed(self._keep(_NOW - _DAY), now=_NOW, max_age_days=30) is False
