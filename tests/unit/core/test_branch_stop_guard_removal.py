"""F1 and F2: a stopping sub-agent's own unmerged branch is filed for the removal vote (Plan 00665)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_inventory import build_inventory
from claude_code_hooks_daemon.core.branch_records import (
    AGENT_WORKTREE_ROUTE,
    CREATOR_KEY,
    ROUTE_KEY,
    TOUCHED_KEY,
    WORKTREE_CREATE_ROUTE,
)
from claude_code_hooks_daemon.core.branch_stop_guard import (
    FilingOutcome,
    StopCheck,
    StopJudgement,
    judge_stop,
)

SESSION = "sess-1"
AGENT = "agent-1"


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


def _work(repo: Path, name: str, *, creator: str | None, route: str = "switch") -> None:
    _git(repo, "switch", "-q", "-c", name)
    (repo / f"{name}.txt").write_text("x\n")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", f"work {name}")
    _git(repo, "switch", "-q", "main")
    _git(repo, "config", "--add", f"branch.{name}.{TOUCHED_KEY}", f"{SESSION}:{AGENT}")
    if creator is not None:
        _git(repo, "config", f"branch.{name}.{CREATOR_KEY}", creator)
        _git(repo, "config", f"branch.{name}.{ROUTE_KEY}", route)


class _Filer:
    def __init__(self, outcome: FilingOutcome) -> None:
        self.outcome = outcome
        self.asked: list[str] = []

    def __call__(self, name: str) -> FilingOutcome:
        self.asked.append(name)
        return self.outcome


def _judge(repo: Path, filer: _Filer | None, config: BranchesConfig | None = None) -> StopJudgement:
    cfg = config or BranchesConfig()
    return judge_stop(
        repo,
        build_inventory(repo, cfg),
        cfg,
        session_id=SESSION,
        agent_id=AGENT,
        file_removal=filer,
    )


def _checks(judgement: StopJudgement) -> set[tuple[str, StopCheck]]:
    return {(f.branch, f.check) for f in judgement.findings}


class TestFiledForRemoval:
    def test_own_unmerged_branch_is_filed_not_pushed(self, repo: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        filer = _Filer(FilingOutcome(True, "vote 2 filed"))
        judgement = _judge(repo, filer)
        assert filer.asked == ["work"]
        assert _checks(judgement) == {("work", StopCheck.FILED_FOR_REMOVAL)}
        (finding,) = judgement.findings
        assert finding.advisory is True
        assert "vote 2 filed" in finding.note
        assert not any("push" in command for command in finding.commands)

    def test_a_refused_filing_keeps_the_push_finding(self, repo: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        judgement = _judge(repo, _Filer(FilingOutcome(False, "refused")))
        assert _checks(judgement) == {("work", StopCheck.UNPUSHED)}

    def test_another_seats_branch_is_not_filed(self, repo: Path) -> None:
        _work(repo, "work", creator="other:a9")
        filer = _Filer(FilingOutcome(True, "filed"))
        assert ("work", StopCheck.UNPUSHED) in _checks(_judge(repo, filer))
        assert filer.asked == []

    def test_a_dirty_tree_is_committed_before_anything_is_filed(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        tree = tmp_path / "wt"
        _git(repo, "worktree", "add", "-q", str(tree), "work")
        (tree / "new.txt").write_text("dirt")
        filer = _Filer(FilingOutcome(True, "filed"))
        checks = _checks(_judge(repo, filer))
        assert ("work", StopCheck.DIRTY) in checks
        assert ("work", StopCheck.UNPUSHED) not in checks
        assert filer.asked == []

    def test_no_filer_means_the_old_push_finding(self, repo: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        assert _checks(_judge(repo, None)) == {("work", StopCheck.UNPUSHED)}

    def test_advise_mode_is_not_filed(self, repo: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        config = BranchesConfig.model_validate({"stop_guard": {"unpushed_subagent": "advise"}})
        filer = _Filer(FilingOutcome(True, "filed"))
        assert _checks(_judge(repo, filer, config)) == {("work", StopCheck.UNPUSHED)}
        assert filer.asked == []


class TestOnlyTheAgentsOwnWorkIsFiled:
    @pytest.mark.parametrize("creator", [f"{SESSION}:", f"{SESSION}:sibling"])
    def test_the_main_threads_and_a_siblings_branch_is_not_filed(
        self, repo: Path, creator: str
    ) -> None:
        _work(repo, "work", creator=creator)
        filer = _Filer(FilingOutcome(True, "filed"))
        assert ("work", StopCheck.UNPUSHED) in _checks(_judge(repo, filer))
        assert filer.asked == []

    def test_a_rebound_worktree_create_branch_is_not_filed(self, repo: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}", route=WORKTREE_CREATE_ROUTE)
        filer = _Filer(FilingOutcome(True, "filed"))
        assert ("work", StopCheck.UNPUSHED) in _checks(_judge(repo, filer))
        assert filer.asked == []

    def test_an_isolation_branch_the_agent_made_is_filed(self, repo: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}", route=AGENT_WORKTREE_ROUTE)
        filer = _Filer(FilingOutcome(True, "filed"))
        assert _checks(_judge(repo, filer)) == {("work", StopCheck.FILED_FOR_REMOVAL)}

    def test_a_branch_checked_out_in_the_main_worktree_is_not_filed(self, repo: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        _git(repo, "switch", "-q", "work")
        filer = _Filer(FilingOutcome(True, "filed"))
        _judge(repo, filer)
        assert filer.asked == []

    def test_a_branch_in_another_worktree_than_the_agents_is_not_filed(
        self, repo: Path, tmp_path: Path
    ) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        _git(repo, "worktree", "add", "-q", str(tmp_path / "other"), "work")
        filer = _Filer(FilingOutcome(True, "filed"))
        cfg = BranchesConfig()
        judge_stop(
            repo,
            build_inventory(repo, cfg),
            cfg,
            session_id=SESSION,
            agent_id=AGENT,
            file_removal=filer,
            agent_cwd=repo,
        )
        assert filer.asked == []

    def test_a_branch_in_the_agents_own_worktree_is_filed(self, repo: Path, tmp_path: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        tree = tmp_path / "mine"
        _git(repo, "worktree", "add", "-q", str(tree), "work")
        filer = _Filer(FilingOutcome(True, "filed"))
        cfg = BranchesConfig()
        judge_stop(
            repo,
            build_inventory(repo, cfg),
            cfg,
            session_id=SESSION,
            agent_id=AGENT,
            file_removal=filer,
            agent_cwd=tree,
        )
        assert filer.asked == ["work"]


class TestNoCreatorRecord:
    def test_a_branch_with_no_creator_record_is_named(self, repo: Path) -> None:
        _work(repo, "work", creator=None)
        judgement = _judge(repo, _Filer(FilingOutcome(True, "filed")))
        named = [f for f in judgement.findings if f.check == StopCheck.NO_CREATOR_RECORD]
        assert [(f.branch, f.advisory) for f in named] == [("work", True)]
        assert ("work", StopCheck.UNPUSHED) in _checks(judgement)

    def test_a_recorded_branch_is_not_named(self, repo: Path) -> None:
        _work(repo, "work", creator=f"{SESSION}:{AGENT}")
        judgement = _judge(repo, _Filer(FilingOutcome(True, "filed")))
        assert StopCheck.NO_CREATOR_RECORD not in {f.check for f in judgement.findings}

    def test_the_main_thread_names_nothing(self, repo: Path) -> None:
        _work(repo, "work", creator=None)
        config = BranchesConfig()
        judgement = judge_stop(
            repo, build_inventory(repo, config), config, session_id=SESSION, agent_id=None
        )
        assert StopCheck.NO_CREATOR_RECORD not in {f.check for f in judgement.findings}
