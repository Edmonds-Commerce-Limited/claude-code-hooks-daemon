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
from claude_code_hooks_daemon.daemon.install_layout import get_untracked_dir
from claude_code_hooks_daemon.utils.work_queue import WORK_QUEUE_FILENAME, add_record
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
    queue_readable: bool = True,
    locked: frozenset[Path] | None = frozenset(),
    unstarted: bool = False,
) -> LivenessSources:
    return LivenessSources(
        process_cwds=lambda: {99: Path("/elsewhere")} if cwds is None else cwds,
        holds=lambda: (holds or RunningHolds(frozenset(), frozenset())) if queue_readable else None,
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

    def test_an_unreadable_work_queue_keeps_a_branch_and_a_worktree(self, tmp_path: Path) -> None:
        check = agent_liveness(_sources(queue_readable=False))
        for worktree in (None, tmp_path / "wt"):
            why = check("feat", worktree)
            assert why is not None
            assert "cannot be determined" in why
            assert "work queue" in why

    def test_a_harness_directory_worktree_is_not_live_for_being_there(self, tmp_path: Path) -> None:
        """A finished agent's merged worktree there is the hand-over's to remove."""
        tree = tmp_path / ".claude" / "worktrees" / "agent-ab12"
        tree.mkdir(parents=True)
        assert agent_liveness(_sources())("agent-ab12", tree) is None

    def test_a_sweep_may_still_treat_the_harness_directory_as_an_owner(
        self, tmp_path: Path
    ) -> None:
        tree = tmp_path / ".claude" / "worktrees" / "agent-ab12"
        tree.mkdir(parents=True)
        why = agent_liveness(_sources(), harness_directory=True)("agent-ab12", tree)
        assert why is not None
        assert "Claude Code owns" in why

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

    def test_a_branch_behind_the_default_is_not_unstarted(self, repo: Path) -> None:
        """#752: past the just-started floor, a branch the default moved past is merged.

        An hour old is well inside the 24h unstarted grace, so this proves the
        behind-the-default rule, not the grace, releases it.
        """
        _git(repo, "branch", "behind")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "default moves on")
        age_branch_reflog(repo, "behind", hours=1)
        sources = default_sources(repo, _CONFIG, untracked=repo / "untracked")
        assert sources.unstarted("behind") is False

    def test_a_branch_just_cut_then_passed_by_the_default_is_unstarted(self, repo: Path) -> None:
        """An agent that branched seconds ago keeps its branch while the default moves on."""
        _git(repo, "branch", "fresh")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "default moves on")
        sources = default_sources(repo, _CONFIG, untracked=repo / "untracked")
        assert sources.unstarted("fresh") is True

    def test_a_branch_at_the_default_tip_is_still_unstarted(self, repo: Path) -> None:
        """A regression pin: the at-tip case was unstarted before the #752 check too."""
        _git(repo, "branch", "fresh")
        sources = default_sources(repo, _CONFIG, untracked=repo / "untracked")
        assert sources.unstarted("fresh") is True

    def test_a_branch_at_an_integration_line_tip_the_default_holds_is_unstarted(
        self, repo: Path
    ) -> None:
        """Review of #788: the inventory counts integration-line tips as targets too."""
        _git(repo, "branch", "release/x")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "default moves on")
        _git(repo, "branch", "hotfix", "release/x")
        config = BranchesConfig(default="main", integration_lines=["release/*"])
        sources = default_sources(repo, config, untracked=repo / "untracked")
        assert sources.unstarted("hotfix") is True

    def test_a_missing_default_ref_keeps_the_reflog_judgement(self, repo: Path) -> None:
        """Never fail closed: no target to compare with leaves the old judgement."""
        _git(repo, "branch", "fresh")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "main moves on")
        config = BranchesConfig(default="trunk")
        sources = default_sources(repo, config, untracked=repo / "untracked")
        assert sources.unstarted("fresh") is True

    def test_a_branch_at_the_remote_tip_of_a_diverged_default_is_unstarted(
        self, repo: Path
    ) -> None:
        """Local and remote default disagree: sitting at either tip is not behind."""
        older = _git(repo, "rev-parse", "HEAD").strip()
        _git(repo, "update-ref", "refs/remotes/origin/main", older)
        _git(repo, "commit", "-q", "--allow-empty", "-m", "local main moves on")
        _git(repo, "branch", "fresh", older)
        sources = default_sources(repo, _CONFIG, untracked=repo / "untracked")
        assert sources.unstarted("fresh") is True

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

    def test_an_unreadable_queue_is_unknown_not_empty(self, repo: Path) -> None:
        untracked = repo / "untracked"
        untracked.mkdir()
        (untracked / WORK_QUEUE_FILENAME).write_text("not json", encoding="utf-8")
        assert default_sources(repo, _CONFIG, untracked=untracked).holds() is None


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


#: Drives one removal path; ``live_check`` None runs the path's DEFAULT check.
Run = Callable[[Path, LiveCheck | None], Outcome]


def _run_remove_handed_over(repo: Path, live_check: LiveCheck | None) -> Outcome:
    found = handed_over(repo, _CONFIG, "main")
    removal = remove_handed_over(repo, _CONFIG, "main", found, now=LATER, live_check=live_check)
    return Outcome("feat" not in _branches(repo), removal.kept)


def _run_sweep_handed_over(repo: Path, live_check: LiveCheck | None) -> Outcome:
    removal = sweep_handed_over(repo, _CONFIG, lambda _repo: frozenset(), live_check=live_check)
    return Outcome("feat" not in _branches(repo), removal.kept)


def _run_cleanup_after_merge(repo: Path, live_check: LiveCheck | None) -> Outcome:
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


def _run_clean_sweep(repo: Path, live_check: LiveCheck | None) -> Outcome:
    report = clean_sweep(
        repo, _CONFIG, dry_run=False, untracked=get_untracked_dir(repo), live_check=live_check
    )
    return Outcome("feat" not in _branches(repo), report.skipped)


#: Every removal path, and the two that remove a worktree with its branch.
_ALL_PATHS = [
    pytest.param(_run_remove_handed_over, id="remove_handed_over"),
    pytest.param(_run_sweep_handed_over, id="sweep_handed_over"),
    pytest.param(_run_cleanup_after_merge, id="cleanup_after_merge"),
    pytest.param(_run_clean_sweep, id="clean_sweep"),
]
_WORKTREE_PATHS = [_ALL_PATHS[0], _ALL_PATHS[3]]


def _live(_name: str, _tree: Path | None) -> str | None:
    return f"{LIVE_REASON}: a process has its working directory inside it"


def _not_live(_name: str, _tree: Path | None) -> str | None:
    return None


def _queue(repo: Path, *, branch: str) -> None:
    """A real ``running`` work-queue record naming ``branch``, where the DEFAULT check reads."""
    untracked = get_untracked_dir(repo)
    untracked.mkdir(parents=True, exist_ok=True)
    add_record(
        untracked / WORK_QUEUE_FILENAME,
        "agent-1",
        worktree="unrelated",
        branch=branch,
        brief="work",
        brief_file=None,
        last_sha="abc",
        now=1.0,
    )


def _broken_queue(repo: Path) -> None:
    untracked = get_untracked_dir(repo)
    untracked.mkdir(parents=True, exist_ok=True)
    (untracked / WORK_QUEUE_FILENAME).write_text("not json", encoding="utf-8")


def _kept_with_reason(outcome: Outcome) -> bool:
    return any("feat" in line and LIVE_REASON in line for line in outcome.kept)


class TestInjectedVerdict:
    """Each path honours the check it is given."""

    @pytest.mark.parametrize("run", _ALL_PATHS)
    def test_a_live_agents_branch_is_kept_with_the_reason(self, repo: Path, run: Run) -> None:
        _merged_branch(repo)
        outcome = run(repo, _live)
        assert "feat" in _branches(repo)
        assert _kept_with_reason(outcome)

    @pytest.mark.parametrize("run", _WORKTREE_PATHS)
    def test_a_live_agents_worktree_is_kept_with_the_reason(
        self, repo: Path, tmp_path: Path, run: Run
    ) -> None:
        _merged_branch(repo)
        where = _worktree(repo, tmp_path)
        outcome = run(repo, _live)
        assert where.is_dir()
        assert "feat" in _branches(repo)
        assert _kept_with_reason(outcome)

    @pytest.mark.parametrize("run", _ALL_PATHS)
    def test_a_merged_branch_nobody_works_in_is_still_removed(self, repo: Path, run: Run) -> None:
        _merged_branch(repo)
        run(repo, _not_live)
        assert "feat" not in _branches(repo)

    @pytest.mark.parametrize("run", _WORKTREE_PATHS)
    def test_a_merged_worktree_nobody_works_in_is_still_removed(
        self, repo: Path, tmp_path: Path, run: Run
    ) -> None:
        _merged_branch(repo)
        where = _worktree(repo, tmp_path)
        run(repo, _not_live)
        assert "feat" not in _branches(repo)
        assert not where.exists()


class TestDefaultVerdict:
    """With no check given, each path reads the real work queue and the real git lock."""

    @pytest.mark.parametrize("run", _ALL_PATHS)
    def test_a_running_queue_record_keeps_the_branch(self, repo: Path, run: Run) -> None:
        _merged_branch(repo)
        _queue(repo, branch="feat")
        outcome = run(repo, None)
        assert "feat" in _branches(repo)
        assert _kept_with_reason(outcome)

    @pytest.mark.parametrize("run", _ALL_PATHS)
    def test_an_unreadable_queue_keeps_the_branch(self, repo: Path, run: Run) -> None:
        _merged_branch(repo)
        _broken_queue(repo)
        outcome = run(repo, None)
        assert "feat" in _branches(repo)
        assert any("feat" in line and "cannot be determined" in line for line in outcome.kept)

    @pytest.mark.parametrize("run", _WORKTREE_PATHS)
    def test_a_locked_worktree_is_kept(self, repo: Path, tmp_path: Path, run: Run) -> None:
        _merged_branch(repo)
        where = _worktree(repo, tmp_path)
        _git(repo, "worktree", "lock", str(where))
        outcome = run(repo, None)
        assert where.is_dir()
        assert "feat" in _branches(repo)
        assert _kept_with_reason(outcome)

    @pytest.mark.parametrize("run", _ALL_PATHS)
    def test_a_merged_branch_nobody_works_in_is_still_removed(self, repo: Path, run: Run) -> None:
        _merged_branch(repo)
        run(repo, None)
        assert "feat" not in _branches(repo)

    def test_a_finished_agents_worktree_under_the_harness_directory_is_removed(
        self, repo: Path
    ) -> None:
        """Living in ``.claude/worktrees/`` is not liveness: its hand-over is removed."""
        _merged_branch(repo)
        where = repo / ".claude" / "worktrees" / "agent-done"
        where.parent.mkdir(parents=True)
        _git(repo, "worktree", "add", "-q", str(where), "feat")
        outcome = _run_remove_handed_over(repo, None)
        assert "feat" not in _branches(repo)
        assert not where.exists()
        assert not _kept_with_reason(outcome)
