"""``human_approval_check`` in ``branches.mode: single-branch`` (Plan 00654 Task 2.1).

In a single-branch repository pushing the default branch is the normal act, so
a push whose every destination is the default branch is not an act. Anything
else a push can do (another branch, a force, a delete, ``--all``, an unreadable
refspec) still is, and feature-branch mode is unchanged.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.config.models import BranchesConfig
from claude_code_hooks_daemon.core.branch_records import WORKTREE_CREATE_ROUTE, write_creator
from claude_code_hooks_daemon.handlers.pre_tool_use.human_approval_check import (
    HumanApprovalCheckHandler,
    classify_acts,
)
from claude_code_hooks_daemon.utils.human_approval import ActClass

SINGLE = BranchesConfig.model_validate({"mode": "single-branch", "default": "main"})
FEATURE = BranchesConfig.model_validate({"default": "main"})


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=cwd,
        check=True,
        capture_output=True,
    )


@pytest.fixture
def on_main(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "root")
    return repo


@pytest.fixture
def on_feature(on_main: Path) -> Path:
    _git(on_main, "switch", "-q", "-c", "feature")
    return on_main


DEFAULT_PUSHES = [
    "git push",
    "git push origin",
    "git push origin main",
    "git push -u origin main",
    "git push --set-upstream origin main",
    "git push origin HEAD",
    "git push origin HEAD:main",
    "git push origin main:main",
    "git push origin refs/heads/main",
    "git push origin HEAD:refs/heads/main",
    "git push -q origin main",
    "git add f && git commit -m x && git push origin main",
]


class TestPushToDefault:
    @pytest.mark.parametrize("command", DEFAULT_PUSHES)
    def test_is_not_an_act_in_single_branch_mode(self, on_main: Path, command: str) -> None:
        assert ActClass.PUSH not in classify_acts(command, on_main, branches=SINGLE)

    @pytest.mark.parametrize("command", DEFAULT_PUSHES)
    def test_is_still_an_act_in_feature_branch_mode(self, on_main: Path, command: str) -> None:
        assert ActClass.PUSH in classify_acts(command, on_main, branches=FEATURE)

    @pytest.mark.parametrize("command", DEFAULT_PUSHES[:12])
    def test_no_branches_config_is_feature_branch_mode(self, on_main: Path, command: str) -> None:
        assert ActClass.PUSH in classify_acts(command, on_main)


class TestPushesThatStayActs:
    @pytest.mark.parametrize(
        "command",
        [
            "git push origin feature",
            "git push origin main feature",
            "git push origin HEAD:feature",
            "git push --force origin main",
            "git push -f origin main",
            "git push --force-with-lease origin main",
            "git push origin +main",
            "git push origin --all",
            "git push --mirror origin",
            "git push origin --tags",
            "git push origin v1.0",
            "git push origin $BRANCH",
            "git push origin --delete main",
            "git push origin :main",
            "git push --no-verify origin main",
        ],
    )
    def test_on_main(self, on_main: Path, command: str) -> None:
        assert ActClass.PUSH in classify_acts(command, on_main, branches=SINGLE)

    @pytest.mark.parametrize(
        "command", ["git push", "git push origin", "git push origin HEAD"]
    )
    def test_the_current_branch_when_it_is_not_the_default(
        self, on_feature: Path, command: str
    ) -> None:
        assert ActClass.PUSH in classify_acts(command, on_feature, branches=SINGLE)

    @pytest.mark.parametrize(
        "command",
        [
            "git push upstream main",
            "git push https://example.com/other.git main",
            "git push ../elsewhere main",
            "git push upstream",
        ],
    )
    def test_a_push_to_another_remote(self, on_main: Path, command: str) -> None:
        """Only `branches.remote` is the single branch's home; elsewhere is still an act."""
        assert ActClass.PUSH in classify_acts(command, on_main, branches=SINGLE)

    def test_a_bare_push_whose_upstream_is_another_remote(self, on_main: Path) -> None:
        _git(on_main, "config", "branch.main.remote", "upstream")
        assert ActClass.PUSH in classify_acts("git push", on_main, branches=SINGLE)

    def test_a_delete_is_still_a_delete(self, on_main: Path) -> None:
        acts = classify_acts("git push origin --delete main", on_main, branches=SINGLE)
        assert ActClass.DELETE in acts


class TestEphemeralLanding:
    def _ephemeral(self, repo: Path, name: str) -> None:
        _git(repo, "branch", name)
        write_creator(repo, name, "s1:", WORKTREE_CREATE_ROUTE)

    def test_merging_an_ephemeral_branch_is_not_a_merge_act(self, on_main: Path) -> None:
        self._ephemeral(on_main, "agent-x")
        acts = classify_acts("git merge agent-x", on_main, branches=SINGLE)
        assert ActClass.MERGE_MAIN not in acts

    def test_a_fast_forward_only_landing_is_still_a_merge_act(self, on_main: Path) -> None:
        """ancestry_preserving_merge refuses a fast-forward landing; this does not excuse one."""
        self._ephemeral(on_main, "agent-x")
        acts = classify_acts("git merge --ff-only agent-x", on_main, branches=SINGLE)
        assert ActClass.MERGE_MAIN in acts

    def test_a_true_merge_of_an_ephemeral_branch_is_not_a_merge_act(self, on_main: Path) -> None:
        self._ephemeral(on_main, "agent-x")
        acts = classify_acts("git merge --no-ff agent-x", on_main, branches=SINGLE)
        assert ActClass.MERGE_MAIN not in acts

    def test_merging_a_named_branch_is_still_a_merge_act(self, on_main: Path) -> None:
        _git(on_main, "branch", "feat")
        acts = classify_acts("git merge feat", on_main, branches=SINGLE)
        assert ActClass.MERGE_MAIN in acts

    def test_a_squash_of_an_ephemeral_branch_is_still_a_merge_act(self, on_main: Path) -> None:
        self._ephemeral(on_main, "agent-x")
        acts = classify_acts("git merge --squash agent-x", on_main, branches=SINGLE)
        assert ActClass.MERGE_MAIN in acts

    def test_feature_branch_mode_still_counts_the_landing(self, on_main: Path) -> None:
        self._ephemeral(on_main, "agent-x")
        acts = classify_acts("git merge agent-x", on_main, branches=FEATURE)
        assert ActClass.MERGE_MAIN in acts

    def test_gh_pr_merge_is_still_a_merge_act(self, on_main: Path) -> None:
        acts = classify_acts("gh pr merge 12 --merge", on_main, branches=SINGLE)
        assert ActClass.MERGE_MAIN in acts


def test_the_handler_declares_branches_for_injection() -> None:
    assert isinstance(HumanApprovalCheckHandler()._branches, BranchesConfig)
