"""The pool warning knows which branches an open pull request heads (GitHub #845)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core import branch_ladder, branch_open_pr_record
from claude_code_hooks_daemon.core.branch_creation import WorkGroup
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.core.branch_ladder import (
    LadderLevel,
    PoolPressure,
    PoolReading,
    pressure_lines,
)
from claude_code_hooks_daemon.core.branch_open_pr_record import (
    HandedPr,
    record_open_prs,
    recorded_open_prs,
)

_NOW = 2_000_000_000.0


def _pr(number: int, base: str = "main") -> HandedPr:
    return HandedPr(number, base, "a" * 40)


def _pressure(*names: str, pool: Pool = Pool.OPEN, stale: tuple[str, ...] = ()) -> PoolPressure:
    """A pool of ``names``, the first the oldest."""
    work = tuple(
        WorkGroup(name=name, names=frozenset({name}), committed=1_000_000.0 + at, pool=pool)
        for at, name in enumerate(names)
    )
    return PoolPressure(pool, len(work), len(work) + 1, LadderLevel.STRONG, work, stale=stale)


def test_a_branch_without_a_pull_request_is_named_first() -> None:
    lines = pressure_lines(_pressure("in-review", "at-work"), now=_NOW, prs={"in-review": _pr(7)})
    assert "at-work" in lines[1]
    assert "in-review" not in lines[1]


def test_the_warning_says_how_the_others_leave() -> None:
    text = "\n".join(
        pressure_lines(_pressure("in-review", "at-work"), now=_NOW, prs={"in-review": _pr(7)})
    )
    assert "in-review (#7 into main)" in text
    assert "free once its work is in the default branch or a declared integration line" in text


def test_a_pull_request_into_another_branch_names_it() -> None:
    """A merge into a branch of a stack leaves the work outside the default branch."""
    lines = pressure_lines(_pressure("top"), now=_NOW, prs={"top": _pr(7, "feat-x")})
    assert "merge pull request #7 (into feat-x)" in lines[1]
    assert "a merge into another branch does not free it" in "\n".join(lines)


def test_when_all_are_in_review_the_route_is_the_merge() -> None:
    lines = pressure_lines(_pressure("one", "two"), now=_NOW, prs={"one": _pr(7), "two": _pr(8)})
    assert "one" in lines[1]
    assert "merge pull request #7" in lines[1]
    assert "branch-park" not in lines[1]


def test_without_a_record_the_oldest_is_named() -> None:
    pressure = _pressure("old", "new")
    assert pressure_lines(pressure, now=_NOW) == pressure_lines(pressure, now=_NOW, prs={})
    assert "old" in pressure_lines(pressure, now=_NOW)[1]


@pytest.mark.parametrize("pool", [Pool.PARKED, Pool.MERGED])
def test_the_other_pools_are_worded_as_before(pool: Pool) -> None:
    pressure = _pressure("one", "two", pool=pool)
    assert pressure_lines(pressure, now=_NOW, prs={"one": _pr(7)}) == pressure_lines(
        pressure, now=_NOW
    )


def test_a_long_list_is_cut() -> None:
    names = [f"b-{at}" for at in range(9)]
    text = "\n".join(
        pressure_lines(
            _pressure(*names), now=_NOW, prs={name: _pr(at) for at, name in enumerate(names)}
        )
    )
    assert "and 4 more" in text


def test_the_notice_reads_the_record(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    now = time.time()
    record_open_prs(tmp_path, {"in-review": _pr(7)}, now=now)
    monkeypatch.setattr(branch_open_pr_record.ProjectContext, "is_initialized", lambda: True)
    monkeypatch.setattr(
        branch_open_pr_record.ProjectContext, "daemon_untracked_dir", lambda: tmp_path
    )
    reading = PoolReading(pressures=(_pressure("in-review", "at-work"),))
    monkeypatch.setattr(branch_ladder, "try_pool_pressures", lambda *_args: reading)
    lines = branch_ladder.ladder_notice(
        tmp_path, BranchesConfig(), session_id=None, throttle=None, now=now
    )
    assert "at-work" in lines[1]
    assert "in-review (#7 into main)" in "\n".join(lines)


def test_no_project_means_no_record(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(branch_open_pr_record.ProjectContext, "is_initialized", lambda: False)
    assert recorded_open_prs(now=_NOW) == {}
