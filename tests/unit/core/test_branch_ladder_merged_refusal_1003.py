"""The ladder says a merged pool refuses only when the creation guard would (GitHub #1003).

The creation report refuses on the merged pool only while the open pool is over its
cap (Plan 00656 R3). The ladder set ``refuses`` from the pool's mode alone, so the stop
hook said "a new branch is refused" when branch-preflight said no pool refuses it.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_ladder
from claude_code_hooks_daemon.core.branch_creation import PoolsReading, WorkGroup
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.core.branch_ladder import (
    LadderLevel,
    pool_base,
    pool_pressures,
    pressure_lines,
)

_CONFIG = BranchesConfig.model_validate(
    {
        "wip": {"cap": 4, "creation_grace": 0, "count_remote": False},
        "merged": {"cap": 2, "mode": "block"},
        "parked": {"cap": 1, "mode": "block"},
    }
)


def _work(pool: Pool, count: int) -> list[WorkGroup]:
    return [
        WorkGroup(
            name=f"{pool.value}-{i}",
            names=frozenset({f"{pool.value}-{i}"}),
            committed=1_000_000.0 + i,
            pool=pool,
        )
        for i in range(count)
    ]


def _pressures(
    monkeypatch: pytest.MonkeyPatch, *, open_count: int, merged: int = 0, parked: int = 0
) -> dict[Pool, branch_ladder.PoolPressure]:
    groups = {
        Pool.OPEN: _work(Pool.OPEN, open_count),
        Pool.MERGED: _work(Pool.MERGED, merged),
        Pool.PARKED: _work(Pool.PARKED, parked),
    }
    counts = {pool: len(works) for pool, works in groups.items()}
    monkeypatch.setattr(
        branch_ladder, "read_pools", lambda *_args, **_kwargs: PoolsReading(groups, counts)
    )
    return {p.pool: p for p in pool_pressures(Path("/unused"), _CONFIG, {})}


class TestTheMergedPoolRefusesOnlyWhileTheOpenPoolIsOverItsCap:
    def test_open_under_its_cap_merged_past_its_cap_does_not_claim_a_refusal(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base = pool_base(_CONFIG, Pool.MERGED)
        found = _pressures(monkeypatch, open_count=1, merged=base)
        pressure = found[Pool.MERGED]
        assert pressure.level is LadderLevel.BLOCK
        assert pressure.refuses is False
        assert "a new branch is refused" not in "\n".join(
            pressure_lines(pressure, now=2_000_000_000.0)
        )

    def test_open_over_its_cap_merged_past_its_cap_refuses(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base = pool_base(_CONFIG, Pool.MERGED)
        found = _pressures(monkeypatch, open_count=5, merged=base)
        assert found[Pool.MERGED].refuses is True
        assert "a new branch is refused" in "\n".join(
            pressure_lines(found[Pool.MERGED], now=2_000_000_000.0)
        )

    def test_open_exactly_at_its_cap_is_not_over_it(self, monkeypatch: pytest.MonkeyPatch) -> None:
        base = pool_base(_CONFIG, Pool.MERGED)
        found = _pressures(monkeypatch, open_count=4, merged=base)
        assert found[Pool.MERGED].refuses is False


class TestTheParkedPoolIsUnchanged:
    def test_a_parked_pool_past_its_cap_refuses_whatever_the_open_pool(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        base = pool_base(_CONFIG, Pool.PARKED)
        found = _pressures(monkeypatch, open_count=1, parked=base)
        assert found[Pool.PARKED].refuses is True
