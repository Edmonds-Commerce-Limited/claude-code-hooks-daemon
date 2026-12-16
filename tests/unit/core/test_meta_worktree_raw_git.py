"""Raw git commit/merge/push in the plans meta worktree is denied (Plan 00649, Task 2.2a)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from claude_code_hooks_daemon.core.meta_worktree_raw_git import meta_worktree_raw_git_denial
from tests.support.git_fixtures import git_setup_timeout


def _git(cwd: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(cwd), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=git_setup_timeout(),
    )


def _project(root: Path, storage: str) -> Path:
    """A repo with a config and a worktree on the ``plans`` branch; returns that worktree."""
    root.mkdir(parents=True)
    _git(root, "init", "--quiet", "-b", "main")
    _git(root, "config", "user.email", "raw-git@test.invalid")
    _git(root, "config", "user.name", "Raw Git")
    config = root / ".claude" / "hooks-daemon.yaml"
    config.parent.mkdir()
    config.write_text(f'version: "2.0"\nplan_workflow:\n  enabled: true\n  storage: {storage}\n')
    (root / ".gitignore").write_text("/untracked/\n")
    _git(root, "add", "-A")
    _git(root, "commit", "--quiet", "-m", "init")
    meta = root / "untracked" / "plan-meta"
    _git(root, "worktree", "add", "--quiet", "-b", "plans", str(meta))
    return meta


@pytest.fixture
def hybrid(tmp_path: Path) -> Path:
    return _project(tmp_path / "hybrid", "hybrid")


class TestDenied:
    @pytest.mark.parametrize("verb", ["commit -m x", "merge main", "push origin plans"])
    def test_session_cwd_inside_meta_worktree(self, hybrid: Path, verb: str) -> None:
        denial = meta_worktree_raw_git_denial(f"git {verb}", hybrid)
        assert denial is not None
        assert "plans commit" in denial
        assert "plans push" in denial

    def test_cd_target(self, hybrid: Path) -> None:
        main = hybrid.parent.parent
        assert meta_worktree_raw_git_denial(f"cd {hybrid} && git commit -m x", main) is not None

    def test_dash_c_directory(self, hybrid: Path) -> None:
        main = hybrid.parent.parent
        assert meta_worktree_raw_git_denial(f"git -C {hybrid} push", main) is not None

    def test_subdirectory_of_meta_worktree(self, hybrid: Path) -> None:
        sub = hybrid / "sub"
        sub.mkdir()
        assert meta_worktree_raw_git_denial("git commit -m x", sub) is not None


class TestMoreRawSubcommandsInMetaWorktree:
    @pytest.mark.parametrize(
        "verb",
        ["cherry-pick abc", "am x.patch", "rebase main", "reset --hard", "revert abc", "pull"],
    )
    def test_denied(self, hybrid: Path, verb: str) -> None:
        assert meta_worktree_raw_git_denial(f"git {verb}", hybrid) is not None


class TestPushNamingMetaBranchFromAnyCheckout:
    @pytest.mark.parametrize(
        "push",
        [
            "push origin plans",
            "push origin plans:plans",
            "push origin HEAD:plans",
            "push origin HEAD:refs/heads/plans",
            "push origin refs/heads/plans",
            "push origin HEAD:heads/plans",
            "push origin +HEAD:heads/plans",
            "push origin +plans",
            "push -u origin plans",
            "push origin :plans",
        ],
    )
    def test_denied_from_main_checkout(self, hybrid: Path, push: str) -> None:
        main = hybrid.parent.parent
        denial = meta_worktree_raw_git_denial(f"git {push}", main)
        assert denial is not None
        assert "plans push" in denial

    @pytest.mark.parametrize(
        "push",
        [
            "push",
            "push origin main",
            "push origin plans-extra",
            "push origin plans:other",
            "push plans",
        ],
    )
    def test_other_pushes_allowed_from_main_checkout(self, hybrid: Path, push: str) -> None:
        main = hybrid.parent.parent
        assert meta_worktree_raw_git_denial(f"git {push}", main) is None

    def test_tree_storage_push_of_plans_branch_untouched(self, tmp_path: Path) -> None:
        meta = _project(tmp_path / "tree", "tree")
        main = meta.parent.parent
        assert meta_worktree_raw_git_denial("git push origin plans", main) is None


class TestTreeModeSpawnsNothing:
    @pytest.mark.parametrize(
        "command", ["git commit -m x", "git push origin plans", "git status && git reset"]
    )
    def test_no_subprocess_in_tree_storage(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, command: str
    ) -> None:
        meta = _project(tmp_path / "tree", "tree")

        def forbidden(*args: object, **kwargs: object) -> None:
            raise AssertionError("tree storage must not spawn a subprocess")

        monkeypatch.setattr(subprocess, "run", forbidden)
        monkeypatch.setattr(subprocess, "Popen", forbidden)
        assert meta_worktree_raw_git_denial(command, meta) is None
        assert meta_worktree_raw_git_denial(command, meta.parent.parent) is None


class TestAllowed:
    def test_main_checkout(self, hybrid: Path) -> None:
        main = hybrid.parent.parent
        assert meta_worktree_raw_git_denial("git commit -m x", main) is None

    def test_other_subcommands_in_meta_worktree(self, hybrid: Path) -> None:
        assert meta_worktree_raw_git_denial("git status && git log", hybrid) is None

    def test_tree_storage_is_untouched(self, tmp_path: Path) -> None:
        meta = _project(tmp_path / "tree", "tree")
        assert meta_worktree_raw_git_denial("git commit -m x", meta) is None

    def test_non_git_directory(self, tmp_path: Path) -> None:
        assert meta_worktree_raw_git_denial("git commit -m x", tmp_path) is None

    def test_unplaceable_directory_is_not_judged(self, hybrid: Path) -> None:
        assert meta_worktree_raw_git_denial("cd - && git commit -m x", hybrid.parent) is None
