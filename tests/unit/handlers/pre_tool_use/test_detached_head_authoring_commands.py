"""Detached-HEAD guard: every commit-producing command, and markers scoped to their operation."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from claude_code_hooks_daemon.handlers.pre_tool_use.detached_head_commit_guard import (
    DetachedHeadCommitGuardHandler,
)


def _git(root: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(root), "-c", "user.name=t", "-c", "user.email=t@example.invalid", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _bash(command: str, cwd: Path) -> dict[str, Any]:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd)}


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "f.txt").write_text("one\n")
    _git(root, "add", "f.txt")
    _git(root, "commit", "-q", "-m", "first")
    return root.resolve()


@pytest.fixture
def detached(repo: Path) -> Path:
    _git(repo, "checkout", "-q", "--detach")
    return repo


@pytest.fixture
def handler() -> DetachedHeadCommitGuardHandler:
    return DetachedHeadCommitGuardHandler()


class TestEveryCommitProducingCommandIsRefused:
    @pytest.mark.parametrize(
        "command",
        [
            "git merge other",
            "git merge --no-ff other",
            "git cherry-pick abc123",
            "git cherry-pick -n abc123",
            "git revert abc123",
            "git am patch.mbox",
            "git update-ref HEAD abc123",
            "git update-ref -m why HEAD abc123",
            "git update-ref --no-deref HEAD abc123",
            "git commit-tree abc123^{tree} -m x && git update-ref refs/heads/x abc123",
            "git commit-tree abc123^{tree} -m x && git reset --soft abc123",
            "git -C {repo} merge other",
        ],
    )
    def test_refused_on_a_detached_head(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command.replace("{repo}", str(detached)), detached)) is True

    @pytest.mark.parametrize(
        "command",
        [
            "git merge other",
            "git cherry-pick abc123",
            "git revert abc123",
            "git am patch.mbox",
            "git update-ref HEAD abc123",
            "git commit-tree abc123^{tree} -m x && git update-ref refs/heads/x abc123",
        ],
    )
    def test_allowed_on_a_branch(
        self, handler: DetachedHeadCommitGuardHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, repo)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "git commit-tree abc123^{tree} -m x",
            "git update-ref refs/heads/x abc123",
            "git update-ref -d refs/heads/x",
            "git merge-base HEAD main",
            "git log --merges",
        ],
    )
    def test_commands_that_do_not_move_head_stay_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is False

    @pytest.mark.parametrize(
        "command",
        [
            "git switch -c w && git merge other",
            "git checkout -b w && git cherry-pick abc123",
            "git switch -c w && git revert abc123",
            "git switch -c w && git am p.mbox",
            "git switch -c w && git update-ref HEAD abc123",
        ],
    )
    def test_branch_created_earlier_in_the_chain_still_exempts(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is False


_MARKER_FILES = {
    "rebase-merge": "dir",
    "rebase-apply": "dir",
    "CHERRY_PICK_HEAD": "file",
    "REVERT_HEAD": "file",
    "MERGE_HEAD": "file",
    "BISECT_LOG": "file",
}

_COMMANDS = {
    "commit": "git commit -m x",
    "merge": "git merge other",
    "cherry-pick": "git cherry-pick abc123",
    "revert": "git revert abc123",
    "am": "git am p.mbox",
    "update-ref": "git update-ref HEAD abc123",
    "rebase": "git rebase main",
    "rebase-continue": "git rebase --continue",
    "rebase-skip": "git rebase --skip",
    "pull": "git pull origin main",
    "pull-rebase": "git pull --rebase origin main",
}


def _mark(repo: Path, marker: str) -> None:
    target = repo / ".git" / marker
    if _MARKER_FILES[marker] == "dir":
        target.mkdir()
    else:
        target.write_text("0" * 40 + "\n")


class TestMarkerExemptsOnlyItsOwnOperation:
    @pytest.mark.parametrize(
        ("marker", "exempt"),
        [
            ("rebase-merge", {"commit", "rebase", "rebase-continue", "rebase-skip"}),
            ("rebase-apply", {"commit", "am", "rebase", "rebase-continue", "rebase-skip"}),
            ("CHERRY_PICK_HEAD", {"commit", "cherry-pick"}),
            ("REVERT_HEAD", {"commit", "revert"}),
            ("MERGE_HEAD", {"commit", "merge"}),
            # A bisect never needs a commit: nothing is exempt.
            ("BISECT_LOG", set()),
        ],
    )
    def test_each_marker_exempts_exactly_its_operations(
        self,
        handler: DetachedHeadCommitGuardHandler,
        detached: Path,
        marker: str,
        exempt: set[str],
    ) -> None:
        _mark(detached, marker)
        for name, command in _COMMANDS.items():
            expected_refused = name not in exempt
            assert handler.matches(_bash(command, detached)) is expected_refused, (marker, name)

    @pytest.mark.parametrize(
        "command",
        [
            "git rebase main",
            "git rebase -i main",
            "git rebase --onto main a b",
            "git pull",
            "git pull origin main",
            "git pull --rebase origin main",
            "git -C {repo} pull --rebase",
            "git rebase --continue",
            "git rebase --skip",
        ],
    )
    def test_starting_a_rebase_or_pull_on_a_detached_head_is_refused(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command.replace("{repo}", str(detached)), detached)) is True

    @pytest.mark.parametrize("command", ["git rebase --abort", "git rebase --quit"])
    def test_ending_a_rebase_makes_no_commit_and_is_allowed(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, detached)) is False

    @pytest.mark.parametrize(
        "command",
        ["git rebase main", "git pull --rebase origin main", "git pull"],
    )
    def test_rebase_and_pull_are_allowed_on_a_branch(
        self, handler: DetachedHeadCommitGuardHandler, repo: Path, command: str
    ) -> None:
        assert handler.matches(_bash(command, repo)) is False

    def test_a_rebase_begun_on_a_branch_may_continue_but_not_pull(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path
    ) -> None:
        _mark(detached, "rebase-merge")
        assert handler.matches(_bash("git rebase --continue", detached)) is False
        assert handler.matches(_bash("git rebase --skip", detached)) is False
        assert handler.matches(_bash("git rebase --abort", detached)) is False
        assert handler.matches(_bash("git pull --rebase origin main", detached)) is True

    def test_a_bisect_never_exempts_a_commit(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path
    ) -> None:
        _mark(detached, "BISECT_LOG")
        assert handler.matches(_bash("git commit -m x", detached)) is True

    def test_cherry_pick_continue_and_commit_pass_but_a_fresh_merge_does_not(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path
    ) -> None:
        _mark(detached, "CHERRY_PICK_HEAD")
        assert handler.matches(_bash("git cherry-pick --continue", detached)) is False
        assert handler.matches(_bash("git commit", detached)) is False
        assert handler.matches(_bash("git merge other", detached)) is True

    def test_two_markers_exempt_the_union(
        self, handler: DetachedHeadCommitGuardHandler, detached: Path
    ) -> None:
        _mark(detached, "MERGE_HEAD")
        _mark(detached, "REVERT_HEAD")
        assert handler.matches(_bash("git merge other", detached)) is False
        assert handler.matches(_bash("git revert abc", detached)) is False
        assert handler.matches(_bash("git cherry-pick abc", detached)) is True
