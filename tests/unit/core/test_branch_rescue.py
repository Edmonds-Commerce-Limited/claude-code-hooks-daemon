"""A creation that only puts existing work under a ref passes every full pool (#821).

The proof is the daemon's own reading of git, never a branch name or an agent's claim:
no ref holds the commit (A), a worktree's detached HEAD or HEAD reflog (or a pruned
worktree's record) is the only thing that does (B), and its patch is not already on the
default branch or a declared integration line (C). A narrower second case is tracked or
staged work in a detached linked worktree, created at that worktree's HEAD.
"""

from __future__ import annotations

import os
import subprocess
import time
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.config.models import (
    BranchesConfig,
    BranchMergedConfig,
    BranchParkedConfig,
    BranchRescueConfig,
    BranchWipConfig,
)
from claude_code_hooks_daemon.constants.rule_ids import RuleID
from claude_code_hooks_daemon.core import branch_rescue, branch_rescue_record
from claude_code_hooks_daemon.core.branch_creation import (
    CreationReport,
    creation_report,
    read_pools,
)
from claude_code_hooks_daemon.core.branch_inventory import Pool
from claude_code_hooks_daemon.core.branch_park import ParkRecord, write_park_record
from claude_code_hooks_daemon.core.branch_rescue import (
    RescueCheck,
    RescueKind,
    RescueProof,
    RescueRefusal,
    rescue_count_line,
    rescue_proof,
    standing_rescues,
)
from claude_code_hooks_daemon.core.branch_rescue_record import record_rescue
from claude_code_hooks_daemon.utils.git_branch_creation import Creation, created_branches
from claude_code_hooks_daemon.utils.git_commit_parsing import git_invocations
from claude_code_hooks_daemon.utils.git_repo import GIT_TIMED_OUT, run_git
from tests.support.git_fixtures import git_setup_timeout

#: The labels snapshot the inventory writes at SessionStart: the old open branches are at the
#: dormancy block stage, which is where the dormant rule reads them from.
_LABELS = {name: {"stage": "block"} for name in ("open-1", "open-2")}


def git(cwd: Path, *args: str, date_days_ago: int = 0) -> str:
    env = dict(os.environ)
    if date_days_ago:
        stamp = f"{int(time.time()) - date_days_ago * 86400} +0000"
        env["GIT_COMMITTER_DATE"] = stamp
        env["GIT_AUTHOR_DATE"] = stamp
    done = subprocess.run(
        ["git", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
        text=True,
        env=env,
        timeout=git_setup_timeout(),
    )
    return done.stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    git(root, "config", "user.email", "t@example.com")
    git(root, "config", "user.name", "t")
    git(root, "config", "commit.gpgsign", "false")
    (root / "f.txt").write_text("base\n")
    git(root, "add", "f.txt")
    git(root, "commit", "-q", "-m", "base")
    return root


def _branch_with_work(repo: Path, name: str, *, days_old: int = 0) -> None:
    git(repo, "switch", "-q", "-c", name, "main")
    (repo / f"{name}.txt").write_text(f"{name}\n")
    git(repo, "add", f"{name}.txt")
    git(repo, "commit", "-q", "-m", name, date_days_ago=days_old)
    git(repo, "switch", "-q", "main")


def _fill_every_pool(repo: Path) -> BranchesConfig:
    """Open pool over its cap with dormant work, parked and merged pools over theirs."""
    config = BranchesConfig(
        default="main",
        wip=BranchWipConfig(cap=1, creation_grace=0),
        parked=BranchParkedConfig(cap=1),
        merged=BranchMergedConfig(cap=1),
    )
    for name in ("open-1", "open-2"):
        _branch_with_work(repo, name, days_old=400)
    for name in ("park-1", "park-2"):
        _branch_with_work(repo, name)
        tip = git(repo, "rev-parse", name)
        write_park_record(repo, name, ParkRecord(tip, "waiting", int(time.time()), "t"))
    for name in ("done-1", "done-2"):
        _branch_with_work(repo, name)
        git(repo, "merge", "-q", "--no-ff", "-m", f"merge {name}", name)
    return config


def _lost_commit(repo: Path, tmp_path: Path, name: str = "det") -> tuple[Path, str, str]:
    """A detached worktree that made a commit, then moved HEAD back: only its reflog holds it."""
    base = git(repo, "rev-parse", "main")
    tree = tmp_path / name
    git(repo, "worktree", "add", "-q", "--detach", str(tree), base)
    (tree / f"{name}.txt").write_text(f"{name}\n")
    git(tree, "add", f"{name}.txt")
    git(tree, "commit", "-q", "-m", f"work {name}")
    lost = git(tree, "rev-parse", "HEAD")
    git(tree, "checkout", "-q", "--detach", base)
    return tree, lost, base


def _staged_worktree(repo: Path, tmp_path: Path, name: str) -> Path:
    tree = tmp_path / name
    git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
    (tree / "f.txt").write_text(f"edited by {name}\n")
    git(tree, "add", "f.txt")
    return tree


def _creation(command: str) -> Creation:
    return created_branches(command)[0]


def _refusing(report: CreationReport) -> set[str]:
    return {str(section.rule_id) for section in report.sections if section.refuses}


class TestEveryRefusingPool:
    @pytest.mark.parametrize(
        "rule",
        [
            RuleID.BRANCH_WIP_CAP,
            RuleID.BRANCH_DORMANT,
            RuleID.BRANCH_PARKED_POOL,
            RuleID.BRANCH_MERGED_POOL,
        ],
    )
    def test_a_reflog_only_commit_passes_each_full_pool(
        self, repo: Path, tmp_path: Path, rule: str
    ) -> None:
        config = _fill_every_pool(repo)
        tree, lost, _ = _lost_commit(repo, tmp_path)
        before = creation_report(tree, config, "rescued", labels=_LABELS)
        assert rule in _refusing(before)
        proof = rescue_proof(tree, _creation(f"git branch rescued {lost}"), config)
        assert isinstance(proof, RescueProof), proof
        assert proof.kind is RescueKind.COMMIT
        assert proof.commit == lost
        after = creation_report(tree, config, "rescued", labels=_LABELS, rescue=proof)
        assert _refusing(after) == set()
        assert after.may_create
        assert any("rescue" in line.lower() for line in _lines(after))

    def test_the_commit_case_has_no_cap(self, repo: Path, tmp_path: Path) -> None:
        config = _fill_every_pool(repo).model_copy(
            update={"rescue": BranchRescueConfig(staged_cap=1)}
        )
        for index in range(3):
            tree, lost, _ = _lost_commit(repo, tmp_path, f"det{index}")
            proof = rescue_proof(tree, _creation(f"git branch r{index} {lost}"), config)
            assert isinstance(proof, RescueProof), proof
            git(tree, "branch", f"r{index}", lost)
            record_rescue(tree, f"r{index}", proof, config)

    def test_a_rescue_leaves_the_pool_counts_alone(self, repo: Path, tmp_path: Path) -> None:
        config = _fill_every_pool(repo)
        open_before = read_pools(repo, config).counts[Pool.OPEN]
        tree, lost, _ = _lost_commit(repo, tmp_path)
        proof = rescue_proof(tree, _creation(f"git branch rescued {lost}"), config)
        assert isinstance(proof, RescueProof)
        git(tree, "branch", "rescued", lost)
        record_rescue(tree, "rescued", proof, config)
        assert read_pools(repo, config).counts[Pool.OPEN] == open_before


def _lines(report: CreationReport) -> list[str]:
    return [line for section in report.sections for line in section.lines]


class TestNothingIsProvedByAClaim:
    def test_a_start_point_a_ref_holds_is_refused(self, repo: Path, tmp_path: Path) -> None:
        config = _fill_every_pool(repo)
        git(repo, "update-ref", "refs/remotes/origin/main", git(repo, "rev-parse", "main"))
        tree, _, _ = _lost_commit(repo, tmp_path)
        refusal = rescue_proof(tree, _creation("git branch rescued origin/main"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.HELD_BY_REF
        report = creation_report(tree, config, "rescued", rescue=refusal)
        assert not report.may_create
        assert any("origin/main" in line and "holds" in line for line in _lines(report))

    def test_a_branch_name_proves_nothing(self, repo: Path, tmp_path: Path) -> None:
        config = _fill_every_pool(repo)
        refusal = rescue_proof(repo, _creation("git switch -c rescue/everything main"), config)
        assert isinstance(refusal, RescueRefusal)
        assert not creation_report(repo, config, "rescue/everything", rescue=refusal).may_create

    def test_worktree_add_is_not_a_rescue_route(self, repo: Path, tmp_path: Path) -> None:
        config = _fill_every_pool(repo)
        tree, lost, _ = _lost_commit(repo, tmp_path)
        refusal = rescue_proof(
            tree, _creation(f"git worktree add -b rescued {tmp_path / 'wt'} {lost}"), config
        )
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.NOT_A_RESCUE_ROUTE

    def test_a_commit_tree_commit_no_reflog_holds_is_refused(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _fill_every_pool(repo)
        tree = git(repo, "rev-parse", "main^{tree}")
        loose = git(repo, "commit-tree", tree, "-p", "main", "-m", "loose")
        refusal = rescue_proof(repo, _creation(f"git branch rescued {loose}"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.NOT_IN_A_REFLOG

    def test_a_patch_already_on_the_default_branch_is_refused(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _fill_every_pool(repo)
        tree, lost, _ = _lost_commit(repo, tmp_path)
        git(repo, "commit", "-q", "--allow-empty", "-m", "unrelated work on main")
        git(repo, "cherry-pick", lost)
        assert git(repo, "rev-parse", "HEAD") != lost
        refusal = rescue_proof(tree, _creation(f"git branch rescued {lost}"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.PATCH_ON_A_LINE
        assert not creation_report(tree, config, "rescued", rescue=refusal).may_create

    def test_a_patch_already_on_a_declared_line_is_refused(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _fill_every_pool(repo).model_copy(update={"integration_lines": ["release/*"]})
        tree, lost, _ = _lost_commit(repo, tmp_path)
        git(repo, "switch", "-q", "-c", "release/1.0", "main")
        git(repo, "commit", "-q", "--allow-empty", "-m", "unrelated work on the line")
        git(repo, "cherry-pick", lost)
        assert git(repo, "rev-parse", "HEAD") != lost
        git(repo, "switch", "-q", "main")
        refusal = rescue_proof(tree, _creation(f"git branch rescued {lost}"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.PATCH_ON_A_LINE


class TestTheStagedCase:
    def test_staged_work_in_a_detached_linked_worktree_passes(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _fill_every_pool(repo)
        tree = _staged_worktree(repo, tmp_path, "staged")
        proof = rescue_proof(tree, _creation("git switch -c saved"), config)
        assert isinstance(proof, RescueProof), proof
        assert proof.kind is RescueKind.STAGED
        assert creation_report(tree, config, "saved", rescue=proof).may_create

    def test_the_same_change_in_the_main_worktree_is_refused(self, repo: Path) -> None:
        config = _fill_every_pool(repo)
        git(repo, "switch", "-q", "--detach", "main")
        (repo / "f.txt").write_text("edited\n")
        git(repo, "add", "f.txt")
        refusal = rescue_proof(repo, _creation("git switch -c saved"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.MAIN_WORKTREE

    def test_a_start_point_other_than_head_is_refused(self, repo: Path, tmp_path: Path) -> None:
        config = _fill_every_pool(repo)
        tree = _staged_worktree(repo, tmp_path, "staged")
        refusal = rescue_proof(tree, _creation("git switch -c saved open-1"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.START_NOT_HEAD

    def test_a_clean_detached_worktree_is_refused(self, repo: Path, tmp_path: Path) -> None:
        config = _fill_every_pool(repo)
        tree = tmp_path / "clean"
        git(repo, "worktree", "add", "-q", "--detach", str(tree), "main")
        refusal = rescue_proof(tree, _creation("git switch -c saved"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.HELD_BY_REF

    def test_the_cap_refuses_the_next_staged_rescue(self, repo: Path, tmp_path: Path) -> None:
        config = _fill_every_pool(repo).model_copy(
            update={"rescue": BranchRescueConfig(staged_cap=2)}
        )
        for index in range(2):
            tree = _staged_worktree(repo, tmp_path, f"staged{index}")
            proof = rescue_proof(tree, _creation(f"git switch -c saved{index}"), config)
            assert isinstance(proof, RescueProof), proof
            git(tree, "switch", "-q", "-c", f"saved{index}")
            record_rescue(tree, f"saved{index}", proof, config)
        tree = _staged_worktree(repo, tmp_path, "staged-last")
        refusal = rescue_proof(tree, _creation("git switch -c saved-last"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.CAP
        report = creation_report(tree, config, "saved-last", rescue=refusal)
        assert not report.may_create
        assert RuleID.BRANCH_RESCUE_CAP in _refusing(report)

    @pytest.mark.parametrize(
        ("module", "failing"),
        [
            (branch_rescue, "for-each-ref"),
            (branch_rescue_record, "config"),
        ],
    )
    def test_the_cap_refuses_when_the_standing_rescues_cannot_be_read(
        self,
        repo: Path,
        tmp_path: Path,
        monkeypatch: pytest.MonkeyPatch,
        module: Any,
        failing: str,
    ) -> None:
        """A cap that cannot count must not count zero: one stands, the next is refused."""
        config = _fill_every_pool(repo).model_copy(
            update={"rescue": BranchRescueConfig(staged_cap=1)}
        )
        first = _staged_worktree(repo, tmp_path, "staged-first")
        proof = rescue_proof(first, _creation("git switch -c saved-first"), config)
        assert isinstance(proof, RescueProof), proof
        git(first, "switch", "-q", "-c", "saved-first")
        record_rescue(first, "saved-first", proof, config)
        tree = _staged_worktree(repo, tmp_path, "staged-next")

        def unanswered(directory: Path, *argv: str, **kwargs: Any) -> Any:
            if argv and argv[0] == failing:
                return subprocess.CompletedProcess(["git", *argv], 128, "", "fatal: busy")
            return run_git(directory, *argv, **kwargs)

        monkeypatch.setattr(module, "run_git", unanswered)
        refusal = rescue_proof(tree, _creation("git switch -c saved-next"), config)
        assert isinstance(refusal, RescueRefusal), refusal
        assert refusal.check is RescueCheck.UNREADABLE
        assert not creation_report(tree, config, "saved-next", rescue=refusal).may_create


class TestTheAdviceNeverNamesALandedCommit:
    def test_a_head_moving_refusal_offers_no_commit_already_on_the_default_branch(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _fill_every_pool(repo)
        tree, lost, _ = _lost_commit(repo, tmp_path)
        git(repo, "commit", "-q", "--allow-empty", "-m", "unrelated work on main")
        git(repo, "cherry-pick", lost)
        command = "git checkout -q --detach main && git branch rescued HEAD"
        creation = _creation(command)
        earlier = [
            run for run in git_invocations(command) if run.position < creation.invocation.position
        ]
        refusal = rescue_proof(tree, creation, config, earlier=earlier)
        assert isinstance(refusal, RescueRefusal), refusal
        assert refusal.check is RescueCheck.HEAD_MOVES
        assert refusal.candidate is None


class TestARescueEnds:
    def _rescued(self, repo: Path, tmp_path: Path) -> tuple[BranchesConfig, Path, str]:
        config = _fill_every_pool(repo)
        tree, lost, _ = _lost_commit(repo, tmp_path)
        proof = rescue_proof(tree, _creation(f"git branch rescued {lost}"), config)
        assert isinstance(proof, RescueProof)
        git(tree, "branch", "rescued", lost)
        record_rescue(tree, "rescued", proof, config)
        return config, tree, lost

    def test_a_commit_on_the_rescued_branch_makes_it_open_work(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config, _, _ = self._rescued(repo, tmp_path)
        before = read_pools(repo, config).counts[Pool.OPEN]
        assert "rescued" in standing_rescues(repo, config)
        git(repo, "switch", "-q", "rescued")
        (repo / "more.txt").write_text("more\n")
        git(repo, "add", "more.txt")
        git(repo, "commit", "-q", "-m", "more work")
        git(repo, "switch", "-q", "main")
        assert "rescued" not in standing_rescues(repo, config)
        assert read_pools(repo, config).counts[Pool.OPEN] == before + 1

    def test_after_the_window_it_is_open_work_and_the_report_says_land_or_vote(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config, _, _ = self._rescued(repo, tmp_path)
        later = time.time() + 25 * 3600
        assert "rescued" not in standing_rescues(repo, config, now=later)
        report = creation_report(repo, config, "fresh", now=later)
        text = "\n".join(_lines(report))
        assert "rescued" in text
        assert "land or vote" in text

    def test_the_rescue_is_recorded_with_its_proof(self, repo: Path, tmp_path: Path) -> None:
        config, _tree, lost = self._rescued(repo, tmp_path)
        record = standing_rescues(repo, config)["rescued"]
        assert record.sha == lost
        assert record.kind is RescueKind.COMMIT
        assert lost[:12] in record.proof
        ledger = (repo / config.reject.ledger_path).read_text()
        assert "rescued" in ledger and lost in ledger

    def test_the_preflight_count_line(self, repo: Path, tmp_path: Path) -> None:
        config, _, _ = self._rescued(repo, tmp_path)
        line = rescue_count_line(repo, config)
        assert "1" in line and "rescue" in line.lower()


class _Run:
    """A git runner that times out on the patch-equivalence read and passes the rest."""

    def __call__(self, cwd: Path, *args: str, **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if "--cherry-pick" in args:
            return subprocess.CompletedProcess(list(args), GIT_TIMED_OUT, "", "timed out")
        return run_git(cwd, *args, **kwargs)


class TestAGitTimeout:
    def test_a_timeout_during_the_proof_leaves_the_normal_gates_in_force(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _fill_every_pool(repo)
        tree, lost, _ = _lost_commit(repo, tmp_path)
        refusal = rescue_proof(tree, _creation(f"git branch rescued {lost}"), config, run=_Run())
        assert isinstance(refusal, RescueRefusal)
        assert refusal.check is RescueCheck.UNREADABLE
        assert not creation_report(tree, config, "rescued", rescue=refusal).may_create


class TestTheRefusalNamesTheWayOut:
    def test_a_refusal_names_the_rescue_command_when_a_candidate_exists(
        self, repo: Path, tmp_path: Path
    ) -> None:
        config = _fill_every_pool(repo)
        tree, lost, _ = _lost_commit(repo, tmp_path)
        refusal = rescue_proof(tree, _creation("git switch -c feat"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.candidate == lost
        report = creation_report(tree, config, "feat", rescue=refusal)
        assert not report.may_create
        text = "\n".join(_lines(report))
        assert f"git branch <name> {lost[:12]}" in text
        assert "rescue" in text

    def test_a_refusal_with_no_candidate_adds_nothing(self, repo: Path) -> None:
        config = _fill_every_pool(repo)
        refusal = rescue_proof(repo, _creation("git switch -c feat"), config)
        assert isinstance(refusal, RescueRefusal)
        assert refusal.candidate is None
        plain = creation_report(repo, config, "feat")
        assert _lines(creation_report(repo, config, "feat", rescue=refusal)) == _lines(plain)
