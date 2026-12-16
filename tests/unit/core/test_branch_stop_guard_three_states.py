"""A3: a stopping agent's branch ends merged and removed, handed to a pull request, or filed (Plan 00665)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_open_pr_record import (
    OPEN_PR_RECORD_MAX_AGE_SECONDS,
    HandedPr,
    record_open_prs,
)
from claude_code_hooks_daemon.core.branch_records import CREATOR_KEY, ROUTE_KEY, TOUCHED_KEY
from claude_code_hooks_daemon.core.branch_stop_gate import StopDecision, decide_stop
from claude_code_hooks_daemon.core.branch_stop_guard import (
    FilingOutcome,
    StopCheck,
    StopFinding,
    StopJudgement,
    judge_stop,
)
from claude_code_hooks_daemon.core.branch_sweep import remote_agent_orphans

SESSION = "sess-1"
AGENT = "agent-1"
STALE = "0" * 40


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    remote = tmp_path / "remote.git"
    _git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    root = tmp_path / "repo"
    _git(tmp_path, "clone", "-q", str(remote), str(root))
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    (root / ".git" / "info" / "exclude").write_text("untracked/\n")
    _git(root, "checkout", "-q", "-b", "main")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "push", "-q", "-u", "origin", "main")
    _git(root, "remote", "set-head", "origin", "main")
    return root


def _work(repo: Path, name: str = "work") -> None:
    _git(repo, "switch", "-q", "-c", name)
    (repo / f"{name}.txt").write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", f"work {name}")
    _git(repo, "switch", "-q", "main")
    _git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", f"{SESSION}:{AGENT}")
    _git(repo, "config", f"branch.{name}.{CREATOR_KEY}", f"{SESSION}:{AGENT}")
    _git(repo, "config", f"branch.{name}.{ROUTE_KEY}", "switch")


class _Filer:
    def __init__(self, outcome: FilingOutcome) -> None:
        self.outcome = outcome
        self.asked: list[str] = []

    def __call__(self, name: str) -> FilingOutcome:
        self.asked.append(name)
        return self.outcome


def _judge(
    repo: Path,
    *,
    filer: _Filer | None = None,
    handed: dict[str, HandedPr] | None = None,
) -> StopJudgement:
    cfg = BranchesConfig()
    return judge_stop(
        repo,
        build_inventory(repo, cfg),
        cfg,
        session_id=SESSION,
        agent_id=AGENT,
        file_removal=filer,
        handed=handed,
    )


def _push(repo: Path, name: str = "work") -> None:
    _git(repo, "push", "-q", "-u", "origin", name)


def _later_commit(repo: Path, name: str = "work") -> None:
    _git(repo, "switch", "-q", name)
    (repo / "more.txt").write_text("y\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "later")
    _git(repo, "switch", "-q", "main")


def _pr(repo: Path, sha: str | None = None, name: str = "work") -> dict[str, HandedPr]:
    """The record for ``name``: its open pull request heads at ``sha`` (default: the local tip)."""
    return {name: HandedPr(12, "main", sha or _git(repo, "rev-parse", name).strip())}


def _blocking(judgement: StopJudgement) -> list[StopFinding]:
    return [f for f in judgement.findings if not f.advisory]


class TestTheThreeEndStates:
    def test_state_one_merged_and_removed_leaves_nothing(self, repo: Path) -> None:
        _work(repo)
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge work", "work")
        _git(repo, "push", "-q", "origin", "main")
        _git(repo, "branch", "-q", "-d", "work")
        assert _judge(repo).findings == ()

    def test_state_two_pushed_and_handed_to_an_open_pull_request_is_named_and_does_not_block(
        self, repo: Path
    ) -> None:
        _work(repo)
        _push(repo)
        filer = _Filer(FilingOutcome(True, "filed"))
        judgement = _judge(repo, filer=filer, handed=_pr(repo))
        (finding,) = judgement.findings
        assert finding.check == StopCheck.HANDED_TO_PR
        assert finding.advisory is True
        assert "#12" in finding.note
        assert "main" in finding.note
        assert _blocking(judgement) == []
        assert filer.asked == []

    def test_state_three_filed_for_the_removal_vote(self, repo: Path) -> None:
        _work(repo)
        judgement = _judge(repo, filer=_Filer(FilingOutcome(True, "vote 2 filed")))
        (finding,) = judgement.findings
        assert finding.check == StopCheck.FILED_FOR_REMOVAL
        assert _blocking(judgement) == []


class TestARecordThatDoesNotMatchTheTipChangesNothing:
    def test_no_record_keeps_the_push_finding(self, repo: Path) -> None:
        _work(repo)
        assert [f.check for f in _blocking(_judge(repo, handed={}))] == [StopCheck.UNPUSHED]

    def test_a_record_for_another_branch_keeps_the_push_finding(self, repo: Path) -> None:
        _work(repo)
        other = {"elsewhere": HandedPr(3, "main", STALE)}
        assert [f.check for f in _blocking(_judge(repo, handed=other))] == [StopCheck.UNPUSHED]

    def test_local_commits_ahead_of_the_pull_request_head_still_block(self, repo: Path) -> None:
        _work(repo)
        _push(repo)
        recorded = _pr(repo)
        _later_commit(repo)
        judgement = _judge(repo, handed=recorded)
        assert [f.check for f in _blocking(judgement)] == [StopCheck.UNPUSHED]
        assert StopCheck.HANDED_TO_PR not in {f.check for f in judgement.findings}

    def test_a_head_commit_that_is_not_the_local_tip_still_blocks(self, repo: Path) -> None:
        _work(repo)
        judgement = _judge(repo, handed=_pr(repo, STALE))
        assert [f.check for f in _blocking(judgement)] == [StopCheck.UNPUSHED]

    def test_a_dirty_tree_still_blocks_a_handed_branch(self, repo: Path, tmp_path: Path) -> None:
        _work(repo)
        _push(repo)
        tree = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(tree), "work")
        (tree / "new.txt").write_text("dirt")
        checks = {f.check for f in _blocking(_judge(repo, handed=_pr(repo)))}
        assert StopCheck.DIRTY in checks


class TestTheGateReadsTheRecordFromAFile:
    def _decide(self, repo: Path, untracked: Path, now: float) -> StopDecision:
        return decide_stop(
            repo,
            BranchesConfig(),
            untracked,
            session_id=SESSION,
            agent_id=AGENT,
            handoff=False,
            now=now,
        )

    @staticmethod
    def _assert_not_handed(decision: StopDecision) -> None:
        """Without a usable record the branch is not reported as handed over."""
        assert not any("handed over" in line for line in decision.context)

    def test_a_fresh_record_hands_the_branch_over_and_names_the_pull_request(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _work(repo)
        _push(repo)
        untracked = tmp_path / "untracked"
        record_open_prs(untracked, _pr(repo), now=1000.0)
        decision = self._decide(repo, untracked, 1010.0)
        assert decision.reason is None
        assert any("handed over: work" in line and "#12" in line for line in decision.context)

    def test_a_stale_record_leaves_the_stop_blocked(self, repo: Path, tmp_path: Path) -> None:
        _work(repo)
        _push(repo)
        untracked = tmp_path / "untracked"
        record_open_prs(untracked, _pr(repo), now=1000.0)
        late = 1000.0 + OPEN_PR_RECORD_MAX_AGE_SECONDS + 1
        self._assert_not_handed(self._decide(repo, untracked, late))

    def test_no_record_leaves_the_stop_blocked(self, repo: Path, tmp_path: Path) -> None:
        _work(repo)
        decision = self._decide(repo, tmp_path / "untracked", 1000.0)
        self._assert_not_handed(decision)
        assert any(StopCheck.FILED_FOR_REMOVAL.value in line for line in decision.context)


class TestNoFourthOutcome:
    """An agent branch in none of the three states always produces a stop finding.

    Each scenario runs without a record and with one that names the branch's pull request.
    """

    @pytest.mark.parametrize("with_record", [False, True])
    def test_local_commits_no_remote_holds(self, repo: Path, with_record: bool) -> None:
        _work(repo)
        handed = _pr(repo, STALE) if with_record else None
        assert [f.check for f in _blocking(_judge(repo, handed=handed))] == [StopCheck.UNPUSHED]

    @pytest.mark.parametrize("with_record", [False, True])
    def test_a_pushed_branch_with_a_later_local_commit(self, repo: Path, with_record: bool) -> None:
        _work(repo)
        _push(repo)
        recorded = _pr(repo)
        _later_commit(repo)
        handed = recorded if with_record else None
        assert [f.check for f in _blocking(_judge(repo, handed=handed))] == [StopCheck.UNPUSHED]

    @pytest.mark.parametrize("with_record", [False, True])
    def test_merged_but_still_present_locally_and_on_the_remote(
        self, repo: Path, with_record: bool
    ) -> None:
        _work(repo)
        _push(repo)
        handed = _pr(repo) if with_record else None
        _git(repo, "merge", "-q", "--no-ff", "-m", "merge work", "work")
        _git(repo, "push", "-q", "origin", "main")
        (finding,) = _blocking(_judge(repo, handed=handed))
        assert finding.check == StopCheck.MERGED
        assert finding.on_remote is True

    def test_a_remote_only_agent_branch_is_named_by_the_sweep(self, repo: Path) -> None:
        """The stop judges local branches; a remote-only unmerged agent branch is the sweep's."""
        _work(repo, "agent-gone")
        _push(repo, "agent-gone")
        _git(repo, "config", "--unset", f"branch.agent-gone.{CREATOR_KEY}")
        _git(repo, "branch", "-q", "-D", "agent-gone")
        inventory = build_inventory(repo, BranchesConfig())
        assert [r.name for r in remote_agent_orphans(repo, inventory)] == ["agent-gone"]

    @pytest.mark.parametrize("with_record", [False, True])
    def test_a_refused_filing_leaves_a_finding(self, repo: Path, with_record: bool) -> None:
        _work(repo)
        handed = _pr(repo, STALE) if with_record else None
        judgement = _judge(repo, filer=_Filer(FilingOutcome(False, "refused")), handed=handed)
        assert [f.check for f in _blocking(judgement)] == [StopCheck.UNPUSHED]
