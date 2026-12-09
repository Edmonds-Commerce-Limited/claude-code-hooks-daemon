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
    pushes_ephemeral,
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


def _clone_with_default(root: Path, default: str) -> Path:
    """A repo whose checked-out branch is `default` and whose origin/HEAD names it."""
    root.mkdir()
    _git(root, "init", "-q", "-b", default)
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "t")
    _git(root, "commit", "-q", "--allow-empty", "-m", "root")
    _git(root, "update-ref", f"refs/remotes/origin/{default}", "HEAD")
    _git(root, "symbolic-ref", "refs/remotes/origin/HEAD", f"refs/remotes/origin/{default}")
    return root


class TestPushRemote:
    def test_bare_push_to_another_tracked_remote_stays_an_act(self, repo: Path) -> None:
        _git(repo, "config", "branch.main.remote", "elsewhere")
        assert ActClass.PUSH in classify_acts("git push", repo, SINGLE)

    def test_bare_push_to_the_configured_remote_is_no_act(self, repo: Path) -> None:
        _git(repo, "config", "branch.main.remote", "origin")
        assert ActClass.PUSH not in classify_acts("git push", repo, SINGLE)

    def test_bare_push_with_another_push_remote_stays_an_act(self, repo: Path) -> None:
        _git(repo, "config", "branch.main.pushRemote", "elsewhere")
        assert ActClass.PUSH in classify_acts("git push", repo, SINGLE)


class TestInvocationDirectoryDefault:
    AUTO = BranchesConfig(mode="single-branch")

    def test_default_is_read_from_the_dash_c_directory(self, tmp_path: Path) -> None:
        elsewhere = _clone_with_default(tmp_path / "elsewhere", "main")
        target = _clone_with_default(tmp_path / "target", "trunk")
        acts = classify_acts(f"git -C {target} push", elsewhere, self.AUTO)
        assert ActClass.PUSH not in acts

    def test_the_hook_cwd_default_does_not_exempt_another_directory(self, tmp_path: Path) -> None:
        elsewhere = _clone_with_default(tmp_path / "elsewhere", "main")
        target = _clone_with_default(tmp_path / "target", "trunk")
        _git(target, "switch", "-q", "-c", "side")
        acts = classify_acts(f"git -C {target} push", elsewhere, self.AUTO)
        assert ActClass.PUSH in acts


class TestEphemeralPush:
    @pytest.mark.parametrize(
        "command",
        [
            "git push origin agent-eph",
            "git push origin agent-eph:agent-eph",
            "git push origin HEAD:agent-eph",
            "git push -u origin agent-eph",
            "git commit -m x && git push origin agent-eph",
        ],
    )
    def test_push_of_an_ephemeral_branch_is_named(self, repo: Path, command: str) -> None:
        assert pushes_ephemeral(command, repo, SINGLE)

    def test_bare_push_from_an_ephemeral_checkout_is_named(self, repo: Path) -> None:
        _git(repo, "switch", "-q", "agent-eph")
        assert pushes_ephemeral("git push", repo, SINGLE)

    @pytest.mark.parametrize(
        "command", ["git push", "git push origin main", "git push origin agent-hand"]
    )
    def test_other_pushes_are_not_named(self, repo: Path, command: str) -> None:
        assert not pushes_ephemeral(command, repo, SINGLE)

    def test_feature_branch_mode_names_nothing(self, repo: Path) -> None:
        assert not pushes_ephemeral("git push origin agent-eph", repo, FEATURE)
        assert not pushes_ephemeral("git push origin agent-eph", repo)
