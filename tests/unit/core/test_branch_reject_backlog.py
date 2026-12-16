"""Backlog removals and the per-remote scope of the removal-rate brake (issue 790).

A voted removal made while the open branch pool is over its cap clears a backlog: it
never counts toward ``refuse_after``. A removal made with the pool at or under its
cap counts as it always did, and the count is kept per remote scope.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchRejectConfig
from claude_code_hooks_daemon.core.branch_reject import (
    LedgerLine,
    RejectDeferredError,
    RejectRoute,
    RejectStore,
    append_ledger,
    approve_removal,
    read_ledger,
    read_ledger_entries,
    record_removal,
    used_state,
)
from tests.unit.core.test_branch_reject import (
    HOUR,
    NOW,
    _commit,
    _git,
    _issue,
    _ledger_line,
    _reviewer,
    _tip,
    config,
    repo,
    store,
)

__all__ = ["config", "repo", "store"]

CAP = 10


class _Pool:
    """An open pool that shrinks by one per removal, as a real clean-up shrinks it."""

    def __init__(self, count: int | None) -> None:
        self.count = count

    def read(self) -> tuple[int, int] | None:
        return None if self.count is None else (self.count, CAP)

    def removed(self) -> None:
        if self.count is not None:
            self.count -= 1


def _route(repo: Path, store: RejectStore, config: BranchRejectConfig, pool: _Pool) -> RejectRoute:
    return RejectRoute(
        store=store,
        ledger_path=repo / config.ledger_path,
        config=config,
        now=NOW,
        open_pool=pool.read,
    )


def _make_branches(repo: Path, count: int) -> list[str]:
    names = []
    for index in range(count):
        name = f"old{index}"
        _git(repo, "switch", "-q", "-c", name, "main")
        _commit(repo, f"src/{name}.py", f"x = {index}\n", f"add {name}")
        _git(repo, "switch", "-q", "main")
        names.append(name)
    return names


def _remove_voted(repo: Path, store: RejectStore, route: RejectRoute, name: str, pool: _Pool) -> LedgerLine:
    _issue(repo, store, branch=name, reviewer=_reviewer(agent_id=f"agent-{name}"))
    approval = approve_removal(repo, name, _tip(repo, name), route, default_ref="main")
    line = record_removal(approval, route)
    pool.removed()
    return line


def _run(repo: Path, store: RejectStore, route: RejectRoute, names: list[str], pool: _Pool) -> int:
    """Remove ``names`` in order; return how many went before one was deferred."""
    for done, name in enumerate(names):
        try:
            _remove_voted(repo, store, route, name, pool)
        except RejectDeferredError:
            return done
    return len(names)


class TestBacklogRemovals:
    def test_every_removal_on_a_pool_over_its_cap_goes_through(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        names = _make_branches(repo, 83)
        pool = _Pool(count=CAP + 83)
        route = _route(repo, store, config, pool)
        assert _run(repo, store, route, names, pool) == 83
        lines = read_ledger(route.ledger_path)
        assert len(lines) == 83
        assert all(line.backlog for line in lines)

    def test_a_pool_under_its_cap_defers_the_removal_past_the_limit(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        names = _make_branches(repo, config.refuse_after + 1)
        pool = _Pool(count=CAP - 1)
        route = _route(repo, store, config, pool)
        assert _run(repo, store, route, names, pool) == config.refuse_after
        assert not any(line.backlog for line in read_ledger(route.ledger_path))

    def test_a_pool_exactly_at_its_cap_counts(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        names = _make_branches(repo, 1)
        pool = _Pool(count=CAP)
        route = _route(repo, store, config, pool)
        (line,) = [_remove_voted(repo, store, route, names[0], pool)]
        assert line.backlog is False

    def test_a_run_that_crosses_under_the_cap_is_braked_from_the_crossing(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        backlog = 3
        names = _make_branches(repo, backlog + config.refuse_after + 1)
        pool = _Pool(count=CAP + backlog)
        route = _route(repo, store, config, pool)
        assert _run(repo, store, route, names, pool) == backlog + config.refuse_after
        lines = read_ledger(route.ledger_path)
        assert [line.backlog for line in lines] == [True] * backlog + [False] * config.refuse_after

    def test_an_unreadable_pool_counts_the_removal(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        names = _make_branches(repo, config.refuse_after + 1)
        pool = _Pool(count=None)
        route = _route(repo, store, config, pool)
        assert _run(repo, store, route, names, pool) == config.refuse_after

    def test_a_route_with_no_pool_reader_counts_the_removal(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        names = _make_branches(repo, config.refuse_after + 1)
        pool = _Pool(count=CAP + 50)
        route = replace(_route(repo, store, config, pool), open_pool=None)
        assert _run(repo, store, route, names, pool) == config.refuse_after

    def test_a_batch_judges_each_approval_after_the_ones_before_it(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        """Nothing of a batch is in the pool count yet, so ``pending`` stands for it."""
        _make_branches(repo, 1)
        _issue(repo, store, branch="old0", reviewer=_reviewer(agent_id="agent-old0"))
        pool = _Pool(count=CAP + 1)
        route = _route(repo, store, config, pool)
        under = approve_removal(
            repo, "old0", _tip(repo, "old0"), route, default_ref="main", pending_backlog=1
        )
        assert under.backlog is False
        over = approve_removal(repo, "old0", _tip(repo, "old0"), route, default_ref="main")
        assert over.backlog is True

    def test_the_backlog_flag_survives_the_ledger_round_trip(
        self, repo: Path, config: BranchRejectConfig
    ) -> None:
        path = repo / config.ledger_path
        append_ledger(path, replace(_ledger_line(removed_at=NOW - HOUR), backlog=True))
        (entry,) = read_ledger_entries(path)
        assert isinstance(entry, LedgerLine)
        assert entry.backlog is True


class TestOldRecordsCount:
    def test_a_ledger_line_without_the_flag_counts(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        path = repo / config.ledger_path
        line = _ledger_line(removed_at=NOW - HOUR)
        assert "backlog" not in line.to_dict()
        for _ in range(config.refuse_after):
            append_ledger(path, _ledger_line(removed_at=NOW - HOUR))
        _make_branches(repo, 1)
        _issue(repo, store, branch="old0", reviewer=_reviewer(agent_id="agent-old0"))
        route = _route(repo, store, config, _Pool(count=CAP - 1))
        with pytest.raises(RejectDeferredError):
            approve_removal(repo, "old0", _tip(repo, "old0"), route, default_ref="main")

    def test_backlog_lines_in_the_ledger_do_not_count(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        path = repo / config.ledger_path
        for _ in range(config.refuse_after + 5):
            append_ledger(path, replace(_ledger_line(removed_at=NOW - HOUR), backlog=True))
        entries = read_ledger_entries(path)
        assert used_state(entries, store, now=NOW, config=config).removals == 0


class TestPerRemoteScope:
    def _seed(self, path: Path, remote: str, count: int, config: BranchRejectConfig) -> None:
        for _ in range(count):
            append_ledger(path, replace(_ledger_line(removed_at=NOW - HOUR), remote=remote))

    def test_local_removals_do_not_count_against_a_remote(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        path = repo / config.ledger_path
        self._seed(path, "", config.refuse_after, config)
        entries = read_ledger_entries(path)
        local = used_state(entries, store, now=NOW, config=config, remote="")
        origin = used_state(entries, store, now=NOW, config=config, remote="origin")
        assert local.removals == config.refuse_after
        assert origin.removals == 0

    def test_remote_removals_do_not_count_against_local_ones(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        path = repo / config.ledger_path
        self._seed(path, "origin", config.refuse_after, config)
        _make_branches(repo, 1)
        _issue(repo, store, branch="old0", reviewer=_reviewer(agent_id="agent-old0"))
        route = _route(repo, store, config, _Pool(count=CAP - 1))
        approval = approve_removal(repo, "old0", _tip(repo, "old0"), route, default_ref="main")
        assert approval.remote == ""
        entries = read_ledger_entries(path)
        assert used_state(entries, store, now=NOW, config=config, remote="origin").removals == (
            config.refuse_after
        )

    def test_each_remote_is_counted_on_its_own(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        path = repo / config.ledger_path
        self._seed(path, "origin", 4, config)
        self._seed(path, "upstream", 7, config)
        entries = read_ledger_entries(path)
        counts = {
            remote: used_state(entries, store, now=NOW, config=config, remote=remote).removals
            for remote in ("origin", "upstream", "")
        }
        assert counts == {"origin": 4, "upstream": 7, "": 0}
