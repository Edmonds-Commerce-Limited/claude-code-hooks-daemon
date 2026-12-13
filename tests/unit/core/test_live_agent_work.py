"""A cleanup never removes a branch or worktree a live agent is working in (Plan 00665, B10).

Two layers. The verdict (:func:`agent_liveness`) is tested over injected sources, so no
real process is needed. Then every removal path is driven in one table, each with a live
case (kept, the reason shown) and a not-live merged case (still removed, so the fix does
not freeze cleanup).
"""

from __future__ import annotations

import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.agent_ownership import RunningHolds
from claude_code_hooks_daemon.core.branch_cleanup import clean_sweep, cleanup_after_merge
from claude_code_hooks_daemon.core.branch_handover import (
    WORKTREE_GRACE_SECONDS,
    handed_over,
    remove_handed_over,
)
from claude_code_hooks_daemon.core.branch_hygiene_runner import sweep_handed_over
from claude_code_hooks_daemon.core.live_agent_work import (
    LIVE_REASON,
    LiveCheck,
    LivenessSources,
    agent_liveness,
    default_sources,
)
from tests.support.git_fixtures import age_branch_reflog

#: A clock past every worktree's grace period.
LATER = 4_000_000_000.0 + 2 * WORKTREE_GRACE_SECONDS
_CONFIG = BranchesConfig(default="main")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _sources(
    *,
    cwds: Mapping[int, Path] | None = None,
    holds: RunningHolds | None = None,
    locked: frozenset[Path] | None = frozenset(),
    unstarted: bool = False,
) -> LivenessSources:
    return LivenessSources(
        process_cwds=lambda: {99: Path("/elsewhere")} if cwds is None else cwds,
        holds=lambda: holds or RunningHolds(frozenset(), frozenset()),
        locked=lambda: locked,
        unstarted=lambda _name: unstarted,
    )


class TestVerdict:
    def test_nothing_alive_is_not_live(self, tmp_path: Path) -> None:
        assert agent_liveness(_sources())("feat", tmp_path / "wt") is None

    def test_a_process_inside_the_worktree_is_live(self, tmp_path: Path) -> None:
        tree = tmp_path / "wt"
        tree.mkdir()
        why = agent_liveness(_sources(cwds={4242: tree / "src"}))("feat", tree)
        assert why is not None
        assert LIVE_REASON in why
        assert "4242" in why

    def test_an_unreadable_process_table_keeps_a_worktree(self, tmp_path: Path) -> None:
        why = agent_liveness(_sources(cwds={}))("feat", tmp_path / "wt")
        assert why is not None
        assert "cannot be determined" in why

    def test_an_unreadable_process_table_does_not_hold_a_bare_branch(self) -> None:
        assert agent_liveness(_sources(cwds={}))("feat", None) is None

    def test_a_running_queue_record_by_branch_is_live(self, tmp_path: Path) -> None:
        holds = RunningHolds(frozenset({"feat"}), frozenset())
        why = agent_liveness(_sources(holds=holds))("feat", None)
        assert why is not None
        assert LIVE_REASON in why
        assert "work-queue" in why

    def test_a_running_queue_record_by_worktree_is_live(self, tmp_path: Path) -> None:
        tree = tmp_path / "wt"
        tree.mkdir()
        holds = RunningHolds(frozenset(), frozenset({str(tree.resolve())}))
        why = agent_liveness(_sources(holds=holds))("feat", tree)
        assert why is not None
        assert "work-queue" in why

    def test_a_locked_worktree_is_live(self, tmp_path: Path) -> None:
        tree = tmp_path / "wt"
        tree.mkdir()
        why = agent_liveness(_sources(locked=frozenset({tree.resolve()})))("feat", tree)
        assert why is not None
        assert "locked" in why

    def test_an_unreadable_worktree_list_keeps_a_worktree(self, tmp_path: Path) -> None:
        why = agent_liveness(_sources(locked=None))("feat", tmp_path / "wt")
        assert why is not None
        assert "cannot be determined" in why

    def test_a_harness_directory_worktree_is_live(self, tmp_path: Path) -> None:
        tree = tmp_path / ".claude" / "worktrees" / "agent-ab12"
        tree.mkdir(parents=True)
        why = agent_liveness(_sources())("agent-ab12", tree)
        assert why is not None
        assert LIVE_REASON in why

    def test_a_branch_just_created_is_live(self) -> None:
        why = agent_liveness(_sources(unstarted=True))("feat", None)
        assert why is not None
        assert LIVE_REASON in why
        assert "no commit of its own" in why


class TestDefaultSources:
    @pytest.fixture
    def repo(self, tmp_path: Path) -> Path:
        root = tmp_path / "repo"
        root.mkdir()
        _git(root, "init", "-q", "-b", "main")
        _git(root, "config", "user.email", "t@example.com")
        _git(root, "config", "user.name", "t")
        _git(root, "config", "commit.gpgsign", "false")
        _git(root, "commit", "-q", "--allow-empty", "-m", "root")
        return root

    def test_a_just_created_branch_is_unstarted_until_it_ages(self, repo: Path) -> None:
        _git(repo, "branch", "fresh")
        sources = default_sources(repo, _CONFIG, untracked=repo / "untracked")
        assert sources.unstarted("fresh") is True
        age_branch_reflog(repo, "fresh")
        assert sources.unstarted("fresh") is False

    def test_a_locked_worktree_is_listed(self, repo: Path, tmp_path: Path) -> None:
        tree = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", "-b", "feat", str(tree), "main")
        _git(repo, "worktree", "lock", str(tree))
        sources = default_sources(repo, _CONFIG, untracked=repo / "untracked")
        assert sources.locked() == frozenset({tree.resolve()})

    def test_no_lock_is_an_empty_set(self, repo: Path, tmp_path: Path) -> None:
        tree = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", "-b", "feat", str(tree), "main")
        sources = default_sources(repo, _CONFIG, untracked=repo / "untracked")
        assert sources.locked() == frozenset()

    def test_an_unreadable_listing_is_none(self, tmp_path: Path) -> None:
        sources = default_sources(tmp_path / "not-a-repo", _CONFIG, untracked=tmp_path / "u")
        assert sources.locked() is None

    def test_no_queue_means_no_holds(self, repo: Path) -> None:
        sources = default_sources(repo, _CONFIG, untracked=repo / "untracked")
        assert sources.holds() == RunningHolds(frozenset(), frozenset())


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    _git(root, "checkout", "-q", "-b", "main")
    (root / ".gitignore").write_text("untracked/\n", encoding="utf-8")
    _git(root, "add", ".gitignore")
    _git(root, "commit", "-q", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _merged_branch(repo: Path, name: str = "feat") -> None:
    """A branch with a commit of its own, pushed, and merged into main (handed over)."""
    _git(repo, "switch", "-q", "-c", name)
    _git(repo, "commit", "-q", "--allow-empty", "-m", name)
    _git(repo, "push", "-q", "origin", f"{name}:{name}")
    _git(repo, "switch", "-q", "main")
    _git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    _git(repo, "push", "-q", "origin", "main")
    age_branch_reflog(repo, name)


def _worktree(repo: Path, tmp_path: Path, name: str = "feat") -> Path:
    where = tmp_path / f"wt-{name}"
    _git(repo, "worktree", "add", "-q", str(where), name)
    return where


def _branches(repo: Path) -> set[str]:
    return set(_git(repo, "for-each-ref", "--format=%(refname:short)", "refs/heads").split())


@dataclass(frozen=True)
class Outcome:
    """What a path did: whether ``feat`` is gone, and every line it kept ``feat`` with."""

    removed: bool
    kept: tuple[str, ...]


Run = Callable[[Path, Path, LiveCheck, bool], Outcome]


def _run_remove_handed_over(
    repo: Path, tmp_path: Path, live_check: LiveCheck, with_worktree: bool
) -> Outcome:
    where = _worktree(repo, tmp_path) if with_worktree else None
    found = handed_over(repo, _CONFIG, "main")
    removal = remove_handed_over(repo, _CONFIG, "main", found, now=LATER, live_check=live_check)
    gone = "feat" not in _branches(repo) and (where is None or not where.exists())
    return Outcome(gone, removal.kept)


def _run_sweep_handed_over(
    repo: Path, tmp_path: Path, live_check: LiveCheck, with_worktree: bool
) -> Outcome:
    removal = sweep_handed_over(repo, _CONFIG, lambda _repo: frozenset(), live_check=live_check)
    return Outcome("feat" not in _branches(repo), removal.kept)


def _run_cleanup_after_merge(
    repo: Path, tmp_path: Path, live_check: LiveCheck, with_worktree: bool
) -> Outcome:
    report = cleanup_after_merge(
        repo,
        ["feat"],
        config=_CONFIG,
        target="main",
        mode="act",
        default="main",
        live_check=live_check,
    )
    return Outcome("feat" not in _branches(repo), report.skipped)


def _run_clean_sweep(
    repo: Path, tmp_path: Path, live_check: LiveCheck, with_worktree: bool
) -> Outcome:
    where = _worktree(repo, tmp_path) if with_worktree else None
    report = clean_sweep(
        repo, _CONFIG, dry_run=False, untracked=repo / "untracked", live_check=live_check
    )
    gone = "feat" not in _branches(repo) and (where is None or not where.exists())
    return Outcome(gone, report.skipped)


#: (id, path, can it be given a worktree)
_PATHS = [
    pytest.param(_run_remove_handed_over, True, id="remove_handed_over"),
    pytest.param(_run_sweep_handed_over, False, id="sweep_handed_over"),
    pytest.param(_run_cleanup_after_merge, False, id="cleanup_after_merge"),
    pytest.param(_run_clean_sweep, True, id="clean_sweep"),
]


def _live(_name: str, _tree: Path | None) -> str | None:
    return f"{LIVE_REASON}: a process has its working directory inside it"


def _not_live(_name: str, _tree: Path | None) -> str | None:
    return None


class TestEveryRemovalPath:
    @pytest.mark.parametrize(("run", "can_have_worktree"), _PATHS)
    def test_a_live_agents_branch_is_kept_with_the_reason(
        self, repo: Path, tmp_path: Path, run: Run, can_have_worktree: bool
    ) -> None:
        _merged_branch(repo)
        outcome = run(repo, tmp_path, _live, False)
        assert "feat" in _branches(repo)
        assert not outcome.removed
        assert any("feat" in line and LIVE_REASON in line for line in outcome.kept)

    @pytest.mark.parametrize(("run", "can_have_worktree"), _PATHS)
    def test_a_live_agents_worktree_is_kept_with_the_reason(
        self, repo: Path, tmp_path: Path, run: Run, can_have_worktree: bool
    ) -> None:
        if not can_have_worktree:
            pytest.skip("this path only advises on a branch a worktree holds")
        _merged_branch(repo)
        where = _worktree(repo, tmp_path)
        outcome = run(repo, tmp_path, _live, False)
        assert where.is_dir()
        assert "feat" in _branches(repo)
        assert any("feat" in line and LIVE_REASON in line for line in outcome.kept)

    @pytest.mark.parametrize(("run", "can_have_worktree"), _PATHS)
    def test_a_merged_branch_nobody_works_in_is_still_removed(
        self, repo: Path, tmp_path: Path, run: Run, can_have_worktree: bool
    ) -> None:
        _merged_branch(repo)
        outcome = run(repo, tmp_path, _not_live, False)
        assert outcome.removed
        assert "feat" not in _branches(repo)

    @pytest.mark.parametrize(("run", "can_have_worktree"), _PATHS)
    def test_a_merged_worktree_nobody_works_in_is_still_removed(
        self, repo: Path, tmp_path: Path, run: Run, can_have_worktree: bool
    ) -> None:
        if not can_have_worktree:
            pytest.skip("this path only advises on a branch a worktree holds")
        _merged_branch(repo)
        where = _worktree(repo, tmp_path)
        outcome = run(repo, tmp_path, _not_live, False)
        assert outcome.removed
        assert not where.exists()
