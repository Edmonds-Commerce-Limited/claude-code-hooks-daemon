"""Backlog removals and the per-remote scope of the removal-rate brake (issue 790).

A voted removal made while the open branch pool is over its cap clears a backlog: it
never counts toward ``refuse_after``. A removal made with the pool at or under its
cap counts as it always did, and the count is kept per remote scope.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchesConfig,
    BranchRejectConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.core.branch_creation import LABELS_RELATIVE_PATH
from claude_code_hooks_daemon.core.branch_reject import (
    ConsumedRecord,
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
from claude_code_hooks_daemon.core.branch_removal_request import open_pool_reader
from claude_code_hooks_daemon.daemon.branch_safety import delete_branches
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

    def read(self, branch: str, remote: str) -> tuple[int, int] | None:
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


def _remove_voted(
    repo: Path, store: RejectStore, route: RejectRoute, name: str, pool: _Pool
) -> LedgerLine:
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


def _park_branch(repo: Path, name: str) -> None:
    """A branch whose tip carries the park trailer, so the pools read it as parked."""
    _git(repo, "switch", "-q", "-c", name, "main")
    _commit(repo, f"src/{name}.py", "x = 0\n", f"park {name}\n\nParked-Reason: waiting")
    _git(repo, "switch", "-q", "main")


@pytest.fixture
def over_cap(repo: Path) -> BranchesConfig:
    """A real repository whose open pool (``feat`` and three more) is over a cap of 1."""
    _make_branches(repo, 3)
    _park_branch(repo, "parked")
    (repo / LABELS_RELATIVE_PATH).parent.mkdir(parents=True, exist_ok=True)
    (repo / LABELS_RELATIVE_PATH).write_text("{}", encoding="utf-8")
    return BranchesConfig(default="main", wip=BranchWipConfig(cap=1))


class TestTheRealPoolReader:
    def test_a_branch_in_the_open_pool_is_read_against_the_cap(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        reading = open_pool_reader(repo, over_cap)("old0", "")
        assert reading is not None
        count, cap = reading
        assert cap == 1
        assert count > cap

    def test_a_parked_branch_is_not_a_removal_from_the_open_pool(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        assert open_pool_reader(repo, over_cap)("parked", "") is None

    def test_a_branch_the_pools_do_not_hold_is_not_read(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        assert open_pool_reader(repo, over_cap)("no-such-branch", "") is None

    def test_a_ref_of_another_remote_is_not_read(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        assert open_pool_reader(repo, over_cap)("old0", "elsewhere") is None

    def test_a_pool_whose_mode_is_off_is_not_read(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        off = over_cap.model_copy(update={"wip": BranchWipConfig(cap=1, mode="off")})
        assert open_pool_reader(repo, off)("old0", "") is None

    def test_a_local_branch_whose_remote_copy_stays_is_not_read(
        self, repo: Path, over_cap: BranchesConfig, tmp_path: Path
    ) -> None:
        origin = tmp_path / "origin.git"
        _git(repo, "init", "-q", "--bare", str(origin))
        _git(repo, "remote", "add", "origin", str(origin))
        _git(repo, "push", "-q", "origin", "old0")
        _git(repo, "fetch", "-q", "origin")
        reader = open_pool_reader(repo, over_cap)
        assert reader("old0", "") is None
        assert reader("old0", "origin") is None
        assert reader("old1", "") is not None

    def test_a_missing_labels_snapshot_leaves_the_removal_counted(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        (repo / LABELS_RELATIVE_PATH).unlink()
        assert open_pool_reader(repo, over_cap)("old0", "") is None

    def test_an_unreadable_labels_snapshot_leaves_the_removal_counted(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        (repo / LABELS_RELATIVE_PATH).write_text("not json", encoding="utf-8")
        assert open_pool_reader(repo, over_cap)("old0", "") is None

    def test_a_present_empty_labels_snapshot_is_read(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        assert (repo / LABELS_RELATIVE_PATH).read_text(encoding="utf-8") == "{}"
        assert open_pool_reader(repo, over_cap)("old0", "") is not None

    def test_a_present_labels_snapshot_decides_the_pool_of_a_branch(
        self, repo: Path, over_cap: BranchesConfig
    ) -> None:
        """A label that marks a branch cleanable takes it out of the open pool."""
        (repo / LABELS_RELATIVE_PATH).write_text(
            json.dumps({"old0": {"group": "merged", "local_tip": _tip(repo, "old0")}}),
            encoding="utf-8",
        )
        reader = open_pool_reader(repo, over_cap)
        assert reader("old0", "") is None
        assert reader("old1", "") is not None

    def test_an_unreadable_repository_leaves_the_removal_counted(
        self, tmp_path: Path, over_cap: BranchesConfig
    ) -> None:
        assert open_pool_reader(tmp_path / "missing", over_cap)("old0", "") is None


class TestBacklogOnARealPool:
    def _route(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig, branches: BranchesConfig
    ) -> RejectRoute:
        return RejectRoute(
            store=store,
            ledger_path=repo / config.ledger_path,
            config=config,
            now=NOW,
            open_pool=open_pool_reader(repo, branches),
        )

    def test_a_parked_branch_counts_and_an_open_one_is_backlog(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig, over_cap: BranchesConfig
    ) -> None:
        route = self._route(repo, store, config, over_cap)
        _issue(repo, store, branch="parked", reviewer=_reviewer(agent_id="agent-parked"))
        _issue(repo, store, branch="old0", reviewer=_reviewer(agent_id="agent-old0"))
        parked = approve_removal(repo, "parked", _tip(repo, "parked"), route, default_ref="main")
        opened = approve_removal(repo, "old0", _tip(repo, "old0"), route, default_ref="main")
        assert parked.backlog is False
        assert opened.backlog is True

    def test_a_parked_branch_is_braked_while_the_pool_stays_over_its_cap(
        self, repo: Path, store: RejectStore, over_cap: BranchesConfig
    ) -> None:
        tight = BranchRejectConfig(refuse_after=1)
        route = self._route(repo, store, tight, over_cap)
        append_ledger(route.ledger_path, _ledger_line(branch="old", removed_at=NOW - HOUR))
        _issue(repo, store, branch="parked", reviewer=_reviewer(agent_id="agent-parked"))
        with pytest.raises(RejectDeferredError):
            approve_removal(repo, "parked", _tip(repo, "parked"), route, default_ref="main")

    def test_a_ledger_line_edited_to_backlog_does_not_override_the_shared_record(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        names = _make_branches(repo, 1)
        pool = _Pool(count=CAP - 1)
        route = _route(repo, store, config, pool)
        line = _remove_voted(repo, store, route, names[0], pool)
        assert line.backlog is False
        (shared,) = store.consumed()
        assert isinstance(shared, ConsumedRecord)
        assert shared.backlog is False
        edited = [replace(line, backlog=True)]
        assert used_state(edited, store, now=NOW, config=config).removals == 1

    def test_a_shared_backlog_record_is_the_one_that_clears_the_count(
        self, repo: Path, store: RejectStore, config: BranchRejectConfig
    ) -> None:
        names = _make_branches(repo, 1)
        pool = _Pool(count=CAP + 5)
        route = _route(repo, store, config, pool)
        line = _remove_voted(repo, store, route, names[0], pool)
        assert line.backlog is True
        (shared,) = store.consumed()
        assert shared.backlog is True
        assert used_state([line], store, now=NOW, config=config).removals == 0


class TestTheDeleteBatchWiring:
    def test_a_batch_over_the_cap_is_not_braked_by_its_own_removals(
        self, repo: Path, store: RejectStore, over_cap: BranchesConfig
    ) -> None:
        tight = BranchRejectConfig(refuse_after=1)
        route = RejectRoute(
            store=store,
            ledger_path=repo / tight.ledger_path,
            config=tight,
            now=NOW,
            open_pool=open_pool_reader(repo, over_cap),
        )
        for name in ("old0", "old1"):
            _issue(repo, store, branch=name, reviewer=_reviewer(agent_id=f"agent-{name}"))
        report = delete_branches(repo, ["old0", "old1"], protected_ref="main", reject_route=route)
        assert report.deleted == ("old0", "old1")
        assert all(line.backlog for line in read_ledger(route.ledger_path))

    def test_a_batch_on_a_pool_with_no_reader_is_braked_after_the_limit(
        self, repo: Path, store: RejectStore, over_cap: BranchesConfig
    ) -> None:
        tight = BranchRejectConfig(refuse_after=1)
        route = RejectRoute(
            store=store, ledger_path=repo / tight.ledger_path, config=tight, now=NOW
        )
        for name in ("old0", "old1"):
            _issue(repo, store, branch=name, reviewer=_reviewer(agent_id=f"agent-{name}"))
        report = delete_branches(repo, ["old0", "old1"], protected_ref="main", reject_route=route)
        assert report.refused is True
        assert report.deleted == ()
