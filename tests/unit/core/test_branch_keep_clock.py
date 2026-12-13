"""A keep stamped by a fast clock lapses instead of living forever (Plan 00665, D7)."""

from __future__ import annotations

import pytest

from claude_code_hooks_daemon.core.branch_keep import (
    KEEP_SKEW_TOLERANCE_SECONDS,
    CompletionKeep,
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

    def test_a_recent_record_is_live(self) -> None:
        assert completion_lapsed(self._keep(_NOW - _DAY), now=_NOW, max_age_days=30) is False
