"""``branch-block``: a branch blocked on a checkable blocker (Plan 00637 Task 4.7, D10)."""

from __future__ import annotations

import subprocess
import threading
import time
from collections.abc import Sequence
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core import branch_block
from claude_code_hooks_daemon.core.branch_block import (
    BranchBlockError,
    Lookups,
    announce_ended_blocks,
    block_branch,
    blocker_resolved,
    end_blocked,
    parse_blocker,
    read_block_records,
    unblock_branch,
)
from claude_code_hooks_daemon.core.branch_block import cached_gh as default_lookups_gh_cache
from claude_code_hooks_daemon.core.branch_park import (
    park_branch,
    park_history_for,
    read_park_record,
)
from claude_code_hooks_daemon.utils.github_issue_validity import GhError
from tests.support.git_fixtures import git_setup_timeout


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "commit.gpgsign=false", *args],
        check=True,
        capture_output=True,
        text=True,
        timeout=git_setup_timeout(),
    ).stdout.strip()


class _Gh:
    """An injectable ``gh``: answers ``state`` for each issue number, or fails."""

    def __init__(self, states: dict[str, str] | None = None, *, broken: bool = False) -> None:
        self.states = states or {}
        self.broken = broken
        self.calls: list[Sequence[str]] = []

    def __call__(self, args: Sequence[str]) -> str:
        self.calls.append(args)
        if self.broken:
            raise GhError("gh is not installed")
        number = args[1].rsplit("/", 1)[-1]
        if number not in self.states:
            raise GhError("gh exited 1: not found")
        return self.states[number] + "\n"


def _lookups(
    gh: _Gh | None = None, plans: dict[int, str] | None = None, default: str | None = "main"
) -> Lookups:
    known = plans or {}
    return Lookups(gh=gh or _Gh(), plan_status=known.get, default_ref=default)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Tess")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    for name in ("work", "dep"):
        _git(root, "checkout", "-q", "-b", name, "main")
        (root / f"{name}.txt").write_text(name)
        _git(root, "add", f"{name}.txt")
        _git(root, "commit", "-q", "-m", name)
    _git(root, "checkout", "-q", "main")
    return root


class TestParse:
    @pytest.mark.parametrize(
        ("text", "kind", "ident"),
        [
            ("#12", "issue", "12"),
            ("https://github.com/o/r/issues/7", "issue", "7"),
            ("https://github.com/o/r/pull/9", "pr", "9"),
            ("plan:637", "plan", "637"),
            ("dep", "branch", "dep"),
        ],
    )
    def test_the_accepted_shapes(self, text: str, kind: str, ident: str) -> None:
        blocker = parse_blocker(text)
        assert (blocker.kind, blocker.ident) == (kind, ident)

    @pytest.mark.parametrize("text", ["", "waiting for the vendor", "  ", "#", "plan:abc"])
    def test_free_text_refuses(self, text: str) -> None:
        with pytest.raises(BranchBlockError):
            parse_blocker(text)


class TestBlocking:
    def test_an_open_issue_is_accepted_and_recorded(self, repo: Path) -> None:
        block_branch(repo, "work", "#5", lookups=_lookups(_Gh({"5": "open"})))
        record = read_block_records(repo)["work"]
        assert record.blocker == "issue:5"

    def test_a_closed_issue_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="already closed"):
            block_branch(repo, "work", "#5", lookups=_lookups(_Gh({"5": "closed"})))
        assert read_block_records(repo) == {}

    def test_an_unreadable_gh_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="could not be checked"):
            block_branch(repo, "work", "#5", lookups=_lookups(_Gh(broken=True)))

    def test_an_unknown_issue_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="could not be checked"):
            block_branch(repo, "work", "#99", lookups=_lookups(_Gh({"5": "open"})))

    def test_a_pull_request_url_is_looked_up_as_an_issue(self, repo: Path) -> None:
        gh = _Gh({"9": "open"})
        block_branch(repo, "work", "https://github.com/o/r/pull/9", lookups=_lookups(gh))
        assert gh.calls and "repos/o/r/issues/9" in gh.calls[0][1]

    def test_a_live_plan_is_accepted_and_a_terminal_one_refused(self, repo: Path) -> None:
        block_branch(repo, "work", "plan:637", lookups=_lookups(plans={637: "In Progress"}))
        unblock_branch(repo, "work")
        with pytest.raises(BranchBlockError, match="terminal"):
            block_branch(repo, "work", "plan:637", lookups=_lookups(plans={637: "Complete"}))

    def test_an_unknown_plan_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="no plan 637"):
            block_branch(repo, "work", "plan:637", lookups=_lookups())

    def test_another_open_branch_is_accepted(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        assert read_block_records(repo)["work"].blocker == "branch:dep"

    def test_a_missing_branch_blocker_is_refused(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="no branch"):
            block_branch(repo, "work", "nothing-here", lookups=_lookups())

    def test_a_parked_branch_blocker_is_refused(self, repo: Path) -> None:
        park_branch(repo, "dep", reason="waiting", remote="origin", commit=False, push=False)
        with pytest.raises(BranchBlockError, match="parked"):
            block_branch(repo, "work", "dep", lookups=_lookups())

    def test_a_blocked_branch_blocker_is_refused_so_no_cycle(self, repo: Path) -> None:
        block_branch(repo, "dep", "plan:1", lookups=_lookups(plans={1: "In Progress"}))
        with pytest.raises(BranchBlockError, match="blocked"):
            block_branch(repo, "work", "dep", lookups=_lookups(plans={1: "In Progress"}))

    def test_a_branch_cannot_block_on_itself(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="itself"):
            block_branch(repo, "work", "work", lookups=_lookups())

    def test_the_blocked_branch_must_exist(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="no local branch"):
            block_branch(repo, "ghost", "dep", lookups=_lookups())


class TestResolution:
    def test_a_closed_issue_resolves_the_block(self, repo: Path) -> None:
        block_branch(repo, "work", "#5", lookups=_lookups(_Gh({"5": "open"})))
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups(_Gh({"5": "open"}))) is False
        assert blocker_resolved(repo, record, _lookups(_Gh({"5": "closed"}))) is True

    def test_an_unreadable_gh_reads_as_resolved_so_the_branch_counts_as_open(
        self, repo: Path
    ) -> None:
        block_branch(repo, "work", "#5", lookups=_lookups(_Gh({"5": "open"})))
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups(_Gh(broken=True))) is True

    def test_a_terminal_plan_resolves_the_block(self, repo: Path) -> None:
        block_branch(repo, "work", "plan:7", lookups=_lookups(plans={7: "In Progress"}))
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups(plans={7: "Cancelled"})) is True

    def test_a_merged_branch_blocker_resolves_the_block(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups()) is False
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge dep", "dep")
        assert blocker_resolved(repo, record, _lookups()) is True

    def test_a_deleted_branch_blocker_resolves_the_block(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        record = read_block_records(repo)["work"]
        _git(repo, "branch", "-D", "dep")
        assert blocker_resolved(repo, record, _lookups()) is True


class TestUnblock:
    def test_unblocking_removes_the_record(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        unblock_branch(repo, "work")
        assert read_block_records(repo) == {}

    def test_unblocking_an_unblocked_branch_refuses(self, repo: Path) -> None:
        with pytest.raises(BranchBlockError, match="not blocked"):
            unblock_branch(repo, "work")


_DAY = 86400


def _park(repo: Path, name: str = "work") -> None:
    park_branch(repo, name, reason="waiting", remote="origin", commit=False, push=False)


def _backdate(repo: Path, name: str, days: int) -> None:
    history = park_history_for(repo, name)
    assert history is not None
    key = f"hooksdaemon.park-{history.first_tip}.firstat"
    _git(repo, "config", key, str(history.first_parked_at - days * _DAY))


class TestExpiredParkCannotBlock:
    def test_an_expired_park_cannot_be_blocked(self, repo: Path) -> None:
        _park(repo)
        _backdate(repo, "work", 30)
        with pytest.raises(BranchBlockError, match="park clock has run out") as raised:
            block_branch(repo, "work", "dep", lookups=_lookups(), max_age_days=14)
        assert "branch-reject request" in str(raised.value)
        assert read_block_records(repo) == {}

    def test_a_park_inside_its_total_can_be_blocked(self, repo: Path) -> None:
        _park(repo)
        block_branch(repo, "work", "dep", lookups=_lookups(), max_age_days=14)
        assert "work" in read_block_records(repo)


class TestBlockOnAParkedBranchPausesTheClock:
    def test_blocking_freezes_and_lifting_resumes_the_park_clock(self, repo: Path) -> None:
        _park(repo)
        _backdate(repo, "work", 10)
        now = int(time.time())
        block_branch(repo, "work", "dep", lookups=_lookups(), now=now - 6 * _DAY)
        frozen = read_park_record(repo, "work")
        assert frozen is not None and frozen.blocked_at == now - 6 * _DAY
        end_blocked(repo, "work", now=now)
        resumed = read_park_record(repo, "work")
        assert resumed is not None
        assert (resumed.blocked_at, resumed.paused_seconds) == (None, 6 * _DAY)

    def test_a_resolved_block_ends_and_resumes_the_clock_when_announced(self, repo: Path) -> None:
        _park(repo)
        now = int(time.time())
        block_branch(repo, "work", "dep", lookups=_lookups(), now=now - 4 * _DAY)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge dep", "dep")
        lines = announce_ended_blocks(repo, _lookups(), now=now)
        assert lines == ["Block ended: work (branch:dep)"]
        assert read_block_records(repo) == {}
        history = park_history_for(repo, "work")
        assert history is not None and history.paused_seconds == 4 * _DAY

    def test_an_unresolved_block_is_left_alone(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        assert announce_ended_blocks(repo, _lookups()) == []
        assert "work" in read_block_records(repo)

    def test_a_branch_block_is_not_ended_while_the_default_is_unknown(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge dep", "dep")
        assert announce_ended_blocks(repo, _lookups(default=None)) == []


class TestBlockerBecomesNonOpenWork:
    def test_a_blocker_parked_after_the_block_counts_as_resolved(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups()) is False
        _park(repo, "dep")
        assert blocker_resolved(repo, record, _lookups()) is True

    def test_a_blocker_blocked_after_the_block_counts_as_resolved(self, repo: Path) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        record = read_block_records(repo)["work"]
        block_branch(repo, "dep", "plan:9", lookups=_lookups(plans={9: "In Progress"}))
        assert blocker_resolved(repo, record, _lookups(plans={9: "In Progress"})) is True


class TestResolutionEdges:
    @pytest.mark.parametrize("status", ["Incomplete", "Undone", "In Progress"])
    def test_a_non_terminal_status_is_not_terminal(self, repo: Path, status: str) -> None:
        block_branch(repo, "work", "plan:7", lookups=_lookups(plans={7: "In Progress"}))
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups(plans={7: status})) is False

    @pytest.mark.parametrize("status", ["Complete", "Cancelled", "Superseded by 12", "Done"])
    def test_a_terminal_status_is_terminal(self, repo: Path, status: str) -> None:
        block_branch(repo, "work", "plan:7", lookups=_lookups(plans={7: "In Progress"}))
        record = read_block_records(repo)["work"]
        assert blocker_resolved(repo, record, _lookups(plans={7: status})) is True

    def test_with_no_default_ref_a_branch_blocker_is_never_judged_against_head(
        self, repo: Path
    ) -> None:
        block_branch(repo, "work", "dep", lookups=_lookups())
        record = read_block_records(repo)["work"]
        _git(repo, "checkout", "-q", "dep")
        assert blocker_resolved(repo, record, _lookups(default=None)) is True

    def test_an_unreadable_plan_tree_counts_as_resolved(self, repo: Path) -> None:
        block_branch(repo, "work", "plan:7", lookups=_lookups(plans={7: "In Progress"}))
        record = read_block_records(repo)["work"]

        def unreadable(_number: int) -> str | None:
            raise BranchBlockError("the plan tree could not be read")

        lookups = Lookups(gh=_Gh(), plan_status=unreadable, default_ref="main")
        assert blocker_resolved(repo, record, lookups) is True


class TestGhCache:
    def test_the_same_lookup_is_asked_once_inside_the_ttl(self) -> None:
        gh = _Gh({"5": "open"})
        cached = default_lookups_gh_cache(gh, "ttl-test")
        assert [cached(["api", "repos/x/y/issues/5"]) for _ in range(3)] == ["open\n"] * 3
        assert len(gh.calls) == 1

    def test_expired_entries_are_evicted_on_access(self) -> None:
        stale = ("old-scope", "api", "x")
        branch_block._GH_CACHE[stale] = (time.monotonic() - 2 * branch_block.GH_CACHE_SECONDS, "x")
        cached = default_lookups_gh_cache(_Gh({"5": "open"}), "evict-test")
        cached(["api", "repos/x/y/issues/5"])
        assert stale not in branch_block._GH_CACHE

    def test_the_cache_is_bounded(self) -> None:
        gh = _Gh({str(n): "open" for n in range(branch_block.GH_CACHE_MAX_ENTRIES + 20)})
        cached = default_lookups_gh_cache(gh, "bound-test")
        for n in range(branch_block.GH_CACHE_MAX_ENTRIES + 20):
            cached(["api", f"repos/x/y/issues/{n}"])
        assert len(branch_block._GH_CACHE) <= branch_block.GH_CACHE_MAX_ENTRIES

    def test_concurrent_callers_never_corrupt_the_cache(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        # The daemon serves requests from a thread pool sharing one module-level cache.
        monkeypatch.setattr(branch_block, "GH_CACHE_SECONDS", 0.0005)
        monkeypatch.setattr(branch_block, "GH_CACHE_MAX_ENTRIES", 8)
        errors: list[BaseException] = []
        barrier = threading.Barrier(8)

        def inner(args: Sequence[str]) -> str:
            return "open"

        def worker(seed: int) -> None:
            cached = default_lookups_gh_cache(inner, "race-test")
            barrier.wait()
            try:
                for n in range(1500):
                    cached(["api", f"repos/x/y/issues/{seed * 10000 + n}"])
                    cached(["api", f"repos/x/y/issues/{n % 20}"])
            except BaseException as exc:  # collected so the main thread can assert
                errors.append(exc)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert errors == []

    def test_a_failure_is_not_cached(self) -> None:
        gh = _Gh(broken=True)
        cached = default_lookups_gh_cache(gh, "failure-test")
        for _ in range(2):
            with pytest.raises(GhError):
                cached(["api", "repos/x/y/issues/5"])
        assert len(gh.calls) == 2
