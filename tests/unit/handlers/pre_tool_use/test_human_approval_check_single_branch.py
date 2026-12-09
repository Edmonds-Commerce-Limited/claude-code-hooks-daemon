"""human_approval_check in ``branches.mode: single-branch`` (Plan 00654 Task 2.1).

A push to the default branch and the landing of a daemon-made ephemeral branch
are not acts in that mode; every other act stays one. Each case runs in both
modes, so the feature-branch default is pinned by the same table.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_records import (
    WORKTREE_CREATE_ROUTE,
    identity,
    write_creator,
)
from claude_code_hooks_daemon.handlers.pre_tool_use.human_approval_check import (
    HumanApprovalCheckHandler,
    classify_acts,
)
from claude_code_hooks_daemon.utils.human_approval import ActClass


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "branch", "agent-eph")
    write_creator(root, "agent-eph", identity("s", None), WORKTREE_CREATE_ROUTE)
    _git(root, "branch", "agent-hand")
    return root


SINGLE = BranchesConfig(mode="single-branch", default="main")
FEATURE = BranchesConfig(default="main")

#: Pushes whose destination is the default branch: dropped in single-branch mode only.
_DEFAULT_PUSHES = [
    "git push",
    "git push origin",
    "git push origin main",
    "git push origin HEAD:main",
    "git push origin HEAD:refs/heads/main",
    "git push -u origin main",
    "git commit -m 'notes' && git push",
]

#: Pushes that stay an act in both modes.
_OTHER_PUSHES = [
    "git push origin feature",
    "git push origin main feature",
    "git push origin HEAD:feature",
    "git push --force origin main",
    "git push origin +main",
    "git push --all",
    "git push --tags",
    "git push upstream main",
    "git push origin $BRANCH",
    "git checkout other && git push",
    "git push --no-verify",
]


class TestPush:
    @pytest.mark.parametrize("command", _DEFAULT_PUSHES)
    def test_default_push_is_no_act_in_single_branch_mode(self, repo: Path, command: str) -> None:
        assert ActClass.PUSH not in classify_acts(command, repo, SINGLE)

    @pytest.mark.parametrize("command", _DEFAULT_PUSHES)
    def test_default_push_is_an_act_in_feature_branch_mode(self, repo: Path, command: str) -> None:
        assert ActClass.PUSH in classify_acts(command, repo, FEATURE)
        assert ActClass.PUSH in classify_acts(command, repo)

    @pytest.mark.parametrize("command", _OTHER_PUSHES)
    def test_other_push_stays_an_act(self, repo: Path, command: str) -> None:
        assert ActClass.PUSH in classify_acts(command, repo, SINGLE)

    def test_push_from_another_checked_out_branch_stays_an_act(self, repo: Path) -> None:
        _git(repo, "switch", "-q", "agent-hand")
        assert ActClass.PUSH in classify_acts("git push", repo, SINGLE)

    def test_delete_stays_an_act(self, repo: Path) -> None:
        acts = classify_acts("git push origin --delete feature", repo, SINGLE)
        assert acts & {ActClass.PUSH, ActClass.DELETE}
        assert ActClass.DELETE in classify_acts("git branch -D agent-hand", repo, SINGLE)


class TestLanding:
    def test_landing_an_ephemeral_branch_is_no_act_in_single_branch_mode(self, repo: Path) -> None:
        assert ActClass.MERGE_MAIN not in classify_acts("git merge agent-eph", repo, SINGLE)
        assert ActClass.MERGE_MAIN not in classify_acts(
            "git merge --ff-only agent-eph", repo, SINGLE
        )

    def test_landing_is_an_act_in_feature_branch_mode(self, repo: Path) -> None:
        assert ActClass.MERGE_MAIN in classify_acts("git merge agent-eph", repo, FEATURE)

    @pytest.mark.parametrize(
        "command",
        [
            "git merge agent-hand",
            "git merge --squash agent-eph",
            "gh pr merge 3",
            "git reset --hard agent-eph",
            "git merge agent-eph agent-hand",
        ],
    )
    def test_other_moves_of_main_stay_an_act(self, repo: Path, command: str) -> None:
        assert ActClass.MERGE_MAIN in classify_acts(command, repo, SINGLE)


class TestHandlerReadsBranches:
    def test_handler_declares_the_branches_attribute(self) -> None:
        handler = HumanApprovalCheckHandler()
        assert handler._branches.mode == "feature-branch"

    def test_claude_md_names_the_mode(self) -> None:
        text = HumanApprovalCheckHandler().get_claude_md() or ""
        assert "single-branch" in text
